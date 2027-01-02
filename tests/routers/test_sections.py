from datetime import date

import httpx
import pytest
from pymongo.errors import ServerSelectionTimeoutError

import main
from controllers import retrieval, store
from core.clients import get_db
from models.section import SectionStatus
from samples import make_act, parse_sample

URL = "/api/v1/sections"
OVERRIDES = {
    "status_overrides": [{"provision_id": "kite-3-2", "status": "not_in_force"}],
    "schedule_overrides": [],
}


async def load(db, **changes):
    act = make_act(**changes)
    sections, _, _ = parse_sample(act=act, overrides=OVERRIDES)
    await store.upsert_act(db, act)
    await store.upsert_sections(db, "kite", sections)
    return sections


@pytest.fixture
async def client(db):
    main.app.dependency_overrides[get_db] = lambda: db
    transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as opened:
        yield opened
    main.app.dependency_overrides.clear()


async def test_section_in_force(client, db):
    await load(db, text_as_of="2010-01-01")
    response = await client.get(f"{URL}/kite/4a", params={"on": "2020-01-01"})
    body = response.json()
    assert response.status_code == 200
    assert body["text"] == "No person shall fly a kite at night."
    assert (body["section_id"], body["number"], body["version"]) == ("kite-4a", "4A", 1)
    assert body["source_url"] == "https://example.test/kite.pdf"
    assert body["text_as_of"] == "2010-01-01"
    assert body["provisions"][0]["provision_id"] == "kite-4a"
    assert body["warnings"] == []


@pytest.mark.parametrize(
    ("path", "on", "status", "code"),
    [
        ("kite/1", "2000-01-01", 200, None),
        ("kite/1", "2005-12-31", 200, None),
        ("KITE/1", "2005-12-31", 200, None),
        ("kite/1", "1999-12-31", 404, "section_not_in_force"),
        ("kite/1", "2006-01-01", 404, "section_not_in_force"),
        ("kite/4", "2005-01-01", 404, "section_not_in_force"),
        ("kite/77", "2005-01-01", 404, "section_not_found"),
        ("other/1", "2005-01-01", 404, "act_not_found"),
        ("kite/1", "yesterday", 422, "invalid_request"),
        ("kite/1;drop", "2005-01-01", 422, "invalid_request"),
    ],
)
async def test_dates_and_errors(client, db, path, on, status, code):
    await load(db, effective_to=date(2005, 12, 31))
    response = await client.get(f"{URL}/{path}", params={"on": on})
    assert response.status_code == status
    assert response.json().get("code") == code


async def test_today_in_india_is_the_default(client, db, monkeypatch):
    await load(db, effective_from=date(2026, 5, 2))
    monkeypatch.setattr(retrieval, "today_in_india", lambda: date(2026, 5, 2))
    assert (await client.get(f"{URL}/kite/1")).json()["on"] == "2026-05-02"
    monkeypatch.setattr(retrieval, "today_in_india", lambda: date(2026, 5, 1))
    assert (await client.get(f"{URL}/kite/1")).status_code == 404


async def test_part_that_is_not_in_force_is_marked(client, db):
    await load(db)
    body = (await client.get(f"{URL}/kite/3")).json()
    status = {p["provision_id"]: p["status"] for p in body["provisions"]}
    assert status["kite-3-1"] == "in_force"
    assert status["kite-3-2"] == "not_in_force"
    assert "Not in force: (2). Do not rely on this part." in body["warnings"]


async def test_unconfirmed_and_later_text_dates_give_a_warning(client, db):
    await load(db)
    body = (await client.get(f"{URL}/kite/1")).json()
    assert body["text_as_of"] is None
    assert any("not confirmed" in warning for warning in body["warnings"])
    await load(db, text_as_of="2015-01-01")
    body = (await client.get(f"{URL}/kite/1", params={"on": "2014-01-01"})).json()
    assert any("changes up to 2015-01-01" in warning for warning in body["warnings"])


async def test_unconfirmed_gujarat_text_is_not_shown(client, db):
    sections = await load(db)
    extra = sections[0].provisions[0].model_copy(
        update={
            "provision_id": "kite-1-gj-1",
            "text": "Secret dusk rule.",
            "status": SectionStatus.PENDING_CHECK,
            "state": "GJ",
        }
    )
    sections[0].provisions.append(extra)
    await store.upsert_sections(db, "kite", sections)
    response = await client.get(f"{URL}/kite/1")
    assert "Secret dusk rule." not in response.text
    assert any("Gujarat amendment" in warning for warning in response.json()["warnings"])


async def test_database_failure_is_a_clean_503(client, db):
    async def find_one(*_):
        raise ServerSelectionTimeoutError("mongodb://secret-host")

    db.acts.find_one = find_one
    response = await client.get(f"{URL}/kite/1")
    assert response.status_code == 503
    assert response.json()["code"] == "database_unavailable"
    assert "secret-host" not in response.text
