from datetime import date, datetime

import pytest

from controllers import store
from models.section import Provision, ProvisionKind, Section, SectionLink, SectionStatus


def make_section(number="7", **changes):
    values = {
        "section_id": f"demo-{number.lower()}",
        "act_id": "demo",
        "number": number,
        "sort_key": f"{int(''.join(c for c in number if c.isdigit())):05d}{number}",
        "title": "Painting a gate",
        "chapter": "Gates",
        "text": "Whoever paints a gate shall tell the owner.",
        "provisions": [],
        "effective_from": date(2020, 1, 1),
        "effective_to": date(2020, 12, 31),
        "status": SectionStatus.REPEALED,
        "source_url": None,
        "page_start": 1,
        "page_end": 1,
        "content_hash": "one",
    }
    return Section(**(values | changes))


@pytest.mark.parametrize(
    ("on", "found"),
    [
        (date(2019, 12, 31), False),
        (date(2020, 1, 1), True),
        (date(2020, 12, 31), True),
        (date(2021, 1, 1), False),
    ],
)
async def test_section_on_the_edges_of_a_version(db, on, found):
    await store.upsert_sections(db, "demo", [make_section()])
    assert (await store.get_section(db, "demo", "7", on) is not None) is found


async def test_open_ended_version_and_newest_version_wins(db):
    old = make_section()
    new = make_section(
        version=2, effective_from=date(2021, 1, 1), effective_to=None, status="in_force"
    )
    await store.upsert_sections(db, "demo", [old, new])
    assert (await store.get_section(db, "demo", "7", date(2020, 5, 5))).version == 1
    assert (await store.get_section(db, "demo", "7", date(2030, 5, 5))).version == 2


async def test_loading_twice_makes_no_duplicate_and_drops_old_numbers(db):
    await store.upsert_sections(db, "demo", [make_section("7"), make_section("8")])
    await store.upsert_sections(db, "demo", [make_section("7")])
    await store.upsert_sections(db, "demo", [make_section("7")])
    assert [d["number"] for d in db.sections.documents] == ["7"]


async def test_verified_date_survives_only_while_text_is_the_same(db):
    await store.upsert_sections(db, "demo", [make_section()])
    db.sections.documents[0]["verified_at"] = datetime(2026, 1, 1)
    await store.upsert_sections(db, "demo", [make_section()])
    assert db.sections.documents[0]["verified_at"] is not None
    await store.upsert_sections(db, "demo", [make_section(content_hash="two")])
    assert db.sections.documents[0]["verified_at"] is None


@pytest.mark.parametrize("status", ["not_in_force", "omitted", "proposed", "pending_check"])
async def test_a_section_that_is_not_law_is_not_returned(db, status):
    await store.upsert_sections(db, "demo", [make_section(status=status)])
    assert await store.get_section(db, "demo", "7", date(2020, 5, 5)) is None
    assert await store.section_exists(db, "demo", "7")


async def test_provision_status_is_kept(db):
    provision = Provision(
        provision_id="demo-7-2",
        label="(2)",
        kind=ProvisionKind.SUBSECTION,
        parent_id="demo-7",
        text="(2) Text.",
        status=SectionStatus.NOT_IN_FORCE,
    )
    await store.upsert_sections(db, "demo", [make_section(provisions=[provision])])
    section = await store.get_section(db, "demo", "7", date(2020, 5, 5))
    assert section.provisions[0].status is SectionStatus.NOT_IN_FORCE


async def test_pages_cover_every_section_once(db):
    numbers = ["1", "2", "2A", "3", "10"]
    await store.upsert_sections(db, "demo", [make_section(number) for number in numbers])
    seen, after = [], ""
    while after is not None:
        page, after = await store.list_sections(db, "demo", after, 2)
        assert len(page) <= 2
        seen += [section.number for section in page]
    assert seen == numbers


async def test_documents_hold_only_plain_values(db):
    await store.replace_links(
        db, [SectionLink(from_id="a-1", to_id="b-1", type="replaced_by", subject="Gates")]
    )
    await store.upsert_sections(db, "demo", [make_section()])
    assert type(db.section_links.documents[0]["type"]) is str
    assert type(db.sections.documents[0]["status"]) is str
    assert db.sections.documents[0]["effective_from"].tzinfo is not None


async def test_text_links_are_replaced_for_one_act_only(db):
    def link(from_id, to_id, source="text"):
        kind = "definition" if source == "text" else "replaced_by"
        return SectionLink(from_id=from_id, to_id=to_id, type=kind, subject="s", source=source)

    await store.replace_links(db, [link("bns-1", "bns-9", "mapping")])
    await store.replace_text_links(db, "bns", [link("bns-1", "bns-2"), link("bns-1", "bns-3")])
    await store.replace_text_links(db, "bnss", [link("bnss-1", "bnss-2")])
    await store.replace_text_links(db, "bns", [link("bns-1", "bns-3")])
    stored = {(d["from_id"], d["to_id"]) for d in db.section_links.documents}
    assert stored == {("bns-1", "bns-9"), ("bns-1", "bns-3"), ("bnss-1", "bnss-2")}
    found = await store.read_links(db, ["bns-1"])
    assert [item.to_id for item in found] == ["bns-3"]
    assert await store.read_links(db, []) == await store.read_sections(db, []) == []
