import json

import pytest
from bson.binary import Binary
from fastapi import HTTPException

from controllers import indexing, store
from controllers.llm import estimate_tokens, load_prompt
from models.section import Paragraph, SectionLink, SectionStatus
from samples import make_act, parse_sample

LONG = "word " * 60


def section_from(*texts, **changes):
    from controllers.ingestion import build_provisions

    paragraphs = [
        Paragraph(text=t, page=1, page_end=1, size=10, bold=False, centred=False) for t in texts
    ]
    base = parse_sample()[0][0]
    provisions = build_provisions("kite-1", paragraphs)
    text = "\n".join(texts)
    return base.model_copy(update={"provisions": provisions, "text": text} | changes)


def chunks_of(section, older=None, limit=350):
    return indexing.make_chunks(make_act(), section, older or {}, limit)


def test_every_sub_section_is_its_own_chunk_with_its_proviso():
    section = next(s for s in parse_sample()[0] if s.number == "3")
    chunks = {chunk.chunk_id: chunk for chunk in chunks_of(section)}
    assert "kite-3-1@1" in chunks
    rule = chunks["kite-3-2@1"]
    assert "(a) broken wire" in rule.text
    assert "Provided that a child" in rule.text
    assert "A flies a kite" not in rule.text
    assert any(chunk.kind == "illustration" for chunk in chunks.values())


def test_definitions_are_their_own_chunks():
    section = next(s for s in parse_sample()[0] if s.number == "2")
    assert [chunk.kind for chunk in chunks_of(section)] == ["main", "definition", "definition"]


def test_chunk_text_is_the_stored_text_and_stays_in_its_section():
    for section in parse_sample()[0]:
        stored = {provision.text for provision in section.provisions}
        for chunk in chunks_of(section):
            assert chunk.section_id == section.section_id
            left = chunk.text
            for text in sorted(stored, key=len, reverse=True):
                left = left.replace(text, "")
            assert left.strip() == ""


def test_long_rule_is_split_by_clause_with_the_opening_repeated():
    clauses = [f"({letter}) {LONG};" for letter in "abcd"]
    proviso = "Provided that he may stop."
    section = section_from("(1) Whoever flies a kite shall—", *clauses, proviso)
    chunks = chunks_of(section, limit=200)
    assert len(chunks) > 1
    assert all(chunk.text.startswith("(1) Whoever flies a kite shall—") for chunk in chunks)
    assert all(estimate_tokens(chunk.text) <= 200 for chunk in chunks)
    assert len({chunk.chunk_id for chunk in chunks}) == len(chunks)
    joined = "\n".join(chunk.text for chunk in chunks)
    assert all(joined.count(clause) == 1 for clause in clauses)
    with_proviso = [chunk for chunk in chunks if "Provided that" in chunk.text]
    assert len(with_proviso) == 1


def test_proviso_of_a_clause_stays_with_the_clause():
    section = section_from(
        "(1) Whoever flies a kite shall—",
        f"(a) {LONG};",
        f"(b) {LONG}:",
        "Provided that he may stop.",
    )
    for chunk in chunks_of(section, limit=150):
        assert ("Provided" in chunk.text) <= ("(1) Whoever" in chunk.text)


def test_one_long_clause_is_never_cut():
    section = section_from("word " * 900)
    assert len(chunks_of(section)) == 1


def test_prefix_names_the_place_and_the_older_law():
    section = section_from("(1) One.", "(2) Two.")
    older = {"kite-1-2": ["old-9a"], "kite-10": ["old-77"]}
    first, second = chunks_of(section, older)
    assert first.prefix == "Kite Act | Preliminary | 1 Short title | (1)"
    assert second.prefix.endswith("(2)\nOlder law: OLD 9A.")
    whole = chunks_of(section, {"kite-1": ["old-5"]})
    assert all("OLD 5" in chunk.prefix for chunk in whole)


def test_omitted_section_has_no_chunk_and_status_is_kept():
    sections = parse_sample()[0]
    assert chunks_of(next(s for s in sections if s.number == "4")) == []
    section = section_from("(1) One.", "(2) Two.")
    section.provisions[1].status = SectionStatus.NOT_IN_FORCE
    assert [chunk.status for chunk in chunks_of(section)] == ["in_force", "not_in_force"]


def test_open_end_is_a_far_date():
    assert chunks_of(section_from("One."))[0].effective_to == indexing.OPEN_END


async def load(db, **changes):
    act = make_act(**changes)
    sections, _, _ = parse_sample(act=act)
    await store.upsert_act(db, act)
    await store.upsert_sections(db, "kite", sections)
    return sections


def embedder(dimensions=4, fail_after=None):
    calls = []

    async def embed(texts, input_type):
        if fail_after is not None and len(calls) >= fail_after:
            raise HTTPException(503, {"code": "model_unavailable", "message": "Stopped."})
        calls.append(list(texts))
        return [[0.5] * dimensions for _ in texts]

    embed.calls = calls
    return embed


@pytest.fixture
def small(settings):
    return settings.model_copy(update={"voyage_batch_tokens": 60, "dense_dimensions": 4})


async def test_build_twice_embeds_once(db, small):
    await load(db)
    first = await indexing.build_variant(db, embedder(), small, "prefix")
    assert first["embedded"] == first["chunks"] == len(db.law_chunks.documents)
    assert isinstance(db.law_chunks.documents[0]["vector"], Binary)
    again = embedder()
    second = await indexing.build_variant(db, again, small, "prefix")
    assert second["embedded"] == 0
    assert again.calls == []
    assert len(db.law_chunks.documents) == first["chunks"]


async def test_stopped_build_continues_without_repeating(db, small):
    await load(db)
    first = embedder(fail_after=2)
    with pytest.raises(HTTPException):
        await indexing.build_variant(db, first, small, "prefix")
    done = {text for call in first.calls for text in call}
    assert len(db.law_chunks.documents) == len(done)
    second = embedder()
    await indexing.build_variant(db, second, small, "prefix")
    later = {text for call in second.calls for text in call}
    assert done & later == set()
    assert len(db.law_chunks.documents) == len(done | later)


async def test_status_change_is_saved_without_a_new_vector(db, small):
    sections = await load(db)
    await indexing.build_variant(db, embedder(), small, "prefix")
    sections[0].provisions[0].status = SectionStatus.NOT_IN_FORCE
    await store.upsert_sections(db, "kite", sections)
    again = embedder()
    await indexing.build_variant(db, again, small, "prefix")
    assert again.calls == []
    changed = next(d for d in db.law_chunks.documents if d["chunk_id"] == "kite-1@1")
    assert changed["status"] == "not_in_force"
    assert "vector" in changed


async def test_old_chunks_are_removed_and_variants_are_separate(db, small):
    sections = await load(db)
    await indexing.build_variant(db, embedder(), small, "prefix")
    await store.save_chunks(
        db, [{"chunk_id": "kite-1@1", "variant": "context", "dense_model": small.dense_model}]
    )
    total = len(db.law_chunks.documents)
    await store.upsert_sections(db, "kite", sections[1:])
    result = await indexing.build_variant(db, embedder(), small, "prefix")
    assert result["removed"] == 2
    assert len(db.law_chunks.documents) == total - 2
    assert await store.delete_variant(db, "context") == 0


async def test_build_without_sections_stops(db, small):
    with pytest.raises(RuntimeError, match="load_law"):
        await indexing.build_variant(db, embedder(), small, "prefix")


def test_batches_stay_under_the_limit():
    documents = [{"search_text": "word " * size} for size in (20, 20, 20, 200, 5)]
    batches = list(indexing.make_batches(documents, 60))
    assert [len(batch) for batch in batches] == [2, 1, 1, 1]


async def test_search_indexes_are_created_once(settings):
    from fakes import fake_db

    db = fake_db([])
    await store.create_search_indexes(db, 4)
    await store.create_search_indexes(db, 4)
    names = [index["name"] for index in db.law_chunks.search_indexes]
    assert names == ["law_chunks_vector", "law_chunks_text"]
    assert set((await indexing.wait_for_indexes(db, 0)).values()) == {"ready"}


async def test_waiting_for_an_index_ends(db):
    db.law_chunks.search_indexes[0]["queryable"] = False
    states = await indexing.wait_for_indexes(db, 0)
    assert states["law_chunks_vector"] == "building"


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        ({"chunk_id": "a", "context": "Section 9 is here."}, "digit"),
        ({"chunk_id": "a", "context": "Section ९ is here."}, "digit"),
        ({"chunk_id": "a", "context": "word " * 54}, "tokens"),
        ({"chunk_id": "b", "context": "Kites."}, "unknown"),
        ({"chunk_id": "a", "context": " "}, "empty"),
        ("text", "unknown"),
    ],
)
def test_bad_context_is_rejected(item, reason):
    accepted, rejected = indexing.check_contexts({"contexts": [item]}, {"a"}, 80)
    assert accepted == {}
    assert reason in next(iter(rejected.values()))


@pytest.mark.parametrize("reply", [{}, {"contexts": None}, {"contexts": []}])
def test_reply_without_contexts(reply):
    assert indexing.check_contexts(reply, {"a"}, 80) == ({}, {})


def asker():
    asked = []

    async def ask(prompt, values, schema):
        chunks = json.loads(values["chunks"])
        asked.append(values["section_title"])
        return {"contexts": [{"chunk_id": c["chunk_id"], "context": "Kites."} for c in chunks]}

    ask.asked = asked
    return ask


async def test_contexts_go_on_where_they_stopped(db, small):
    await load(db)
    first = asker()
    result = await indexing.write_contexts(db, first, small, 1)
    assert (result["sections"], result["rejected"]) == (1, [])
    second = asker()
    await indexing.write_contexts(db, second, small, 10)
    assert set(first.asked) & set(second.asked) == set()
    third = asker()
    assert (await indexing.write_contexts(db, third, small, 10))["sections"] == 0
    assert third.asked == []
    saved = db.search_contexts.documents[0]
    assert saved["prompt_version"] == load_prompt("search_context")[1]


async def test_rejected_context_is_not_asked_for_again(db, small):
    await load(db)

    async def bad(prompt, values, schema):
        chunks = json.loads(values["chunks"])
        return {"contexts": [{"chunk_id": c["chunk_id"], "context": "Rule 9."} for c in chunks]}

    result = await indexing.write_contexts(db, bad, small, 10)
    assert result["saved"] == 0
    assert len(result["rejected"]) == len(db.search_contexts.documents) > 0
    assert (await indexing.write_contexts(db, asker(), small, 10))["sections"] == 0
    built = await indexing.build_variant(db, embedder(), small, "context")
    assert built["without_context"] == built["chunks"]


async def test_acts_are_done_in_the_agreed_order(db, small):
    for act_id in ("limitation", "bnss", "registration", "tpa", "bns"):
        act = make_act(act_id)
        await store.upsert_act(db, act)
        section = parse_sample(act=act)[0][0].model_copy(update={"title": act_id})
        await store.upsert_sections(db, act_id, [section])
    ask = asker()
    await indexing.write_contexts(db, ask, small, 10)
    assert ask.asked == ["bns", "tpa", "registration", "bnss", "limitation"]


async def test_context_variant_uses_only_present_contexts(db, small):
    await load(db)
    await indexing.write_contexts(db, asker(), small, 1)
    result = await indexing.build_variant(db, embedder(), small, "context")
    stored = db.law_chunks.documents
    assert result["without_context"] == result["chunks"] - len(stored) > 0
    lines = stored[0]["search_text"].split("\n")
    assert lines[1] == "Kites."
    db.search_contexts.documents[0]["content_hash"] = "changed"
    assert (await indexing.build_variant(db, embedder(), small, "context"))[
        "without_context"
    ] > result["without_context"]


async def test_older_sections_are_read_from_links(db):
    link = SectionLink(from_id="old-1", to_id="kite-1", type="replaced_by", subject="Kites")
    await store.replace_links(db, [link])
    assert await store.older_sections(db) == {"kite-1": ["old-1"]}


