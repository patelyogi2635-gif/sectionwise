import json
import sys

import pytest
from laws import law_section, load_law

from controllers import retrieval
from core.errors import ErrorCode, app_error
from models.section import SearchMethod
from scripts import evaluate


def scenario(name="kite-1", expected=("bns-1",), **changes):
    values = {
        "id": name,
        "group": "crime_info",
        "split": "dev",
        "language": "en",
        "question": "On 5 August 2024 Ramesh took my stolen kite worth 500 rupees.",
        "offence_date": "2024-08-05",
        "proceedings_date": None,
        "expected_mode": "crime_info",
        "expected_behaviour": "answer",
        "expected_sections": list(expected),
        "forbidden_sections": [],
        "notes": "",
        "reviewed_by": "self",
    }
    return values | changes


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(evaluate, "SCENARIOS", tmp_path / "scenarios.jsonl")
    monkeypatch.setattr(evaluate, "RESULTS", tmp_path / "results")
    return tmp_path


def save(*rows):
    text = "\n".join(json.dumps(row) for row in rows) + "\n"
    evaluate.SCENARIOS.write_text(text, encoding="utf-8")


@pytest.fixture
async def law(db, settings):
    sections = [
        law_section("ipc", "1", "stolen kite"),
        law_section("bns", "1", "stolen kite"),
        law_section("bns", "2", "broken string"),
    ]
    await load_law(db, sections, settings)
    return db


async def run(db, settings, method="text", split="dev"):
    return await evaluate.evaluate_retrieval(db, None, settings, split, SearchMethod(method))


def saved_reports(folder):
    paths = sorted((folder / "results").glob("*.json"))
    return [json.loads(path.read_text(encoding="utf-8")) for path in paths]


def test_question_details_never_reach_the_embedding_service():
    citations, words = evaluate.prepare(
        scenario(question="On 5 August 2024 Ramesh took 500 rupees. Is it IPC 420 cheating?")
    )
    assert [item.label for item in citations] == ["420"]
    assert retrieval.query_problems(words) == []
    assert "Ramesh" not in words and "cheating" in words


def test_every_real_scenario_is_safe_after_cleaning():
    for split in ("dev", "holdout"):
        for row in evaluate.read_scenarios(split):
            assert retrieval.query_problems(evaluate.prepare(row)[1]) == []


async def test_scores_are_counted_and_labelled(folder, law, settings, capsys):
    save(
        scenario(),
        scenario("kite-2", ["bns-1", "bns-2"]),
        scenario("kite-3", reviewed_by=None, expected=[]),
        scenario("kite-4", expected=[]),
        scenario("kite-5", reviewed_by="A. Advocate"),
        scenario("kite-6", split="holdout"),
    )
    assert await run(law, settings) == 0
    report = saved_reports(folder)[0]
    assert report["setup"]["questions"] == "raw everyday question"
    mine = report["scores"]["self-checked"]
    assert (mine["scenarios"], mine["hit_at_1"], mine["top_8"]) == (2, 2, 1)
    assert mine["mean_reciprocal_rank"] == 1.0
    assert report["scores"]["reviewed"]["scenarios"] == 1
    assert report["not_scored"] == {"not checked": 1, "no expected section": 1}
    printed = capsys.readouterr().out
    assert "Scores, self-checked, 2 scenarios" in printed
    assert "1 of 2 (50%)" in printed
    assert "kite-2: expected bns-2, not in the first 30. First: bns-1" in printed
    assert "fewer than 25" in printed
    assert "Ramesh" not in json.dumps(report)


def row(ranks, linked=()):
    return {"ranks": ranks, "linked": list(linked)}


def test_top_8_and_linked_are_separate_numbers():
    rows = [
        row({"a": 1}),
        row({"a": None}, ["a"]),
        row({"a": 4, "b": None}),
        row({"a": None}),
    ]
    scores = evaluate.summarise(rows)
    assert (scores["hit_at_1"], scores["hit_at_3"], scores["hit_at_8"]) == (1, 1, 2)
    assert (scores["top_8"], scores["top_8_or_linked"]) == (1, 2)
    assert scores["mean_reciprocal_rank"] == pytest.approx((1 + 1 / 4) / 4, abs=0.001)


async def test_lower_rank_of_a_miss_is_reported(folder, db, settings):
    sections = [law_section("bns", str(n), "stolen kite") for n in range(1, 10)]
    await load_law(db, sections, settings)
    save(scenario(expected=["bns-9"]))
    await run(db, settings)
    found = saved_reports(folder)[0]["scenarios"][0]
    assert found["ranks"] == {"bns-9": None}
    assert found["lower_ranks"] == {"bns-9": 9}


@pytest.mark.parametrize(
    ("rows", "text"),
    [
        ([scenario(reviewed_by=None, expected=[])], "No dev scenario"),
        ([scenario(expected=["bns-99"])], "do not exist: bns-99"),
    ],
)
async def test_missing_or_wrong_answers_stop_the_run(folder, law, settings, capsys, rows, text):
    save(*rows)
    assert await run(law, settings, "hybrid") == 1
    assert text in capsys.readouterr().out
    assert saved_reports(folder) == []


async def test_vectors_are_saved_and_not_asked_for_twice(folder, settings):
    async def embed(texts, input_type):
        if len(asked) == 1 and not again:
            raise app_error(ErrorCode.MODEL_LIMIT_REACHED)
        asked.append(list(texts))
        return [[1.0, 2.0] for _ in texts]

    asked, again = [], []
    small = settings.model_copy(update={"voyage_batch_tokens": 3})
    texts = ["red kite", "blue kite", "red kite", ""]
    with pytest.raises(Exception, match="503"):
        await evaluate.load_vectors(texts, small, embed)
    again.append(1)
    vectors = await evaluate.load_vectors(texts, small, embed)
    assert asked == [["red kite"], ["blue kite"]]
    assert vectors == {"red kite": [1.0, 2.0], "blue kite": [1.0, 2.0]}
    assert len(asked) == 2 and await evaluate.load_vectors(texts, small, embed) == vectors
    other = small.model_copy(update={"dense_model": "voyage-4-large"})
    await evaluate.load_vectors(["red kite"], other, embed)
    assert len(asked) == 3
    stored = (folder / "results" / "raw" / "vectors-voyage-4-1024.json").read_text()
    assert "kite" not in stored


def test_fake_mode_refuses_to_measure_vectors(monkeypatch, settings, capsys):
    monkeypatch.setattr(sys, "argv", ["evaluate", "--step", "retrieval", "--method", "vector"])
    assert evaluate.main() == 1
    assert "LLM_MODE is fake" in capsys.readouterr().out
