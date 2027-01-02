import asyncio
import time
from datetime import date
from functools import partial

import httpx
import pytest
from laws import law_act, law_section, load_law, rule
from pymongo.errors import OperationFailure, ServerSelectionTimeoutError

from controllers import llm, retrieval, rules, store
from core.errors import ErrorCode, app_error
from models.section import SearchMethod, SearchMode, SectionLink, SectionStatus

TODAY = date(2027, 1, 2)
CRIME = SearchMode.CRIME_INFO


def decide(offence=None, proceedings=None, mode=CRIME, **more):
    spans = [rules.read_date(text, TODAY) for text in (offence, proceedings)]
    return rules.decide(mode, *spans, TODAY, **more)


def embed_as(vector):
    async def embed(texts, input_type):
        assert input_type == "query"
        return [vector for _ in texts]

    return embed


async def find(db, settings, query, offence=None, embed=None, mode=CRIME, **more):
    citations, words = retrieval.split_question(query)
    decision = more.pop("decision", None) or decide(offence, mode=mode)
    queries = more.pop("queries", [words])
    return await retrieval.search_law(
        db, embed, settings, mode, decision, citations, queries, **more
    )


def ids(result):
    return [hit.section_id for hit in result.results]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("BNS 318", [("bns", "318")]),
        ("section 318(4) of BNS", [("bns", "318(4)")]),
        ("section 318 (4)(a) of the Bharatiya Nyaya Sanhita, 2023", [("bns", "318(4)(a)")]),
        ("sub-section (4) of section 318 of BNS", [("bns", "318(4)")]),
        ("IPC 420", [("ipc", "420")]),
        ("498A IPC", [("ipc", "498A")]),
        ("s. 41A CrPC", [("crpc", "41A")]),
        ("Cr.P.C. section 41-A", [("crpc", "41A")]),
        ("sec 482", [(None, "482")]),
        ("What is section 482?", [(None, "482")]),
        ("धारा 420", [(None, "420")]),
        ("IPC की धारा ४२०", [("ipc", "420")]),
        ("કલમ 420ની સજા", [(None, "420")]),
        ("આઈપીસીની કલમ ૪૨૦", [("ipc", "420")]),
        ("dhara 420 IPC", [("ipc", "420")]),
        ("under the BNSS, what does section 482 say", [("bnss", "482")]),
        (
            "sections 406, 420 and 441 to 443 IPC",
            [("ipc", n) for n in "406 420 441 442 443".split()],
        ),
        ("BNS 318 and IPC 420", [("bns", "318"), ("ipc", "420")]),
        (
            "section 376, [section 376A] or 376B of the Indian Penal Code",
            [("ipc", "376"), ("ipc", "376A"), ("ipc", "376B")],
        ),
        ("section 420 and 2 men", [(None, "420")]),
        ("BNS 2023", []),
        ("I paid 40,000 rupees in June 2024", []),
        ("My friends. 5 people came", []),
        ("", []),
    ],
)
def test_citations(text, expected):
    citations, _ = retrieval.split_question(text)
    assert [(item.act_id, item.label) for item in citations] == expected


def test_an_unknown_act_is_not_treated_as_no_act():
    citations, _ = retrieval.split_question("section 138 of the Kite Instruments Act")
    assert citations[0].other_act
    assert not retrieval.split_question("section 138 of this Act")[0][0].other_act


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("What is section 482?", ""),
        ("What is the punishment for section 420?", ""),
        ("Is BNS 106(2) in force? A driver hit a person", "Is in force? A driver hit a person"),
        ("theft", "theft"),
    ],
)
def test_words_left_for_search(text, left):
    assert retrieval.split_question(text)[1] == left


@pytest.mark.parametrize(
    "text",
    [
        "420, " * 400,
        "section " * 250,
        "[" * 2000,
        "section" + " " * 1990,
        "1" * 2000,
        "(a) of " * 280,
    ],
)
def test_hostile_questions_are_read_quickly(text):
    started = time.perf_counter()
    retrieval.query_problems(retrieval.split_question(text)[1])
    assert time.perf_counter() - started < 1


@pytest.mark.parametrize(
    ("query", "problem"),
    [
        ("cheating by 2 persons", "number"),
        ("cheating in the month of june", "date"),
        ("cheating of fifty thousand rupees", "amount"),
        ("cheating by [NAME] of property", "redaction mark"),
        ("cheating by Ramesh of property", "name"),
        ("my name is ramesh", "name"),
        ("मेरा नाम रमेश है", "name"),
        ("૫૦ રૂપિયા", "number"),
    ],
)
def test_unsafe_queries_are_named(query, problem):
    assert problem in retrieval.query_problems(query)


@pytest.mark.parametrize(
    "query",
    [
        "cheating and dishonestly inducing delivery of property",
        "Bail before arrest from the High Court or Court of Session",
        "a person may march in a procession",
        "Transfer of property by sale deed. Must it be registered?",
    ],
)
def test_statute_language_is_safe(query):
    assert retrieval.query_problems(query) == []


def test_details_are_removed_from_invented_questions():
    text = "In June 2024 Ramesh from Surat took ₹40,000 or 2 lakh rupees from me on Monday."
    cleaned = retrieval.remove_details(text)
    assert retrieval.query_problems(cleaned) == []
    assert cleaned == "In from took or from me on."
    dated = "It was forged in March 2023. What is this? He paid 1,500.50, then left."
    assert retrieval.remove_details(dated) == "It was forged in. What is this? He paid, then left."


async def load_numbers(db, settings):
    parts = [
        rule("bns-106-1", "careless kite"),
        rule("bns-106-2", "careless kite and run", status="not_in_force"),
    ]
    sections = [
        law_section("ipc", "482", "false kite mark"),
        law_section("crpc", "482", "kite court powers"),
        law_section("bnss", "482", "kite bail"),
        law_section("bns", "106", "careless kite", parts),
        law_section("bns", "318", "kite cheating"),
    ]
    await load_law(db, sections, settings)


async def test_number_without_an_act_gives_every_match(db, settings):
    await load_numbers(db, settings)
    result = await find(db, settings, "section 482")
    assert [m.act_id for m in result.exact[0].matches] == ["bnss", "crpc", "ipc"]
    assert result.ask_which_act
    assert all(hit.exact for hit in result.results)
    assert len(result.results) == 3


async def test_named_act_gives_one_match(db, settings):
    await load_numbers(db, settings)
    result = await find(db, settings, "section 482 of BNSS")
    assert ids(result) == ["bnss-482"]
    assert not result.ask_which_act


@pytest.mark.parametrize(
    ("query", "outcome"),
    [
        ("BNS 999", "not_found"),
        ("BNS 31", "not_found"),
        ("BNS 318(9)", "not_found"),
        ("section 318 of the TPA", "act_not_loaded"),
        ("section 318 of the Kite Act", "act_not_loaded"),
    ],
)
async def test_a_near_number_is_never_returned(db, settings, query, outcome):
    await load_numbers(db, settings)
    result = await find(db, settings, query)
    assert result.exact[0].outcome == outcome
    assert result.exact[0].matches == result.results == []


async def test_named_law_that_does_not_apply_is_shown_but_not_ranked(db, settings):
    await load_numbers(db, settings)
    old = await find(db, settings, "IPC 482", "2024-08-10")
    assert not old.exact[0].matches[0].applies
    assert old.results == []
    waiting = await find(db, settings, "BNS 106(2)", "2024-08-10")
    assert waiting.exact[0].matches[0].status == SectionStatus.NOT_IN_FORCE
    assert waiting.results == []


async def load_kites(db, settings):
    waiting = [rule("bns-3-1", "torn kite"), rule("bns-3-2", "burnt kite", status="not_in_force")]
    gujarat = [
        rule("bns-4", "plain rule", "main"),
        rule("bns-4-gj-1", "dusk kite", "amendment", "bns-4", state="GJ"),
        rule("bns-4-gj-2", "dawn kite", "amendment", "bns-4", status="pending_check", state="GJ"),
    ]
    sections = [
        law_section("ipc", "1", "stolen kite"),
        law_section("bns", "1", "stolen kite"),
        law_section("bns", "2", "broken kite"),
        law_section("bns", "3", "torn kite", waiting),
        law_section("bns", "4", "plain rule", gujarat),
        law_section("tpa", "5", "sold kite"),
    ]
    vectors = {"ipc-1": [0.9, 0.0], "bns-1": [0.9, 0.0], "bns-2": [0.0, 0.9], "tpa-5": [0.2, 0.2]}
    await load_law(db, sections, settings, vectors)


@pytest.mark.parametrize(("offence", "act"), [("2024-06-30", "ipc"), ("2024-07-01", "bns")])
@pytest.mark.parametrize("method", list(SearchMethod))
async def test_the_date_decides_the_act(db, settings, offence, act, method):
    await load_kites(db, settings)
    result = await find(db, settings, "stolen kite", offence, embed_as([1.0, 0.0]), method=method)
    assert ids(result)[0] == f"{act}-1"
    assert {hit.act_id for hit in result.results} == {act}
    assert not result.text_only


async def test_a_waiting_provision_is_never_returned(db, settings):
    await load_kites(db, settings)
    result = await find(db, settings, "burnt dawn kite", "2024-08-10", embed_as([0.5, 0.5]))
    found = {name for hit in result.results for name in hit.provision_ids}
    assert {"bns-3-1", "bns-4-gj-1"} <= found
    assert not found & {"bns-3-2", "bns-4-gj-2"}
    text = " ".join(p.text for section in result.context for p in section.provisions)
    assert "burnt" not in text and "dawn" not in text


async def test_a_wrong_index_entry_is_stopped_by_the_second_check(db, settings):
    await load_kites(db, settings)
    for chunk in db.law_chunks.documents:
        chunk["status"] = "in_force"
    result = await find(db, settings, "burnt kite", "2024-08-10")
    assert "bns-3-2" not in {name for hit in result.results for name in hit.provision_ids}


async def test_another_variant_or_model_is_never_returned(db, settings):
    await load_kites(db, settings)
    other = settings.model_copy(update={"search_variant": "context"})
    assert (await find(db, other, "stolen kite", embed=embed_as([1.0, 0.0]))).results == []
    other = settings.model_copy(update={"dense_model": "other"})
    assert (await find(db, other, "stolen kite", embed=embed_as([1.0, 0.0]))).results == []


async def test_both_laws_take_turns_when_the_date_is_unknown(db, settings):
    sections = [law_section("ipc", str(n), "kite kite stolen") for n in range(1, 10)]
    sections += [law_section("bns", str(n), "kite") for n in range(1, 10)]
    await load_law(db, sections, settings)
    result = await find(db, settings, "stolen kite")
    assert [hit.act_id for hit in result.results] == ["bns", "ipc"] * 4
    assert [hit.rank for hit in result.results] == list(range(1, 9))
    new, old = result.results[:2]
    assert (new.law, new.in_force_from, new.in_force_to) == ("BNS", date(2024, 7, 1), None)
    assert (old.law, old.in_force_to) == ("IPC", date(2024, 6, 30))


async def test_chunks_are_grouped_and_order_is_stable(db, settings):
    parts = [rule("bns-7-1", "red kite"), rule("bns-7-2", "red kite flown")]
    same = [law_section("bns", number, "red kite") for number in ("9", "8")]
    await load_law(db, [*same, law_section("bns", "7", "red kite", parts)], settings)
    first = await find(db, settings, "red kite", "2024-08-10", embed_as([1.0, 0.0]))
    assert sorted(ids(first)) == ["bns-7", "bns-8", "bns-9"]
    seven = next(hit for hit in first.results if hit.section_id == "bns-7")
    assert sorted(seven.provision_ids) == ["bns-7-1", "bns-7-2"]
    chunks = [
        {"chunk_id": f"{n}@1", "section_id": n, "provision_id": n, "score": 0.5, "found_by": {}}
        for n in ("b", "c", "a")
    ]
    for order in (chunks, chunks[::-1]):
        assert [g["key"][0] for g in retrieval.group_chunks(order)] == ["a", "b", "c"]


async def test_python_fusion_gives_the_same_result(db, settings):
    await load_kites(db, settings)
    embed = embed_as([1.0, 0.0])
    first = await find(db, settings, "stolen kite", "2024-08-10", embed)
    db.law_chunks.rejects_fusion = True
    second = await find(db, settings, "stolen kite", "2024-08-10", embed)
    assert (first.fusion, second.fusion) == ("mongodb", "python")
    assert first.results == second.results
    top = first.results[0]
    assert (top.vector_rank, top.text_rank) == (1, 1)
    assert (top.vector_score, top.text_score) == (0.9, 2.0)
    assert top.score == pytest.approx(2 / 61)


async def test_a_slow_database_is_not_asked_twice(db, settings):
    async def slow(*_, **__):
        calls.append(1)
        raise OperationFailure("too slow", 50)

    calls = []
    await load_kites(db, settings)
    db.law_chunks.aggregate = slow
    with pytest.raises(OperationFailure):
        await find(db, settings, "stolen kite", "2024-08-10")
    assert len(calls) == 1


async def test_a_database_failure_keeps_its_type(db, settings):
    async def down(*_, **__):
        raise ServerSelectionTimeoutError("down")

    await load_kites(db, settings)
    db.law_chunks.aggregate = down
    with pytest.raises(ServerSelectionTimeoutError):
        await find(db, settings, "stolen kite")


async def slow_embed(texts, input_type):
    await asyncio.sleep(30)


async def failed_embed(texts, input_type):
    raise app_error(ErrorCode.MODEL_LIMIT_REACHED)


@pytest.mark.parametrize("embed", [slow_embed, failed_embed, None])
async def test_text_search_goes_on_without_vectors(db, settings, embed):
    await load_kites(db, settings)
    quick = settings.model_copy(update={"query_embed_seconds": 0.02})
    result = await find(db, quick, "stolen kite", "2024-08-10", embed)
    assert result.text_only
    assert ids(result)[0] == "bns-1"
    assert result.strength is None


async def test_users_never_wait_long_for_the_limiter(db, settings):
    await load_kites(db, settings)
    live = settings.model_copy(update={"llm_mode": "live", "query_embed_seconds": 0.1})
    limiter = llm.new_limiter(1)
    await llm.wait_turn(limiter, 1)
    async with httpx.AsyncClient() as http:
        embed = partial(llm.embed_texts, settings=live, http=http, db=db, limiter=limiter)
        started = time.monotonic()
        jobs = [find(db, live, "stolen kite", "2024-08-10", embed) for _ in range(10)]
        results = await asyncio.gather(*jobs)
    assert time.monotonic() - started < 2
    assert all(result.text_only and ids(result)[0] == "bns-1" for result in results)
    assert len(limiter["calls"]) == 1
    assert not limiter["lock"].locked()


async def test_cancelling_a_search_is_not_swallowed(db, settings):
    await load_kites(db, settings)
    task = asyncio.create_task(find(db, settings, "stolen kite", embed=slow_embed))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_an_unsafe_query_is_not_used_at_all(db, settings):
    async def embed(texts, input_type):
        sent.extend(texts)
        return [[1.0, 0.0] for _ in texts]

    sent = []
    await load_kites(db, settings)
    queries = ["stolen kite", "kite of Ramesh", "torn kite", "sold kite"]
    result = await find(db, settings, "", "2024-08-10", embed, queries=queries)
    assert sent == ["stolen kite", "torn kite"]
    assert result.rejected_queries == [["name"]]
    pipelines = db.law_chunks.calls[-1][1][0]["$rankFusion"]["input"]["pipelines"]
    assert sorted(pipelines) == ["text_0", "text_1", "vector_0", "vector_1"]
    assert "Ramesh" not in str(db.law_chunks.calls)


async def test_property_search_stays_out_of_criminal_law(db, settings):
    await load_kites(db, settings)
    result = await find(db, settings, "stolen kite", mode=SearchMode.PROPERTY_BUY)
    assert ids(result) == ["tpa-5"]
    nothing = await find(db, settings, "missing words", mode=SearchMode.PROPERTY_BUY)
    assert nothing.weak and not nothing.retried


async def test_a_weak_search_is_tried_once_more_with_more_acts(db, settings):
    await load_kites(db, settings)
    result = await find(db, settings, "sold", "2024-08-10")
    assert result.retried and not result.weak
    assert ids(result) == ["tpa-5"]
    assert set(result.filter.lanes[0]) >= {"bns", "bnss", "tpa"}
    assert result.filter.states == ["IN", "GJ"]
    nothing = await find(db, settings, "missing", "2024-08-10")
    assert nothing.retried and nothing.weak and nothing.results == []


async def test_the_threshold_decides_what_is_weak(db, settings):
    await load_kites(db, settings)
    embed = embed_as([1.0, 0.0])
    unset = await find(db, settings, "stolen kite", "2024-08-10", embed)
    assert not unset.weak and not unset.retried
    assert unset.strength == pytest.approx((0.9 + 1) / 2)
    strict = settings.model_copy(update={"weak_search_strength": 0.99})
    result = await find(db, strict, "stolen kite", "2024-08-10", embed)
    assert result.weak and result.retried


def link(from_id, to_id, kind, verified=False):
    return SectionLink(from_id=from_id, to_id=to_id, type=kind, subject="printed", source="text")


async def load_links(db, settings):
    sections = [
        law_section("bns", "1", "stolen kite"),
        *(law_section("bns", str(number), "other rule") for number in range(2, 6)),
        law_section("bnss", "9", "kite court"),
        law_section("ipc", "3", "old rule"),
    ]
    await load_law(db, sections, settings)
    links = [
        link("bns-1", "bnss-9", "punishment"),
        link("bns-1", "bns-2", "proviso"),
        link("bns-1", "bns-3", "punishment"),
        link("bns-1", "bns-4", "definition"),
        link("bns-4", "bns-5", "definition"),
        link("bns-1", "ipc-3", "definition"),
        link("bns-1", "bns-77", "definition"),
    ]
    await store.replace_links(db, links)


async def test_linked_provisions_are_ordered_and_marked(db, settings):
    await load_links(db, settings)
    result = await find(db, settings, "stolen", "2024-08-10")
    assert ids(result) == ["bns-1"]
    assert [item.to_id for item in result.linked] == ["bns-4", "bns-3", "bns-2", "bnss-9"]
    groups = [item.group for item in result.linked]
    assert groups == ["definition", "punishment", "exception", "procedure"]
    assert [s.section_id for s in result.context] == ["bns-1", "bns-4", "bns-3", "bns-2", "bnss-9"]


async def test_linked_provisions_have_a_limit(db, settings):
    await load_links(db, settings)
    small = settings.model_copy(update={"linked_limit": 2})
    result = await find(db, small, "stolen", "2024-08-10")
    assert [item.to_id for item in result.linked] == ["bns-4", "bns-3"]


def long_section():
    main = rule("bns-1", "opening line", "main")
    parts = [
        rule("bns-1-1", "first " * 20, parent="bns-1"),
        rule("bns-1-2", "second " * 20, parent="bns-1"),
        rule("bns-1-2-a", "clause words", "clause", "bns-1-2"),
        rule("bns-1-2-prv-1", "unless", "proviso", "bns-1-2"),
        rule("bns-1-2-ill", "drawing " * 50, "illustration", "bns-1-2"),
        rule("bns-1-exc-1", "except", "exception", "bns-1"),
        rule("bns-1-exc-1-a", "except part", "clause", "bns-1-exc-1"),
    ]
    return law_section("bns", "1", "long", [main, *parts])


def names(section):
    return [provision.provision_id for provision in section.provisions]


def test_a_long_section_gives_its_matched_rule_with_its_limits():
    context, left_out = retrieval.fit_budget([(long_section(), ["bns-1-2-a"])], 200, 100)
    assert left_out == 0
    assert not context[0].whole
    assert names(context[0]) == [
        "bns-1",
        "bns-1-2",
        "bns-1-2-a",
        "bns-1-2-prv-1",
        "bns-1-exc-1",
        "bns-1-exc-1-a",
    ]
    assert context[0].provisions[1].text == "second " * 20


def test_a_long_section_named_as_a_whole_keeps_every_rule():
    parts = [p for p in long_section().provisions if p.provision_id != "bns-1"]
    section = law_section("bns", "1", "long", parts)
    context, _ = retrieval.fit_budget([(section, ["bns-1"])], 200, 100)
    assert names(context[0]) == [p.provision_id for p in parts if p.kind != "illustration"]


def test_budget_is_filled_in_rank_order_and_never_passed():
    sections = [law_section("bns", str(n), "word " * 20) for n in (3, 1, 2)]
    context, left_out = retrieval.fit_budget([(s, [s.section_id]) for s in sections], 65, 100)
    assert [item.section_id for item in context] == ["bns-3", "bns-1"]
    assert sum(item.tokens for item in context) <= 65
    assert left_out == 1


async def test_forced_provision_comes_first_or_gives_a_warning(db, settings):
    mode = SearchMode.PROPERTY_BUY
    decision = decide(mode=mode, agricultural_land=True)
    await load_kites(db, settings)
    missing = await find(db, settings, "sold kite", mode=mode, decision=decision)
    assert any("gj-tenancy-63" in warning for warning in missing.warnings)
    await load_law(db, [law_section("gj-tenancy", "63", "farm kite")], settings)
    found = await find(db, settings, "sold kite", mode=mode, decision=decision)
    assert found.context[0].section_id == "gj-tenancy-63"
    assert not any("gj-tenancy-63" in warning for warning in found.warnings)


async def test_old_offences_warn_about_the_wording(db, settings):
    await load_kites(db, settings)
    result = await find(db, settings, "stolen kite", "2019-05-01")
    assert rules.REVIEW_WARNING in result.warnings
    assert any("IPC" in text and "2020-01-01" in text for text in result.warnings)


async def test_search_log_holds_no_words_of_the_question(db, settings, capsys):
    await load_kites(db, settings)
    await find(db, settings, "stolen kite", "2024-08-10", failed_embed)
    printed = capsys.readouterr().out
    assert "law_search_done" in printed
    assert "stolen" not in printed


def test_an_act_that_is_not_loaded_still_has_a_name():
    acts = {"bns": law_act("bns")}
    assert retrieval.acts_short(acts, "bns") == retrieval.acts_short(acts, "BNS") == "BNS"
