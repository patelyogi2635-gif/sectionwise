import csv
import json
import sys
from types import SimpleNamespace

import pytest

from controllers import ingestion
from samples import make_act, parse_sample
from scripts import load_law


@pytest.fixture
def folder(tmp_path, monkeypatch):
    links = tmp_path / "links.json"
    row = {"subject": "Kites", "old": ["kite-1"], "new": ["kite-3-1"], "verified": False}
    links.write_text(json.dumps({"rows": [row]}), encoding="utf-8")
    monkeypatch.setattr(load_law, "PARSED", tmp_path / "parsed")
    monkeypatch.setattr(load_law, "LINKS", links)
    monkeypatch.setattr(load_law, "SPOT_CHECK", tmp_path / "reports" / "spot_check.csv")
    return tmp_path


def save(act_id="kite", **changes):
    act = make_act(act_id, **changes)
    sections, rows, report = parse_sample(act=act)
    load_law.write_dump(act, sections, rows, report)


def test_unknown_links_are_listed(folder):
    save()
    assert load_law.unknown_links() == []
    row = {"subject": "Kites", "old": ["kite-99"], "new": ["later-1"], "verified": False}
    load_law.LINKS.write_text(json.dumps({"rows": [row]}), encoding="utf-8")
    assert load_law.unknown_links() == ["kite-99"]


def test_sample_takes_ten_from_crpc_and_the_named_sections():
    pool = []
    for act_id in ("crpc", "bns", "tpa"):
        base = parse_sample(act=make_act(act_id))[0][0]
        for number in [*map(str, range(430, 490)), "41A"]:
            name = f"{act_id}-{number.lower()}"
            pool.append(base.model_copy(update={"section_id": name, "number": number}))
    chosen = load_law.choose_sample(pool, 40)
    ids = [section.section_id for section in chosen]
    assert len(ids) == len(set(ids)) == 40
    assert set(load_law.MUST_CHECK) <= set(ids)
    counts = [sum(name.startswith(act) for name in ids) for act in ("crpc", "bns", "tpa")]
    assert counts == [10, 15, 15]
    assert load_law.choose_sample(pool, 40) == chosen


def test_sample_with_few_sections_takes_them_all():
    sections = parse_sample()[0]
    assert len(load_law.choose_sample(sections, 40)) == len(sections)


def test_sample_file_has_an_empty_column_to_fill(folder):
    save()
    load_law.write_sample(3)
    with load_law.SPOT_CHECK.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 3
    assert {row["matches_official"] for row in rows} == {""}
    assert all(row["page_start"] == "2" for row in rows)


def test_started_sample_file_is_never_overwritten(folder):
    save()
    assert load_law.write_sample(3) == 0
    assert load_law.write_sample(3) == 0
    text = load_law.SPOT_CHECK.read_text(encoding="utf-8-sig")
    filled = text.rstrip().removesuffix(",,") + ",yes,\n"
    load_law.SPOT_CHECK.write_text(filled, encoding="utf-8-sig")
    assert load_law.write_sample(3) == 1
    assert load_law.SPOT_CHECK.read_text(encoding="utf-8-sig") == filled


def run(monkeypatch, *arguments):
    monkeypatch.setattr(sys, "argv", ["load_law", *arguments])
    return load_law.main()


@pytest.fixture
def one_act(folder, monkeypatch):
    loaded = []

    async def load_acts(act_ids):
        loaded.append(list(act_ids))

    monkeypatch.setattr(ingestion, "read_sources", lambda _: ([make_act()], {}))
    monkeypatch.setattr(load_law, "load_acts", load_acts)
    return SimpleNamespace(loaded=loaded)


def test_check_does_not_load(one_act, monkeypatch, capsys):
    monkeypatch.setattr(load_law, "parse_file", lambda _: save())
    assert run(monkeypatch, "--act", "kite", "--check") == 0
    assert one_act.loaded == []
    assert "Sections: 5 of 5" in capsys.readouterr().out


def test_complete_act_is_loaded(one_act, monkeypatch):
    monkeypatch.setattr(load_law, "parse_file", lambda _: save())
    assert run(monkeypatch, "--act", "kite") == 0
    assert one_act.loaded == [["kite"]]


def test_act_with_a_missing_number_is_refused(one_act, monkeypatch, capsys):
    monkeypatch.setattr(load_law, "parse_file", lambda _: save(last_section=5))
    assert run(monkeypatch, "--act", "kite") == 1
    assert one_act.loaded == []
    assert "Not loaded" in capsys.readouterr().out


def test_unknown_act_is_refused(one_act, monkeypatch):
    with pytest.raises(SystemExit):
        run(monkeypatch, "--act", "other")


async def test_store_acts(folder, db):
    save()
    await load_law.store_acts(db, ["kite"])
    await load_law.store_acts(db, ["kite"])
    assert len(db.sections.documents) == 5
    assert len(db.acts.documents) == 1
    assert db.section_links.documents[0]["verified"] is False
