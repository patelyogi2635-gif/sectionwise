import argparse
import asyncio
import sys
from functools import partial

import httpx
from fastapi import HTTPException
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from config import Settings, get_settings
from controllers import indexing, llm, store
from core.clients import open_gemini, open_http, open_mongo
from core.logger import configure_logging


async def build(
    options: argparse.Namespace, settings: Settings, db: AsyncDatabase, http: httpx.AsyncClient
) -> int:
    """Run the one action that was asked for.

    Args:
        options: The parsed command line.
        settings: The application settings.
        db: The application database.
        http: The shared HTTP client.

    Returns:
        The exit code.
    """
    if options.delete_variant:
        return await _delete(db, settings, options.delete_variant)
    if settings.llm_mode == "fake":
        print("LLM_MODE is fake, so nothing real would be saved. Set LLM_MODE=live in .env.")
        return 1
    await store.ensure_indexes(db)
    if options.contexts:
        return await _write_contexts(db, http, settings, options.limit)
    return await _build_variant(db, http, settings, options.variant)


async def _delete(db: AsyncDatabase, settings: Settings, variant: str) -> int:
    """Remove a variant, but never the one that search reads."""
    if variant == settings.search_variant:
        print(f"{variant} is the variant that search uses. Change SEARCH_VARIANT first.")
        return 1
    print(f"Removed {await store.delete_variant(db, variant)} chunks of {variant}")
    return 0


async def _write_contexts(
    db: AsyncDatabase, http: httpx.AsyncClient, settings: Settings, limit: int
) -> int:
    """Write the next search contexts and print the result."""
    ask = partial(
        llm.write_public_json,
        settings=settings,
        client=open_gemini(settings, http),
        db=db,
        limiter=llm.new_limiter(settings.gemini_rpm),
    )
    result = await indexing.write_contexts(db, ask, settings, limit)
    print(f"Sections: {result['sections']}. Contexts saved: {result['saved']}")
    print(f"Rejected: {len(result['rejected']) or 'none'}")
    for reason in result["rejected"]:
        print(f"    {reason}")
    return 0


async def _build_variant(
    db: AsyncDatabase, http: httpx.AsyncClient, settings: Settings, variant: str
) -> int:
    """Embed what changed, wait for the search indexes and print the result."""
    embed = partial(
        llm.embed_texts,
        settings=settings,
        http=http,
        db=db,
        limiter=llm.new_limiter(settings.voyage_rpm, settings.voyage_tpm),
    )
    result = await indexing.build_variant(db, embed, settings, variant)
    stored = len(await store.chunk_hashes(db, variant, settings.dense_model))
    print(f"Chunks made from sections: {result['chunks']}")
    print(f"Embedded now: {result['embedded']}. Removed: {result['removed']}")
    print(f"Without a search context: {result['without_context']}")
    print(f"Chunks with a vector in {variant}: {stored}")
    states = await indexing.wait_for_indexes(db, settings.index_wait_seconds)
    for name, state in states.items():
        print(f"{name}: {state}")
    complete = stored == result["chunks"] - result["without_context"]
    return 0 if complete and set(states.values()) == {"ready"} else 1


async def run(options: argparse.Namespace) -> int:
    """Open the clients, run the action and close the clients."""
    settings = get_settings()
    configure_logging(settings.log_level)
    mongo = open_mongo(settings)
    http = open_http(settings)
    try:
        return await build(options, settings, mongo[settings.mongodb_db], http)
    except HTTPException as error:
        print(f"{error.detail['message']} Finished work is saved. Run the command again.")
        return 1
    except PyMongoError as error:
        print(f"MongoDB failed: {type(error).__name__}. Finished work is saved.")
        return 1
    finally:
        await http.aclose()
        await mongo.close()


def main() -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(description="Build the search index.")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--variant", choices=("prefix", "context"), help="build this variant")
    action.add_argument("--contexts", action="store_true", help="write search contexts")
    action.add_argument("--delete-variant", help="remove a variant that search does not use")
    parser.add_argument("--limit", type=int, default=20, help="most sections for --contexts")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
