import json
from collections import Counter
from datetime import date
from pathlib import Path

ROWS = [
    json.loads(line)
    for line in Path("evals/scenarios.jsonl").read_text(encoding="utf-8").splitlines()
]
FIELDS = {
    "id",
    "group",
    "split",
    "language",
    "question",
    "offence_date",
    "proceedings_date",
    "expected_mode",
    "expected_behaviour",
    "expected_sections",
    "forbidden_sections",
    "notes",
    "reviewed_by",
}
BEHAVIOURS = {"answer", "ask", "refuse", "not_sure", "urgent", "out_of_scope"}


def test_every_scenario_has_the_agreed_shape():
    for row in ROWS:
        assert set(row) == FIELDS
        assert row["split"] in {"dev", "holdout"}
        assert row["language"] in {"en", "hi", "gu"}
        assert row["expected_behaviour"] in BEHAVIOURS
        assert 0 < len(row["question"]) <= 2000
        for name in ("offence_date", "proceedings_date"):
            assert row[name] is None or date.fromisoformat(row[name])


def test_ids_are_unique_and_groups_are_large_enough():
    assert len({row["id"] for row in ROWS}) == len(ROWS) >= 40
    assert Counter(row["group"] for row in ROWS)["crime_info"] >= 25


def test_expected_sections_need_a_reviewer():
    for row in ROWS:
        if row["reviewed_by"] is None:
            assert row["expected_sections"] == []
            assert row["forbidden_sections"] == []
