import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
import respx
from fastapi import HTTPException
from google.genai.errors import APIError

from controllers import llm

URL = "https://voyage.test/v1/embeddings"


@pytest.fixture
def clock(monkeypatch):
    state = SimpleNamespace(now=1000.0, slept=[])

    async def sleep(seconds, *_):
        state.slept.append(seconds)
        state.now += seconds

    monkeypatch.setattr(llm.time, "monotonic", lambda: state.now)
    monkeypatch.setattr(asyncio, "sleep", sleep)
    return state


@pytest.fixture
def live(settings):
    return settings.model_copy(
        update={
            "llm_mode": "live",
            "voyage_base_url": "https://voyage.test/v1",
            "dense_dimensions": 2,
        }
    )


def reply(count, tokens=30):
    data = [{"index": i, "embedding": [float(i), 1.0]} for i in reversed(range(count))]
    return httpx.Response(200, json={"data": data, "usage": {"total_tokens": tokens}})


async def embed(live, db, texts=("one", "two"), limiter=None):
    async with httpx.AsyncClient() as http:
        return await llm.embed_texts(
            texts,
            "document",
            settings=live,
            http=http,
            db=db,
            limiter=limiter or llm.new_limiter(100, 100000),
        )


async def test_fake_vectors_are_fixed(settings, db):
    first = await embed(settings, db, ("kite", "string"))
    assert first == await embed(settings, db, ("kite", "string"))
    assert first[0] != first[1]
    assert len(first[0]) == settings.dense_dimensions
    assert db.usage_counters.documents == []


@respx.mock
async def test_vectors_come_back_in_the_order_of_the_texts(live, db):
    route = respx.post(URL).mock(return_value=reply(2))
    assert await embed(live, db) == [[0.0, 1.0], [1.0, 1.0]]
    body = json.loads(route.calls[0].request.content)
    assert body["input_type"] == "document"
    assert body["input"] == ["one", "two"]
    counter = db.usage_counters.documents[0]
    assert (counter["requests"], counter["tokens"]) == (1, 30)


@respx.mock
async def test_temporary_failure_is_retried_and_counted(live, db, clock):
    busy = httpx.Response(429, headers={"retry-after": "7"})
    respx.post(URL).mock(side_effect=[busy, httpx.ReadTimeout("slow"), reply(2)])
    assert len(await embed(live, db)) == 2
    assert clock.slept[0] == 7
    assert db.usage_counters.documents[0]["requests"] == 3


@respx.mock
@pytest.mark.parametrize(
    ("status", "calls", "code"),
    [
        (400, 1, "model_unavailable"),
        (401, 1, "model_unavailable"),
        (403, 1, "model_unavailable"),
        (500, 3, "model_unavailable"),
        (429, 3, "model_limit_reached"),
    ],
)
async def test_failure_stops_after_the_allowed_attempts(live, db, clock, status, calls, code):
    route = respx.post(URL).mock(return_value=httpx.Response(status))
    with pytest.raises(HTTPException) as error:
        await embed(live, db)
    assert error.value.detail["code"] == code
    assert route.call_count == calls


@respx.mock
async def test_very_long_retry_after_is_not_waited_for(live, db, clock):
    busy = httpx.Response(429, headers={"retry-after": "3600"})
    route = respx.post(URL).mock(return_value=busy)
    with pytest.raises(HTTPException):
        await embed(live, db)
    assert route.call_count == 1
    assert clock.slept == []


@respx.mock
async def test_reply_with_a_missing_vector_is_refused(live, db):
    respx.post(URL).mock(return_value=reply(1))
    with pytest.raises(HTTPException):
        await embed(live, db)


async def test_limiter_holds_at_three_requests_a_minute(clock):
    limiter = llm.new_limiter(3, 100000)
    times = [(await llm.wait_turn(limiter, 10))[0] for _ in range(7)]
    for start in range(len(times) - 3):
        assert times[start + 3] - times[start] >= 60


async def test_limiter_holds_the_token_limit(clock):
    limiter = llm.new_limiter(3, 1000)
    first = await llm.wait_turn(limiter, 600)
    second = await llm.wait_turn(limiter, 600)
    assert second[0] - first[0] >= 60


async def test_limiter_lets_one_large_request_through(clock):
    assert await llm.wait_turn(llm.new_limiter(3, 1000), 5000)


async def test_limiter_holds_for_requests_at_the_same_time(clock):
    limiter = llm.new_limiter(3, 100000)
    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(llm.wait_turn(limiter, 1)) for _ in range(6)]
    times = sorted(task.result()[0] for task in tasks)
    assert times[3] - times[0] >= 60


def gemini(*outcomes):
    calls = []
    left = list(outcomes)

    async def generate_content(**request):
        calls.append(request)
        outcome = left.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        usage = SimpleNamespace(total_token_count=9)
        return SimpleNamespace(text=outcome, usage_metadata=usage)

    models = SimpleNamespace(generate_content=generate_content)
    return SimpleNamespace(aio=SimpleNamespace(models=models), calls=calls)


VALUES = dict.fromkeys(
    ("act_title", "chapter", "section_title", "section_text", "chunks"), "{{chunks}} kite"
)


async def ask(settings, db, client):
    limiter = llm.new_limiter(100)
    return await llm.write_public_json(
        "search_context", VALUES, {}, settings=settings, client=client, db=db, limiter=limiter
    )


async def test_json_reply(live, db):
    client = gemini('{"contexts": []}')
    assert await ask(live, db, client) == {"contexts": []}
    assert client.calls[0]["config"].response_mime_type == "application/json"
    assert db.usage_counters.documents[0]["tokens"] == 9


async def test_reply_that_is_not_an_object_gives_nothing(live, db):
    assert await ask(live, db, gemini("sorry")) == {}
    assert await ask(live, db, gemini("[1]")) == {}


async def test_gemini_retry_and_refusal(live, db, clock):
    client = gemini(APIError(503, {}), "{}")
    assert await ask(live, db, client) == {}
    assert len(client.calls) == 2
    with pytest.raises(HTTPException):
        await ask(live, db, gemini(APIError(400, {}), "{}"))


async def test_daily_limit_stops_before_sending(live, db):
    limited = live.model_copy(update={"gemini_rpd": 1})
    await ask(limited, db, gemini("{}"))
    client = gemini("{}")
    with pytest.raises(HTTPException) as error:
        await ask(limited, db, client)
    assert error.value.detail["code"] == "model_limit_reached"
    assert client.calls == []


async def test_fake_json_needs_no_client(settings, db):
    assert "contexts" in await ask(settings, db, None)


async def test_live_json_without_a_key_names_the_setting(live, db):
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        await ask(live.model_copy(update={"gemini_api_key": None}), db, None)


def test_values_are_never_read_as_placeholders():
    filled = llm.fill_prompt("search_context", VALUES)
    assert "{{chunks}} kite" in filled
    assert "{{act_title}}" not in filled
