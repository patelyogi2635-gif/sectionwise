import asyncio

import httpx
import pytest
from pymongo.errors import ServerSelectionTimeoutError

import main
from core.clients import get_db


@pytest.fixture
async def client(db):
    main.app.dependency_overrides[get_db] = lambda: db
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as opened:
        yield opened
    main.app.dependency_overrides.clear()


async def test_health_is_ok_when_everything_is_ready(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "mongodb": "up",
        "search_indexes": {"law_chunks_vector": "ready", "law_chunks_text": "ready"},
    }


async def test_health_shows_a_building_and_a_missing_index(client, db):
    db.law_chunks.search_indexes[:] = [{"name": "law_chunks_vector", "queryable": False}]
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["search_indexes"] == {
        "law_chunks_vector": "building",
        "law_chunks_text": "missing",
    }


async def test_health_is_503_when_mongodb_is_down(client, db):
    async def command(_):
        raise ServerSelectionTimeoutError("mongodb://secret-host")

    db.command = command
    response = await client.get("/health")
    assert response.status_code == 503
    assert response.json()["mongodb"] == "down"
    assert "secret-host" not in response.text


async def test_health_does_not_wait_for_a_slow_database(client, db, monkeypatch):
    async def command(_):
        await asyncio.sleep(30)

    db.command = command
    slow = main.get_settings().model_copy(update={"health_timeout_seconds": 0.05})
    monkeypatch.setattr(main, "get_settings", lambda: slow)
    assert (await client.get("/health")).status_code == 503


async def test_lifespan_opens_and_closes_clients_once(monkeypatch, db):
    closed = []

    def fake_client(name, value):
        async def close():
            closed.append(name)

        return type(name, (), {"__getitem__": lambda self, _: value, "close": None})(), close

    mongo, close_mongo = fake_client("mongo", db)
    http, close_http = fake_client("http", None)
    mongo.close, http.aclose = close_mongo, close_http
    monkeypatch.setattr(main, "open_mongo", lambda _: mongo)
    monkeypatch.setattr(main, "open_http", lambda _: http)
    async with main.lifespan(main.app):
        assert main.app.state.db is db
        assert closed == []
    assert sorted(closed) == ["http", "mongo"]


async def test_app_starts_when_mongodb_is_down(monkeypatch):
    async def fail(_):
        raise ServerSelectionTimeoutError("down")

    monkeypatch.setattr(main, "ensure_indexes", fail)
    async with main.lifespan(main.app):
        assert main.app.state.http is not None
