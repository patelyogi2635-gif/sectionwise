import argparse
import asyncio
import csv
import sys
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path

from pymongo.asynchronous.database import AsyncDatabase

from config import get_settings
from controllers import ingestion, store
from core.clients import open_mongo
from models.section import Act, ActReport, ScheduleRow, Section

SOURCES = Path("data/sources.json")
LINKS = Path("data/section_mapping.json")
PARSED = Path("data/parsed")
SPOT_CHECK = Path("data/reports/spot_check.csv")
INDIA = timezone(timedelta(hours=5, minutes=30))
MAX_WORKERS = 6
MIN_CRPC = 10
MUST_CHECK = ("crpc-41a", "crpc-438", "crpc-439", "crpc-482")


def write_dump(
    act: Act, sections: Sequence[Section], rows: Sequence[ScheduleRow], report: ActReport
) -> None:
    """Write one parsed act to data/parsed."""
    PARSED.mkdir(parents=True, exist_ok=True)
    text = ingestion.dump_act(act, sections, rows, report)
    (PARSED / f"{act.act_id}.json").write_text(text, encoding="utf-8", newline="\n")


def parse_file(act_id: str) -> ActReport:
    """Parse one act from its PDF and write the result to data/parsed.

    Args:
        act_id: The act to parse.

    Returns:
        The report of all checks.
    """
    acts, overrides = ingestion.read_sources(SOURCES)
    act = next(item for item in acts if item.act_id == act_id)
    path = Path(act.raw_file)
    ingestion.check_file(act, path)
    pages = ingestion.read_pages(path)
    today = datetime.now(INDIA).date()
    sections, rows, report = ingestion.parse_act(act, pages, overrides, today)
    write_dump(act, sections, rows, report)
    return report


def provision_ids(sections: Sequence[Section]) -> set[str]:
    """Collect the IDs of all sections and provisions."""
    ids = {section.section_id for section in sections}
    return ids | {p.provision_id for section in sections for p in section.provisions}


def link_schedules(act_ids: Sequence[str]) -> None:
    """Point the schedule rows of the parsed acts to provisions that exist."""
    for act_id in act_ids:
        code = PARSED / f"{ingestion.SCHEDULE_CODES.get(act_id)}.json"
        if not code.exists():
            continue
        act, sections, rows, report = ingestion.load_dump(PARSED / f"{act_id}.json")
        known = provision_ids(ingestion.load_dump(code)[1])
        changed = ingestion.settle_schedule_links(rows, known)
        if changed:
            report.relinked_schedule_rows = changed
            write_dump(act, sections, rows, report)


def print_report(report: ActReport) -> None:
    """Print the checks of one act."""
    print(f"\n{report.act_id}")
    print(f"  Sections: {report.section_count} of {report.contents_count} in the contents list")
    lists = report.model_dump(exclude={"act_id", "contents_count", "section_count"})
    for name, value in lists.items():
        label = name.replace("_", " ").capitalize()
        if not isinstance(value, list | dict):
            print(f"  {label}: {value}")
            continue
        print(f"  {label}: {len(value) or 'none'}")
        items = [f"{k}: {v}" for k, v in value.items()] if isinstance(value, dict) else value
        for item in items:
            print(f"    {item}")


def parse_all(act_ids: Sequence[str]) -> None:
    """Parse several acts at the same time, a few processes at once."""
    if len(act_ids) == 1:
        parse_file(act_ids[0])
        return
    with ProcessPoolExecutor(max_workers=min(MAX_WORKERS, len(act_ids))) as pool:
        list(pool.map(parse_file, act_ids))


def known_ids() -> set[str]:
    """Collect the IDs of all sections and provisions of every parsed act."""
    known: set[str] = set()
    for path in PARSED.glob("*.json"):
        known |= provision_ids(ingestion.load_dump(path)[1])
    return known


def unknown_links() -> list[str]:
    """List IDs in the section links that do not exist in the parsed acts."""
    known = known_ids()
    parsed = {path.stem for path in PARSED.glob("*.json")}
    links = ingestion.read_links(LINKS)
    wanted = {item for link in links for item in (link.from_id, link.to_id)}
    return sorted(item for item in wanted if item.split("-")[0] in parsed and item not in known)


async def store_acts(db: AsyncDatabase, act_ids: Sequence[str]) -> None:
    """Write the parsed acts and the section links to the database.

    Args:
        db: The application database.
        act_ids: The acts to write. Each one must have a file in data/parsed.
    """
    await store.ensure_indexes(db)
    known = known_ids()
    for act_id in act_ids:
        act, sections, rows, _ = ingestion.load_dump(PARSED / f"{act_id}.json")
        await store.upsert_act(db, act)
        await store.upsert_sections(db, act_id, sections)
        await store.replace_schedule(db, act_id, rows)
        found = ingestion.find_links(act_id, sections, known)
        await store.replace_text_links(db, act_id, found)
        counts = f"{len(sections)} sections, {len(rows)} schedule rows, {len(found)} text links"
        print(f"Loaded {act_id}: {counts}")
    links = ingestion.read_links(LINKS)
    await store.replace_links(db, links)
    print(f"Loaded {len(links)} links from old to new law")


async def load_acts(act_ids: Sequence[str]) -> None:
    """Open the database, load the acts and close it."""
    settings = get_settings()
    client = open_mongo(settings)
    try:
        await store_acts(client[settings.mongodb_db], act_ids)
    finally:
        await client.close()


def choose_sample(sections: Sequence[Section], size: int) -> list[Section]:
    """Choose sections for the check by eye, the same ones every time.

    CrPC gets at least ten, with the sections named in MUST_CHECK. The rest is shared equally
    between the other acts.

    Args:
        sections: The sections of all acts.
        size: How many sections to choose.

    Returns:
        The chosen sections in printed order.
    """
    pools: dict[str, list[Section]] = {}
    for section in sorted(sections, key=lambda s: sha256(s.section_id.encode()).hexdigest()):
        pools.setdefault(section.act_id, []).append(section)
    for pool in pools.values():
        pool.sort(key=lambda s: s.section_id not in MUST_CHECK)
    chosen = pools.pop("crpc", [])[: min(MIN_CRPC, size)]
    while len(chosen) < size and any(pools.values()):
        for pool in pools.values():
            if pool and len(chosen) < size:
                chosen.append(pool.pop(0))
    return sorted(chosen, key=lambda s: (s.act_id, s.sort_key))


def sample_is_started() -> bool:
    """Tell whether a person has already filled in part of the spot check file."""
    if not SPOT_CHECK.exists():
        return False
    with SPOT_CHECK.open(encoding="utf-8-sig", newline="") as file:
        return any(row.get("matches_official") or row.get("notes") for row in csv.DictReader(file))


def write_sample(size: int) -> int:
    """Write the spot check file for a person to fill in, but never over a started one.

    Args:
        size: How many sections to put in the file.

    Returns:
        The exit code.
    """
    if sample_is_started():
        print(f"{SPOT_CHECK} is already filled in. Move or rename it first.")
        return 1
    parsed: list[tuple[Act, list[Section]]] = []
    for path in sorted(PARSED.glob("*.json")):
        act, sections, _, _ = ingestion.load_dump(path)
        parsed.append((act, sections))
    files = {act.act_id: act.raw_file for act, _ in parsed}
    chosen = choose_sample([s for _, sections in parsed for s in sections], size)
    SPOT_CHECK.parent.mkdir(parents=True, exist_ok=True)
    head = ["section_id", "file", "page_start", "page_end", "title", "text", "matches_official"]
    with SPOT_CHECK.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow([*head, "notes"])
        for s in chosen:
            row = [s.section_id, files[s.act_id], s.page_start, s.page_end, s.title, s.text, "", ""]
            writer.writerow(row)
    print(f"Wrote {len(chosen)} sections to {SPOT_CHECK}")
    return 0


def main() -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(description="Parse the official PDFs and load them.")
    parser.add_argument("--act", help="one act ID, such as bns")
    parser.add_argument("--all", action="store_true", help="every downloaded act")
    parser.add_argument("--check", action="store_true", help="parse and report, without a database")
    parser.add_argument("--sample", type=int, help="write a spot check file of this size")
    options = parser.parse_args()
    if options.sample:
        return write_sample(options.sample)
    known = [act.act_id for act in ingestion.read_sources(SOURCES)[0]]
    if not options.all and options.act not in known:
        parser.error(f"use --all, or --act with one of: {', '.join(known)}")
    act_ids = known if options.all else [options.act]
    parse_all(act_ids)
    link_schedules(act_ids)
    reports = [ingestion.load_dump(PARSED / f"{act_id}.json")[3] for act_id in act_ids]
    for report in reports:
        print_report(report)
    unknown = unknown_links()
    print(f"\nSection links with an unknown provision: {len(unknown) or 'none'}")
    for item in unknown:
        print(f"    {item}")
    if any(report.missing for report in reports):
        print("\nNot loaded: a section number is missing.")
        return 1
    if not options.check:
        asyncio.run(load_acts(act_ids))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
