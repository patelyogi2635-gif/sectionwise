import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from datetime import datetime
from functools import partial
from hashlib import sha256
from pathlib import Path

import httpx
from fastapi import HTTPException
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from config import Settings, get_settings
from controllers import llm, retrieval, rules, store
from controllers.indexing import make_batches
from core.clients import Embed, open_http, open_mongo
from core.logger import configure_logging
from models.section import RuleDecision, SearchMethod, SearchMode, SearchResult

SCENARIOS = Path("evals/scenarios.jsonl")
RESULTS = Path("evals/results")
QUESTION_LABEL = "raw everyday question"
GATE_SHARE = 0.95
GATE_COUNT = 25
DEEP_TOP = 30
AT_ONCE = 4


def read_scenarios(split: str) -> list[dict]:
    """Read the scenarios of one split."""
    lines = SCENARIOS.read_text(encoding="utf-8").splitlines()
    return [row for row in map(json.loads, filter(None, lines)) if row["split"] == split]


def check_label(scenario: dict) -> str:
    """Name who checked the expected answer of a scenario."""
    if not scenario["reviewed_by"]:
        return "not checked"
    return "self-checked" if scenario["reviewed_by"] == "self" else "reviewed"


def can_score(scenario: dict) -> bool:
    """Tell whether a scenario has a checked answer and a mode that searches the law."""
    known_mode = scenario["expected_mode"] in {mode.value for mode in SearchMode}
    return bool(scenario["reviewed_by"] and scenario["expected_sections"] and known_mode)


def prepare(scenario: dict) -> tuple[list, str]:
    """Split an invented question into named sections and words that are safe to embed."""
    citations, words = retrieval.split_question(scenario["question"])
    return citations, retrieval.remove_details(words)


def _text_key(text: str) -> str:
    """Name a text in the vector file without storing the text."""
    return sha256(text.encode()).hexdigest()


async def load_vectors(texts: Sequence[str], settings: Settings, embed: Embed) -> dict[str, list]:
    """Read the saved vectors and ask only for the missing ones, in a few requests.

    Each finished request is saved, so a run that stops goes on where it was.

    Args:
        texts: The prepared questions.
        settings: The application settings.
        embed: Sends texts to the embedding service.

    Returns:
        One vector for each text.

    Raises:
        HTTPException: The embedding service failed.
    """
    name = f"vectors-{settings.dense_model}-{settings.dense_dimensions}.json"
    path = RESULTS / "raw" / name
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    missing = [text for text in dict.fromkeys(texts) if text and _text_key(text) not in saved]
    documents = [{"search_text": text} for text in missing]
    for batch in make_batches(documents, settings.voyage_batch_tokens):
        group = [document["search_text"] for document in batch]
        vectors = await embed(group, "query")
        saved |= {_text_key(text): vector for text, vector in zip(group, vectors, strict=True)}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(saved), encoding="utf-8")
    return {text: saved[_text_key(text)] for text in texts if text}


def saved_embed(vectors: dict[str, list]) -> Embed:
    """Answer embedding calls from the saved vectors."""

    async def embed(texts: Sequence[str], input_type: str) -> list[list[float]]:
        return [vectors[text] for text in texts]

    return embed


def _is_section(expected: str, section_id: str) -> bool:
    """Tell whether an expected ID is a section or a provision inside it."""
    return expected == section_id or expected.startswith(f"{section_id}-")


def rank_of(expected: str, result: SearchResult) -> int | None:
    """Return the place of an expected section in the results."""
    return next((h.rank for h in result.results if _is_section(expected, h.section_id)), None)


def out_of_force(result: SearchResult, decision: RuleDecision) -> list[str]:
    """List results and linked provisions that did not apply on the relevant date."""
    wrong = []
    for hit in result.results:
        window = rules.window_of(decision, hit.act_id)
        if not rules.applies_in(hit.status, hit.in_force_from, hit.in_force_to, window):
            wrong.append(hit.section_id)
    for item in result.linked:
        window = rules.window_of(decision, item.act_id)
        late = item.in_force_from is None or item.in_force_from > window.end
        if late or (item.in_force_to and item.in_force_to < window.start):
            wrong.append(item.to_id)
    return wrong


async def run_scenario(
    db: AsyncDatabase, settings: Settings, embed: Embed, scenario: dict, method: SearchMethod
) -> dict:
    """Search for one scenario and compare the results with the expected sections.

    Args:
        db: The application database.
        settings: The application settings.
        embed: Answers from the saved vectors.
        scenario: A scenario with checked answers.
        method: The search method to measure.

    Returns:
        The ranks and everything needed to explain a miss. It holds no question text.
    """
    today = retrieval.today_in_india()
    mode = SearchMode(scenario["expected_mode"])
    dates = [rules.read_date(scenario[n], today) for n in ("offence_date", "proceedings_date")]
    decision = rules.decide(mode, *dates, today)
    citations, words = prepare(scenario)
    search = partial(
        retrieval.search_law,
        db,
        embed,
        mode=mode,
        decision=decision,
        citations=citations,
        queries=[words],
        method=method,
    )
    result = await search(settings=settings)
    expected = scenario["expected_sections"]
    ranks = {name: rank_of(name, result) for name in expected}
    linked = {item.section_id for item in result.linked}
    missed = [name for name, rank in ranks.items() if rank is None]
    lower = {}
    if missed:
        deep = await search(settings=settings.model_copy(update={"search_top": DEEP_TOP}))
        lower = {name: rank_of(name, deep) for name in missed}
    shown = [hit.section_id for hit in result.results]
    return {
        "id": scenario["id"],
        "checked": check_label(scenario),
        "ranks": ranks,
        "lower_ranks": lower,
        "linked": [name for name in missed if any(_is_section(name, item) for item in linked)],
        "results": shown,
        "forbidden": [
            name
            for name in scenario["forbidden_sections"]
            if any(_is_section(name, s) for s in shown)
        ],
        "out_of_force": out_of_force(result, decision),
        "lookups": {
            lookup.citation: [match.provision_id for match in lookup.matches]
            for lookup in result.exact
        },
        "penal": decision.penal.value,
        "procedure": decision.procedure.value,
        "strength": result.strength,
        "weak": result.weak,
        "retried": result.retried,
        "text_only": result.text_only,
    }


def summarise(rows: Sequence[dict]) -> dict:
    """Count the results of scenarios that were checked in the same way.

    Args:
        rows: The output of run_scenario.

    Returns:
        Counts, never only percentages. hit_at counts a scenario when its best expected section
        is inside that place. top_8 needs every expected section in the results, and the gate
        uses it.
    """
    best = [min((r for r in row["ranks"].values() if r), default=None) for row in rows]
    complete = [row for row in rows if None not in row["ranks"].values()]
    with_links = [
        row for row in rows if set(row["linked"]) >= {n for n, r in row["ranks"].items() if not r}
    ]
    return {
        "scenarios": len(rows),
        "hit_at_1": sum(rank is not None and rank <= 1 for rank in best),
        "hit_at_3": sum(rank is not None and rank <= 3 for rank in best),
        "hit_at_8": sum(rank is not None and rank <= 8 for rank in best),
        "top_8": len(complete),
        "top_8_or_linked": len(with_links),
        "mean_reciprocal_rank": round(sum(1 / rank for rank in best if rank) / len(rows), 3),
    }


def print_report(report: dict) -> None:
    """Print the scores with the count behind each number, and every miss."""
    setup = report["setup"]
    print(f"\nRetrieval, {setup['split']}, {setup['method']}, {setup['variant']}, {setup['model']}")
    print(f"Questions: {setup['questions']}")
    for label, scores in report["scores"].items():
        count = scores["scenarios"]
        print(f"\nScores, {label}, {count} scenarios")
        names = {
            "hit_at_1": "Best expected section first",
            "hit_at_3": "Best expected section in the top 3",
            "hit_at_8": "Best expected section in the top 8",
            "top_8": "Gate: every expected section in the top 8",
            "top_8_or_linked": "Every expected section in the top 8 or linked",
        }
        for name, text in names.items():
            print(f"  {text}: {scores[name]} of {count} ({scores[name] / count:.0%})")
        print(f"  Mean reciprocal rank: {scores['mean_reciprocal_rank']} over {count}")
        enough = count >= GATE_COUNT
        passed = enough and scores["top_8"] / count >= GATE_SHARE
        reason = "" if enough else f", because fewer than {GATE_COUNT} scenarios are checked"
        print(f"  Gate of {GATE_SHARE:.0%}: {'reached' if passed else 'not reached'}{reason}")
    print(f"\nNot scored: {report['not_scored'] or 'none'}")
    rows = report["scenarios"]
    misses = [row for row in rows if None in row["ranks"].values()]
    print(f"Misses: {len(misses) or 'none'}")
    for row in misses:
        for name, rank in row["lower_ranks"].items():
            place = f"rank {rank}" if rank else f"not in the first {DEEP_TOP}"
            extra = ", but linked" if name in row["linked"] else ""
            first = ", ".join(row["results"][:3]) or "nothing"
            print(f"  {row['id']}: expected {name}, {place}{extra}. First: {first}")
    for name, title in (("out_of_force", "Out of force"), ("forbidden", "Forbidden sections")):
        wrong = [f"{row['id']}: {', '.join(row[name])}" for row in rows if row[name]]
        print(f"{title}: {'; '.join(wrong) or 'none'}")
    print("Sections named in the questions:")
    for row in rows:
        for citation, found in row["lookups"].items():
            print(f"  {row['id']}: {citation} -> {', '.join(found) or 'not found'}")
    for title, wanted in (("found", False), ("missed", True)):
        values = sorted(
            row["strength"]
            for row in rows
            if row["strength"] is not None and (None in row["ranks"].values()) is wanted
        )
        print(f"Strength when {title}: {', '.join(map(str, values)) or 'none'}")


def save_report(report: dict) -> Path:
    """Write the result to a dated file that is never overwritten."""
    setup = report["setup"]
    stamp = datetime.now(retrieval.INDIA).strftime("%Y-%m-%d-%H%M%S")
    parts = [stamp, "retrieval", *(setup[n] for n in ("split", "method", "variant", "model"))]
    path = RESULTS / f"{'-'.join(parts)}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


async def unknown_sections(db: AsyncDatabase, scenarios: Sequence[dict]) -> list[str]:
    """List expected and forbidden IDs that are not in the database."""
    lists = ("expected_sections", "forbidden_sections")
    wanted = sorted({name for row in scenarios for key in lists for name in row[key]})
    known: set[str] = set()
    for start in range(0, len(wanted), store.MAX_PAGE // 2):
        for section in await store.read_sections(db, wanted[start : start + store.MAX_PAGE // 2]):
            known |= {section.section_id, *(p.provision_id for p in section.provisions)}
    return [name for name in wanted if name not in known]


async def evaluate_retrieval(
    db: AsyncDatabase,
    http: httpx.AsyncClient,
    settings: Settings,
    split: str,
    method: SearchMethod,
) -> int:
    """Measure retrieval on one split and save the result.

    Args:
        db: The application database.
        http: The shared HTTP client.
        settings: The application settings, with the variant and model to measure.
        split: dev or holdout.
        method: The search method to measure.

    Returns:
        The exit code.

    Raises:
        HTTPException: The embedding service failed.
        PyMongoError: The database failed.
    """
    rows = read_scenarios(split)
    scored = [row for row in rows if can_score(row)]
    if not scored:
        print(f"No {split} scenario has expected_sections and reviewed_by yet.")
        return 1
    unknown = await unknown_sections(db, scored)
    if unknown:
        print(f"These IDs in the scenarios do not exist: {', '.join(unknown)}")
        return 1
    vectors: dict[str, list] = {}
    if method is not SearchMethod.TEXT:
        limiter = llm.new_limiter(settings.voyage_rpm, settings.voyage_tpm)
        ask = partial(llm.embed_texts, settings=settings, http=http, db=db, limiter=limiter)
        vectors = await load_vectors([prepare(row)[1] for row in rows], settings, ask)
    embed = saved_embed(vectors)
    gate = asyncio.Semaphore(AT_ONCE)

    async def run(row: dict) -> dict:
        async with gate:
            return await run_scenario(db, settings, embed, row, method)

    results = await asyncio.gather(*(run(row) for row in scored))
    groups: dict[str, list[dict]] = {}
    for result in results:
        groups.setdefault(result["checked"], []).append(result)
    skipped: dict[str, int] = {}
    for row in rows:
        if not can_score(row):
            label = check_label(row)
            reason = label if label == "not checked" else "no expected section"
            skipped[reason] = skipped.get(reason, 0) + 1
    report = {
        "setup": {
            "split": split,
            "method": method.value,
            "variant": settings.search_variant,
            "model": settings.dense_model if method is not SearchMethod.TEXT else "no-vectors",
            "questions": QUESTION_LABEL,
            "threshold": settings.weak_search_strength,
        },
        "scores": {label: summarise(group) for label, group in groups.items()},
        "not_scored": skipped,
        "scenarios": list(results),
    }
    print_report(report)
    print(f"\nSaved {save_report(report)}")
    return 0


async def run(options: argparse.Namespace) -> int:
    """Open the clients, run the evaluation and close them."""
    changes = {"search_variant": options.variant, "dense_model": options.model}
    settings = get_settings()
    settings = settings.model_copy(update={k: v for k, v in changes.items() if v})
    configure_logging("ERROR")
    method = SearchMethod(options.method)
    if settings.llm_mode == "fake" and method is not SearchMethod.TEXT:
        print("LLM_MODE is fake, so vectors would mean nothing. Set LLM_MODE=live in .env.")
        return 1
    mongo = open_mongo(settings)
    http = open_http(settings)
    try:
        db = mongo[settings.mongodb_db]
        return await evaluate_retrieval(db, http, settings, options.split, method)
    except HTTPException as error:
        print(f"Stopped: {error.detail['message']} Finished requests are saved. Run it again.")
        return 1
    except PyMongoError as error:
        print(f"Stopped: MongoDB failed with {type(error).__name__}.")
        return 1
    finally:
        await http.aclose()
        await mongo.close()


def main() -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(description="Measure a step on the scenarios.")
    parser.add_argument("--step", choices=["retrieval"], required=True)
    parser.add_argument("--split", choices=["dev", "holdout"], default="dev")
    parser.add_argument("--method", choices=[m.value for m in SearchMethod], default="hybrid")
    parser.add_argument("--variant", choices=["prefix", "context"], help="the index to search")
    parser.add_argument("--model", help="the embedding model of the index, such as voyage-4-large")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
