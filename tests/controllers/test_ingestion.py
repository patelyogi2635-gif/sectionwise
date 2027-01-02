import hashlib
import json
from datetime import date

import pytest
from laws import law_section, rule
from pages import make_page, pdf_bytes, table_page, text_chars

from controllers import ingestion
from models.section import Paragraph, PrintedLine, ScheduleRow, SectionStatus
from samples import BODY, CONTENTS, NO_OVERRIDES, TODAY, make_act
from samples import parse_sample as parse


def by_number(sections):
    return {section.number: section for section in sections}


def paragraphs(*texts):
    return [
        Paragraph(text=t, page=1, page_end=1, size=10, bold=False, centred=False) for t in texts
    ]


def ids(*texts, definitions=False):
    provisions = ingestion.build_provisions("kite-9", paragraphs(*texts), definitions)
    return [p.provision_id for p in provisions]


def line(text, **changes):
    values = {
        "text": text,
        "page": 1,
        "x0": 72,
        "x1": 400,
        "top": 1,
        "bottom": 11,
        "size": 10,
        "bold": False,
    }
    return PrintedLine(**(values | changes))


def test_every_section_is_found_with_title_and_chapter():
    sections, rows, report = parse()
    found = by_number(sections)
    assert list(found) == ["1", "2", "3", "4", "4A"]
    assert found["1"].title == "Short title"
    assert found["1"].text == "This Act may be called the Kite Act."
    assert found["1"].chapter == "CHAPTER I PRELIMINARY"
    assert found["3"].chapter == "CHAPTER II FLYING"
    assert found["4A"].section_id == "kite-4a"
    assert found["3"].sort_key < found["4"].sort_key < found["4A"].sort_key
    assert rows == []
    assert report.missing == []
    assert report.repeated == []


def test_wrapped_lines_are_joined():
    section = by_number(parse()[0])["3"]
    assert "stop at once and shall bring the kite down." in section.text


def test_provisions_joined_give_the_section_text():
    for section in parse()[0]:
        assert "\n".join(p.text for p in section.provisions) == section.text


def test_provision_ids_and_parents():
    section = by_number(parse()[0])["3"]
    parents = {p.provision_id: p.parent_id for p in section.provisions}
    assert parents["kite-3-1"] == "kite-3"
    assert parents["kite-3-2-a"] == "kite-3-2"
    assert "kite-3-2-prv-1" in parents
    assert any("-exp-" in name for name in parents)
    assert any(name.endswith("-ill") for name in parents)


def test_illustration_headings():
    letters = ids("Kites are—", "(a) red;", "(b) blue.", "Illustration to clause (a)", "A is red.")
    assert letters == ["kite-9", "kite-9-a", "kite-9-b", "kite-9-a-ill"]
    assert ids("A kite is light.", "[Illustration]", "(a) A flies.")[1:] == [
        "kite-9-ill",
        "kite-9-ill-a",
    ]


def test_omitted_section_is_kept_as_omitted():
    sections, _, report = parse()
    section = by_number(sections)["4"]
    assert section.status is SectionStatus.OMITTED
    assert {p.status for p in section.provisions} == {SectionStatus.OMITTED}
    assert report.omitted_sections == ["4"]


def test_missing_number_is_reported():
    body = [text for text in BODY if "4A. Night" not in text]
    assert parse(body)[2].missing == ["4A"]


def test_number_beyond_the_contents_list_is_reported():
    assert parse(act=make_act(last_section=5))[2].missing == ["5"]


def test_text_after_the_act_is_left_out():
    for heading in ("STATEMENT OF OBJECTS AND REASONS", "THE SCHEDULE"):
        body = [*BODY, (heading, {"x0": 200}), "Kites are much loved."]
        section = by_number(parse(body)[0])["4A"]
        assert section.text == "No person shall fly a kite at night."


def test_repealed_act_gives_repealed_sections():
    sections, _, _ = parse(act=make_act(effective_to=date(2020, 1, 1)))
    assert by_number(sections)["1"].status is SectionStatus.REPEALED
    assert by_number(sections)["4"].status is SectionStatus.OMITTED


def test_act_without_contents_stops():
    with pytest.raises(RuntimeError, match="arrangement of sections"):
        ingestion.parse_act(make_act(), [make_page(BODY)], NO_OVERRIDES, TODAY)


def test_contents_that_never_end_stop():
    with pytest.raises(RuntimeError, match="end of the arrangement"):
        ingestion.parse_act(make_act(), [make_page(CONTENTS)], NO_OVERRIDES, TODAY)


def test_watermark_is_removed():
    turned = text_chars("India", x0=200, top=101, size=12, upright=False, order=900)
    large = text_chars("Code", x0=200, top=101, size=60, order=950)
    clean = parse()[0]
    assert parse(extra=[*turned, *large])[0] == clean


def test_footnote_goes_to_amendment_notes():
    mark = text_chars("1", x0=70, top=80 + 14 * 18, size=5.0, order=900)
    sections, _, _ = parse(extra=mark, notes=["1. Ins. by Act 9 of 2001, s. 5."])
    section = by_number(sections)["4A"]
    assert section.text == "No person shall fly a kite at night."
    assert section.amendment_notes == ["1. Ins. by Act 9 of 2001, s. 5."]
    assert by_number(sections)["1"].amendment_notes == []


def test_page_number_is_not_text():
    page = make_page(["A kite is light.", ("12", {"x0": 290})])
    body, _ = ingestion.page_lines(page)
    assert [item.text for item in body] == ["A kite is light."]


def test_small_digit_is_a_mark_and_small_line_is_text():
    chars = text_chars("Kite", top=100) + text_chars("2", x0=92, top=98, size=5.0, order=9)
    lines, marks = ingestion.split_marks(chars)
    assert "".join(c["text"] for c in lines[0]) == "Kite"
    assert [c["text"] for c in marks] == ["2"]
    lines, marks = ingestion.split_marks(text_chars("Kite 2", size=7.5))
    assert "".join(c["text"] for c in lines[0]) == "Kite 2"
    assert marks == []


def test_raised_letters_stay_in_the_line():
    raised = text_chars("th", x0=77, top=99, size=5.0, order=1)
    chars = [*text_chars("6", top=100), *raised, *text_chars("day", x0=92, top=100, order=4)]
    body, _ = ingestion.page_lines({"number": 1, "width": 595, "chars": chars, "rules": []})
    assert body[0].text == "6th day"


def test_split_word_at_hyphen_is_closed_up():
    lines = [line("a kite-", full=True), line("maker works.")]
    assert ingestion.join_lines(lines)[0].text == "a kite-maker works."


def test_paragraph_continues_on_the_next_page():
    lines = [line("the kite shall be", full=True), line("brought down.", page=2)]
    joined = ingestion.join_lines(lines)
    assert [p.text for p in joined] == ["the kite shall be brought down."]
    assert (joined[0].page, joined[0].page_end) == (1, 2)


@pytest.mark.parametrize(
    ("printed", "number"), [("105-I", "105I"), ("41A", "41A"), ("7", "7"), ("376DB", "376DB")]
)
def test_section_number(printed, number):
    assert ingestion.section_number(printed) == number


def test_number_with_hyphen_is_its_own_section():
    contents = [*CONTENTS, "4-I. Kite shops."]
    body = [*BODY, "4-I. Kite shops.—A shop may sell kites."]
    sections, _, _ = parse(body, contents)
    assert by_number(sections)["4I"].text == "A shop may sell kites."
    assert by_number(sections)["4A"].text == "No person shall fly a kite at night."


def test_roman_and_letter_labels():
    letters = [f"({c}) a kite;" for c in "abcdefghi"]
    assert ids("Kites are—", *letters)[-1] == "kite-9-i"
    nested = ids("(1) Kites are—", "(a) red, being—", "(i) dark;", "(ii) light;", "(b) blue.")
    assert nested == ["kite-9-1", "kite-9-1-a", "kite-9-1-a-i", "kite-9-1-a-ii", "kite-9-1-b"]


def test_exceptions_and_provisos_are_numbered():
    found = ids(
        "Whoever flies a kite shall pay.",
        "Provided that a child shall not pay:",
        "Provided further that a teacher shall not pay.",
        "Exception 1.—A toy is not a kite.",
        "Exception 2.—A balloon is not a kite.",
    )
    assert len(set(found)) == 5
    assert found[1:3] == ["kite-9-prv-1", "kite-9-prv-2"]
    assert found[3:] == ["kite-9-exc-1", "kite-9-exc-2"]


def test_definitions_are_separate_provisions():
    sections, _, _ = parse()
    kinds = [p.kind for p in by_number(sections)["2"].provisions]
    assert kinds == ["main", "definition", "definition"]


def test_square_brackets_are_kept():
    body = [*BODY[:-1], "[4A. Night flying.—No person shall fly [a kite] at night.]"]
    sections, _, report = parse(body)
    assert by_number(sections)["4A"].text == "No person shall fly [a kite] at night.]"
    assert report.unmatched_brackets == []


def test_unmatched_bracket_is_reported():
    body = [*BODY[:-1], "4A. Night flying.—No person shall fly [a kite at night."]
    assert parse(body)[2].unmatched_brackets == ["4A"]


def state_body():
    return [
        *BODY,
        ("STATE AMENDMENT", {"x0": 230, "bold": True}),
        ("Gujarat", {"bold": True}),
        "In section 4A, for the word night the word dusk shall be substituted.",
        "[Vide Gujarat Act 5 of 2003, s. 2]",
        ("Kerala", {"bold": True}),
        "In section 4A, the word kite shall be omitted.",
    ]


def test_state_amendments():
    sections, _, report = parse(state_body())
    section = by_number(sections)["4A"]
    assert section.text == "No person shall fly a kite at night."
    state = [p for p in section.provisions if p.state == "GJ"]
    assert [p.provision_id for p in state] == ["kite-4a-gj-1"]
    assert state[0].status is SectionStatus.PENDING_CHECK
    assert "dusk" in state[0].text
    assert "Kerala" not in state[0].text
    assert report.state_provisions == ["kite-4a-gj-1"]
    assert report.skipped_states == {"kerala": 1}


def test_state_amendment_changes_the_hash():
    assert by_number(parse()[0])["4A"].content_hash != (
        by_number(parse(state_body())[0])["4A"].content_hash
    )


def test_status_override_covers_the_provision_and_its_parts():
    overrides = {
        "status_overrides": [
            {"provision_id": "kite-3-2", "status": "not_in_force"},
            {"provision_id": "kite-77", "status": "not_in_force"},
            {"provision_id": "other-1", "status": "not_in_force"},
        ],
        "schedule_overrides": [],
    }
    sections, _, report = parse(overrides=overrides)
    status = {p.provision_id: p.status for p in by_number(sections)["3"].provisions}
    assert status["kite-3-1"] is SectionStatus.IN_FORCE
    assert status["kite-3-2"] is SectionStatus.NOT_IN_FORCE
    assert status["kite-3-2-a"] is SectionStatus.NOT_IN_FORCE
    assert report.overrides_applied == ["kite-3-2"]
    assert report.overrides_unmatched == ["kite-77"]


def test_title_difference_and_typo_are_reported_but_not_changed():
    contents = [*CONTENTS[:-1], "4A. Night flying of kites."]
    words = ["string " * 9 + "strring."]
    sections, _, report = parse([*BODY, *words], contents)
    assert len(report.title_differences) == 1
    assert "strring" in by_number(sections)["4A"].text
    assert any("strring" in item for item in report.suspected_typos)


HEAD = ["1", "2", "3", "4", "5", "6"]
ROW = ["9(1)", "Flying a kite", "Fine of 1 rupee.", "Cognizable.", "Bailable.", "Any Magistrate."]


def schedule(*pages):
    return ingestion.read_schedule(pages, "bnss", "bns")


def test_schedule_row():
    rows, failed = schedule(table_page([HEAD, ROW]))
    assert failed == []
    assert rows[0].provision == "9(1)"
    assert rows[0].provision_id == "bns-9-1"
    assert rows[0].offence == "Flying a kite"
    assert rows[0].court == "Any Magistrate."


def test_schedule_row_across_pages():
    first = [*ROW[:1], "Flying a kite", "Fine or", "Cognizable.", "Bailable.", "Any"]
    second = ["", "at night", "prison.", "", "", "Magistrate."]
    rows, failed = schedule(table_page([HEAD, first]), table_page([HEAD, second], 2))
    assert failed == []
    assert len(rows) == 1
    assert rows[0].offence == "Flying a kite at night"
    assert rows[0].punishment == "Fine or prison."
    assert rows[0].page == 1


def test_schedule_row_with_an_empty_cell_is_not_stored():
    broken = ["10", "Losing a kite", "Fine of 1 rupee.", "", "Bailable.", "Any Magistrate."]
    rows, failed = schedule(table_page([HEAD, ROW, broken]))
    assert [row.provision for row in rows] == ["9(1)"]
    assert len(failed) == 1
    assert "10" in failed[0]


def test_schedule_link_falls_back_to_the_closest_provision():
    row = ScheduleRow(
        row_id="r",
        act_id="bnss",
        part="I",
        provision="9(1)(z)",
        provision_id="bns-9-1-z",
        offence="o",
        punishment="p",
        cognizable="c",
        bailable="b",
        court="m",
        status="in_force",
        page=1,
    )
    lost = row.model_copy(update={"provision": "8", "provision_id": "bns-8"})
    good = row.model_copy(update={"provision": "9(1)", "provision_id": "bns-9-1"})
    changed = ingestion.settle_schedule_links([row, lost, good], {"bns-9", "bns-9-1"})
    assert [r.provision_id for r in (row, lost, good)] == ["bns-9-1", None, "bns-9-1"]
    assert row.provision == "9(1)(z)"
    assert len(changed) == 2


def test_dump_round_trip(tmp_path):
    act = make_act()
    sections, rows, report = parse(act=act)
    path = tmp_path / "kite.json"
    path.write_text(ingestion.dump_act(act, sections, rows, report), encoding="utf-8")
    assert ingestion.load_dump(path) == (act, sections, rows, report)


def test_parsing_twice_gives_the_same_result():
    assert parse() == parse()


def test_read_pages(tmp_path):
    path = tmp_path / "kite.pdf"
    text = b"BT /F1 12 Tf 72 700 Td (A kite is a light frame covered with paper) Tj ET"
    path.write_bytes(pdf_bytes(text))
    pages = list(ingestion.read_pages(path))
    body, _ = ingestion.page_lines(pages[0])
    assert body[0].text == "A kite is a light frame covered with paper"
    assert list(ingestion.read_pages(path, pages=[2])) == []


def test_scanned_page_stops(tmp_path):
    path = tmp_path / "scan.pdf"
    path.write_bytes(pdf_bytes(b"q 500 0 0 700 40 40 cm /Im1 Do Q", image=True))
    with pytest.raises(RuntimeError, match="scan.pdf page 1 has no text layer"):
        list(ingestion.read_pages(path))


def test_check_file(tmp_path):
    path = tmp_path / "kite.pdf"
    with pytest.raises(RuntimeError, match="missing"):
        ingestion.check_file(make_act(), path)
    path.write_bytes(b"kite")
    with pytest.raises(RuntimeError, match="not the file recorded"):
        ingestion.check_file(make_act(), path)
    recorded = hashlib.sha256(b"kite").hexdigest()
    assert ingestion.check_file(make_act(sha256=recorded), path) is None


def test_read_sources_and_links(tmp_path):
    act = make_act().model_dump(mode="json")
    sources = tmp_path / "sources.json"
    data = {"acts": [act, act | {"act_id": "later", "sha256": None}]} | NO_OVERRIDES
    sources.write_text(json.dumps(data), encoding="utf-8")
    acts, overrides = ingestion.read_sources(sources)
    assert [item.act_id for item in acts] == ["kite"]
    assert overrides == NO_OVERRIDES
    links = tmp_path / "links.json"
    row = {"subject": "Kites", "old": ["a-1", "a-2"], "new": ["b-1"], "verified": True}
    links.write_text(json.dumps({"rows": [row]}), encoding="utf-8")
    found = ingestion.read_links(links)
    assert [(x.from_id, x.to_id, x.verified) for x in found] == [
        ("a-1", "b-1", True),
        ("a-2", "b-1", True),
    ]


def links_of(provisions, known, act_id="bns"):
    section = law_section(act_id, "10", "text", provisions)
    found = ingestion.find_links(act_id, [section], known | {"bns-10"})
    return [(link.from_id, link.to_id, link.type.value) for link in found]


KNOWN = {"bns-5", "bns-5-1", "bns-6", "bns-7", "bnss-5", "ipc-5", "ipc-6", "ipc-6a"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Subject to the provisions of section 5, a kite", [("bns-5", "exception")]),
        ("a kite as defined in sub-section (1) of section 5", [("bns-5-1", "definition")]),
        ("within the meaning of section 5(9)", [("bns-5", "definition")]),
        ("an offence punishable with fine under section 5", [("bns-5", "punishment")]),
        ("punishable under sections 5 to 7", [(f"bns-{n}", "punishment") for n in (5, 6, 7)]),
        ("punishable under section 5 of the Indian Penal Code", [("ipc-5", "punishment")]),
        (
            "punishable under section 5, [section 6 or section 6A] of the Indian Penal Code",
            [("ipc-5", "punishment"), ("ipc-6", "punishment"), ("ipc-6a", "punishment")],
        ),
        ("as defined in section 5 of the Kite Companies Act, 1956", []),
        ("punishable under section 5 or that other one of the Kite Code", []),
        ("as defined in section 99", []),
        ("as defined in section 10", []),
        ("the court may use section 5", []),
    ],
)
def test_links_are_read_from_the_words_before_a_reference(text, expected):
    found = links_of([rule("bns-10-1", text)], KNOWN)
    assert found == [("bns-10-1", target, kind) for target, kind in expected]


def test_references_in_provisos_and_exceptions_are_links():
    provisions = [
        rule("bns-10-1", "A kite."),
        rule("bns-10-1-prv-1", "Provided that section 5 applies", "proviso", "bns-10-1"),
        rule("bns-10-1-exc-1", "Except under section 6", "exception", "bns-10-1"),
    ]
    assert links_of(provisions, KNOWN) == [
        ("bns-10-1-prv-1", "bns-5", "proviso"),
        ("bns-10-1-exc-1", "bns-6", "exception"),
    ]
