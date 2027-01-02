import httpx
import pytest
from laws import law_section, load_law

import main
from core.clients import get_db, get_embed

URL = "/api/v1/admin/search-preview"
KEY = {"X-Admin-Key": "test-admin-value"}


@pytest.fixture
async def client(db, settings):
    async def embed(texts, input_type):
        return [[1.0, 0.0] for _ in texts]

    sections = [
        law_section("ipc", "482", "stolen kite"),
        law_section("crpc", "482", "kite court"),
        law_section("bnss", "482", "kite bail"),
        law_section("bns", "3", "stolen kite"),
        law_section("tpa", "5", "sold kite"),
    ]
    await load_law(db, sections, settings)
    main.app.dependency_overrides[get_db] = lambda: db
    main.app.dependency_overrides[get_embed] = lambda: embed
    transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as opened:
        yield opened
    main.app.dependency_overrides.clear()


def body(query="stolen kite", mode="crime_info", **more):
    return {"query": query, "mode": mode} | more


@pytest.mark.parametrize("headers", [{}, {"X-Admin-Key": "wrong"}, {"X-Admin-Key": ""}])
async def test_the_admin_key_is_needed(client, headers):
    for content in (body(), {}):
        response = await client.post(URL, json=content, headers=headers)
        assert response.status_code == 401
        assert response.json()["code"] == "admin_key_wrong"


@pytest.mark.parametrize(
    ("offence", "law", "section"),
    [("2024-08-10", "bns", "bns-3"), ("2024-06-10", "ipc", "ipc-482")],
)
async def test_preview_shows_the_rule_and_the_results(client, offence, law, section):
    response = await client.post(URL, json=body(offence_date=offence), headers=KEY)
    shown = response.json()
    assert response.status_code == 200
    assert shown["decision"]["penal"] == law
    top = shown["results"][0]
    assert (top["section_id"], top["rank"]) == (section, 1)
    assert top["vector_score"] and top["text_score"] and top["score"]
    assert top["in_force_from"]
    assert shown["filter"]["states"] == ["IN", "GJ"]
    assert {"exact", "embed", "search", "linked", "budget", "total"} <= set(shown["timings_ms"])
    assert shown["context"][0]["tokens"] and "provisions" not in shown["context"][0]


async def test_a_number_without_an_act_asks_which_act(client):
    shown = (await client.post(URL, json=body("section 482"), headers=KEY)).json()
    assert shown["ask_which_act"]
    assert [match["act_id"] for match in shown["exact"][0]["matches"]] == ["bnss", "crpc", "ipc"]


async def test_a_missing_number_is_not_found(client):
    shown = (await client.post(URL, json=body("BNS 999"), headers=KEY)).json()
    assert shown["exact"][0]["outcome"] == "not_found"
    assert shown["results"] == []


async def test_buying_property_gives_no_criminal_law(client):
    shown = (await client.post(URL, json=body("sold kite", "property_buy"), headers=KEY)).json()
    assert [hit["section_id"] for hit in shown["results"]] == ["tpa-5"]


@pytest.mark.parametrize(
    "content",
    [
        body("kite of Ramesh"),
        body("kite for 500 rupees"),
        body("kite " * 500),
        body(""),
        body(mode="other"),
        body(offence_date="2999-01-01"),
        body(offence_date="June 2024"),
        body(state="MH"),
    ],
)
async def test_a_wrong_request_never_repeats_what_was_sent(client, content):
    response = await client.post(URL, json=content, headers=KEY)
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_request"
    assert "Ramesh" not in response.text and "2999" not in response.text


def test_swagger_shows_the_authorize_button():
    schema = main.app.openapi()
    scheme = schema["components"]["securitySchemes"]["APIKeyHeader"]
    assert (scheme["in"], scheme["name"]) == ("header", "X-Admin-Key")
    assert schema["paths"][URL]["post"]["security"] == [{"APIKeyHeader": []}]
