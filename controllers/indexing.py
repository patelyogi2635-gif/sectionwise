import asyncio
import hashlib
import json
import re
import time
from collections.abc import Awaitable, Callable, Iterator, Sequence
from datetime import date

import structlog
from bson.binary import Binary, BinaryVectorDtype
from pymongo.asynchronous.database import AsyncDatabase

from config import Settings
from controllers import store
from controllers.llm import estimate_tokens, load_prompt
from models.section import Act, Chunk, Provision, ProvisionKind, Section, SectionStatus

log = structlog.get_logger()

Embed = Callable[[Sequence[str], str], Awaitable[list[list[float]]]]
Ask = Callable[[str, dict[str, str], dict], Awaitable[dict]]

OPEN_END = date(9999, 12, 31)
OWN_CHUNK = frozenset(
    {
        ProvisionKind.SUBSECTION,
        ProvisionKind.DEFINITION,
        ProvisionKind.ILLUSTRATION,
        ProvisionKind.AMENDMENT,
    }
)
CONTEXT_PROMPT = "search_context"
CONTEXT_ORDER = ("bns", "tpa", "registration", "bnss")
CONTEXT_SCHEMA = {
    "type": "object",
    "properties": {
        "contexts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "chunk_id": {"type": "string"},
                    "context": {"type": "string"},
                },
                "required": ["chunk_id", "context"],
            },
        }
    },
    "required": ["contexts"],
}
POLL_SECONDS = 5


def _units(provisions: Sequence[Provision]) -> list[list[Provision]]:
    """Group provisions by the rule they belong to.

    A sub-section, definition, illustration or state amendment starts its own group. Clauses,
    provisos, exceptions and explanations stay in the group of the rule above them.
    """
    owner: dict[str, str] = {}
    units: dict[str, list[Provision]] = {}
    for provision in provisions:
        own = provision.kind in OWN_CHUNK
        above = provision.parent_id or provision.provision_id
        name = provision.provision_id if own else owner.get(above, above)
        owner[provision.provision_id] = name
        units.setdefault(name, []).append(provision)
    parents = {provision.parent_id for provision in provisions}
    return [unit for unit in units.values() if not _is_bare_heading(unit, parents)]


def _is_bare_heading(unit: Sequence[Provision], parents: set[str | None]) -> bool:
    """Tell whether a group is only the word Illustrations above lettered ones."""
    first = unit[0]
    heading = re.fullmatch(r"\W*Illustrations?\W*", first.text) is not None
    return len(unit) == 1 and heading and first.provision_id in parents


def _branches(unit: Sequence[Provision]) -> list[list[Provision]]:
    """Split everything below the first provision of a group into its direct branches."""
    top: dict[str, int] = {}
    branches: list[list[Provision]] = []
    for provision in unit[1:]:
        place = top.get(provision.parent_id or "")
        if place is None:
            place = len(branches)
            branches.append([])
        branches[place].append(provision)
        top[provision.provision_id] = place
    return branches


def _tokens(provisions: Sequence[Provision]) -> int:
    """Estimate the tokens of several provisions."""
    return sum(estimate_tokens(provision.text) for provision in provisions)


def split_unit(unit: Sequence[Provision], limit: int) -> Iterator[tuple[str, list[Provision]]]:
    """Cut a long rule by clause and repeat its opening line in every piece.

    Args:
        unit: One rule with its clauses, provisos, exceptions and explanations.
        limit: The most tokens a piece should have. A single clause is never cut.

    Yields:
        The provision ID that names the piece, and the provisions in it.
    """
    opening = unit[0]
    branches = _branches(unit)
    if _tokens(unit) <= limit or not branches:
        yield opening.provision_id, list(unit)
        return
    name, piece = opening.provision_id, [opening]
    for branch in branches:
        if len(piece) > 1 and _tokens([*piece, *branch]) > limit:
            yield name, piece
            name, piece = branch[0].provision_id, [opening]
        if len(piece) == 1 and _tokens([opening, *branch]) > limit and len(branch) > 1:
            for index, (inner, parts) in enumerate(split_unit(branch, limit)):
                yield inner if index or name != opening.provision_id else name, [opening, *parts]
            name = ""
            continue
        name = name or branch[0].provision_id
        piece += branch
    if len(piece) > 1:
        yield name, piece


def _chapter_name(chapter: str) -> str:
    """Take the chapter number off a chapter heading."""
    name = re.sub(r"^\W*(?:CHAPTER|PART)\s*[IVXLC]+[A-Z]{0,2}\W*", "", chapter)
    return ": ".join(part.strip().capitalize() for part in name.split(":") if part.strip())


def _older_law(provision_id: str, section_id: str, older: dict[str, list[str]]) -> str:
    """Write the older section numbers of a provision, taken from the section links."""
    names = []
    for new, old in older.items():
        whole = new == section_id
        if whole or provision_id == new or provision_id.startswith(f"{new}-"):
            names += [" ".join(name.split("-", 1)).upper() for name in old]
    return f"Older law: {', '.join(names)}." if names else ""


def _prefix(act: Act, section: Section, first: Provision, older: dict[str, list[str]]) -> str:
    """Write the line that tells where a chunk comes from."""
    label = "" if first.kind is ProvisionKind.MAIN else first.label
    place = [act.short, _chapter_name(section.chapter), f"{section.number} {section.title}", label]
    line = " | ".join(part for part in place if part)
    law = _older_law(first.provision_id, section.section_id, older)
    return f"{line}\n{law}" if law else line


def make_chunks(
    act: Act, section: Section, older: dict[str, list[str]], limit: int
) -> list[Chunk]:
    """Cut one section into search chunks.

    The text of a chunk is the stored text of its provisions, one below the other. Nothing is
    changed. A section that was omitted has no law text and gives no chunk.

    Args:
        act: The act.
        section: The section version.
        older: The older sections by the ID of the provision that replaced them.
        limit: The most tokens a chunk should have.

    Returns:
        The chunks in printed order.
    """
    if section.status is SectionStatus.OMITTED or section.effective_from is None:
        return []
    chunks = []
    known = {provision.provision_id: provision for provision in section.provisions}
    for unit in _units(section.provisions):
        for name, piece in split_unit(unit, limit):
            named = known[name]
            text = "\n".join(provision.text for provision in piece)
            prefix = _prefix(act, section, named, older)
            chunks.append(
                Chunk(
                    chunk_id=f"{name}@{section.version}",
                    section_id=section.section_id,
                    provision_id=name,
                    act_id=section.act_id,
                    kind=named.kind,
                    state=named.state,
                    status=named.status,
                    effective_from=section.effective_from,
                    effective_to=section.effective_to or OPEN_END,
                    prefix=prefix,
                    text=text,
                    content_hash=_hash(f"{prefix}\n{text}"),
                )
            )
    return chunks


def _hash(text: str) -> str:
    """Return the SHA-256 of a text."""
    return hashlib.sha256(text.encode()).hexdigest()


async def read_all_chunks(db: AsyncDatabase, limit: int) -> list[Chunk]:
    """Make the chunks of every loaded section.

    Raises:
        RuntimeError: No sections are loaded.
    """
    older = await store.older_sections(db)
    chunks: list[Chunk] = []
    for act in await store.list_acts(db):
        async for section in store.each_section(db, act.act_id):
            chunks += make_chunks(act, section, older, limit)
    if not chunks:
        raise RuntimeError("No sections are loaded. Run scripts.load_law first.")
    return chunks


def make_batches(documents: Sequence[dict], limit: int) -> Iterator[list[dict]]:
    """Group documents so that each group stays under a token limit."""
    batch: list[dict] = []
    used = 0
    for document in documents:
        tokens = estimate_tokens(document["search_text"])
        if batch and used + tokens > limit:
            yield batch
            batch, used = [], 0
        batch.append(document)
        used += tokens
    if batch:
        yield batch


def _chunk_document(chunk: Chunk, variant: str, model: str, context: str) -> dict:
    """Build the stored form of a chunk without its vector."""
    parts = [part for part in (chunk.prefix, context, chunk.text) if part]
    search_text = "\n".join(parts)
    fields = chunk.model_dump(exclude={"prefix", "text", "content_hash"})
    return fields | {
        "variant": variant,
        "dense_model": model,
        "search_text": search_text,
        "content_hash": _hash(search_text),
    }


async def build_variant(
    db: AsyncDatabase, embed: Embed, settings: Settings, variant: str
) -> dict[str, int]:
    """Bring one variant of the search index up to date.

    Each batch is saved before the next one starts, so a build that stops goes on where it was.
    Chunks whose text did not change keep their vector.

    Args:
        db: The application database.
        embed: Turns texts into vectors.
        settings: The application settings.
        variant: prefix, or context to add the search contexts.

    Returns:
        How many chunks exist, were embedded, were removed and wait for a context.

    Raises:
        HTTPException: The embedding service failed. Finished batches are saved.
    """
    chunks = await read_all_chunks(db, settings.chunk_max_tokens)
    await store.create_search_indexes(db, settings.dense_dimensions)
    removed = await store.delete_old_chunks(db, {chunk.chunk_id for chunk in chunks})
    contexts = await _valid_contexts(db, chunks) if variant == "context" else {}
    ready = [c for c in chunks if variant != "context" or contexts.get(c.chunk_id)]
    documents = [
        _chunk_document(c, variant, settings.dense_model, contexts.get(c.chunk_id, ""))
        for c in ready
    ]
    known = await store.chunk_hashes(db, variant, settings.dense_model)
    same = [d for d in documents if known.get(d["chunk_id"]) == d["content_hash"]]
    changed = [d for d in documents if known.get(d["chunk_id"]) != d["content_hash"]]
    await store.save_chunks(db, same)
    batches = list(make_batches(changed, settings.voyage_batch_tokens))
    for number, batch in enumerate(batches, start=1):
        vectors = await embed([document["search_text"] for document in batch], "document")
        for document, vector in zip(batch, vectors, strict=True):
            document["vector"] = Binary.from_vector(vector, BinaryVectorDtype.FLOAT32)
        await store.save_chunks(db, batch)
        log.info("chunks_embedded", batch=number, batches=len(batches), chunks=len(batch))
        batch.clear()
    return {
        "chunks": len(chunks),
        "embedded": len(changed),
        "removed": removed,
        "without_context": len(chunks) - len(ready),
    }


async def wait_for_indexes(db: AsyncDatabase, seconds: float) -> dict[str, str]:
    """Wait until both search indexes answer queries, or the time is over."""
    deadline = time.monotonic() + seconds
    while True:
        states = await store.search_index_states(db)
        done = all(state == "ready" for state in states.values())
        if done or time.monotonic() >= deadline:
            return states
        await asyncio.sleep(POLL_SECONDS)


async def _valid_contexts(db: AsyncDatabase, chunks: Sequence[Chunk]) -> dict[str, str]:
    """Read the contexts that were written for the present text and prompt.

    A rejected context is saved as an empty text, so it is not asked for again.
    """
    version = load_prompt(CONTEXT_PROMPT)[1]
    saved = await store.read_contexts(db)
    return {
        chunk.chunk_id: found["text"]
        for chunk in chunks
        if (found := saved.get(chunk.chunk_id))
        and found["content_hash"] == chunk.content_hash
        and found["prompt_version"] == version
    }


def check_contexts(
    reply: dict, expected: set[str], limit: int
) -> tuple[dict[str, str], dict[str, str]]:
    """Keep the contexts that follow the rules.

    Args:
        reply: The reply of the model.
        expected: The chunk IDs that were asked for.
        limit: The most tokens a context may have.

    Returns:
        The accepted contexts and the reasons for the rejected ones, both by chunk ID.
    """
    accepted: dict[str, str] = {}
    rejected: dict[str, str] = {}
    items = reply.get("contexts")
    for item in items if isinstance(items, list) else []:
        entry = item if isinstance(item, dict) else {}
        name = str(entry.get("chunk_id", ""))
        context = " ".join(str(entry.get("context", "")).split())
        if name not in expected:
            rejected[name[:60]] = "unknown chunk ID"
        elif not context:
            rejected[name] = "empty"
        elif re.search(r"\d", context):
            rejected[name] = "has a digit"
        elif estimate_tokens(context) > limit:
            rejected[name] = f"over {limit} tokens"
        else:
            accepted[name] = context
    return accepted, rejected


def _context_place(act_id: str) -> int:
    """Put the acts in the order in which their contexts are written."""
    return CONTEXT_ORDER.index(act_id) if act_id in CONTEXT_ORDER else len(CONTEXT_ORDER)


async def write_contexts(
    db: AsyncDatabase, ask: Ask, settings: Settings, limit: int
) -> dict[str, object]:
    """Write search contexts for the next sections that need them, one request each.

    Args:
        db: The application database.
        ask: Sends a prompt with public law text to the context model.
        settings: The application settings.
        limit: The most sections to handle in this run.

    Returns:
        The number of sections done and contexts saved, and the rejected contexts.

    Raises:
        HTTPException: The model failed or its limit is reached. Finished sections are saved.
    """
    acts = sorted(await store.list_acts(db), key=lambda act: _context_place(act.act_id))
    older = await store.older_sections(db)
    result = {"sections": 0, "saved": 0, "rejected": []}
    for act in acts:
        async for section in store.each_section(db, act.act_id):
            chunks = make_chunks(act, section, older, settings.chunk_max_tokens)
            done = await _valid_contexts(db, chunks) if chunks else {}
            waiting = [chunk for chunk in chunks if chunk.chunk_id not in done]
            if not waiting:
                continue
            if result["sections"] >= limit:
                return result
            documents, rejected = await _ask_section(ask, settings, act, section, waiting)
            await store.save_contexts(db, documents)
            result["sections"] += 1
            result["saved"] += sum(bool(document["text"]) for document in documents)
            result["rejected"] += [f"{name}: {why}" for name, why in rejected.items()]
    return result


async def _ask_section(
    ask: Ask, settings: Settings, act: Act, section: Section, chunks: Sequence[Chunk]
) -> tuple[list[dict], dict[str, str]]:
    """Ask for the contexts of one section and check them.

    Returns:
        The documents to save, with an empty text for a rejected context, and the reasons.
    """
    listed = [{"chunk_id": chunk.chunk_id, "text": chunk.text} for chunk in chunks]
    values = {
        "act_title": act.title,
        "chapter": section.chapter,
        "section_title": section.title,
        "section_text": section.text,
        "chunks": json.dumps(listed, ensure_ascii=False),
    }
    reply = await ask(CONTEXT_PROMPT, values, CONTEXT_SCHEMA)
    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    accepted, rejected = check_contexts(reply, set(by_id), settings.context_max_tokens)
    documents = [
        {
            "chunk_id": name,
            "text": context,
            "model": settings.context_model,
            "prompt_version": load_prompt(CONTEXT_PROMPT)[1],
            "content_hash": by_id[name].content_hash,
        }
        for name, context in {**dict.fromkeys(rejected, ""), **accepted}.items()
        if name in by_id
    ]
    return documents, rejected
