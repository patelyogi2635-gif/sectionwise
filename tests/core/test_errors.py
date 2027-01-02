import httpx
import pytest
from fastapi import FastAPI

from core.errors import ErrorCode, add_error_handlers, app_error
from main import request_id_middleware


def _app():
    app = FastAPI()
    app.add_middleware(request_id_middleware)
    add_error_handlers(app)

    @app.get("/known")
    async def known():
        raise app_error(ErrorCode.DATABASE_UNAVAILABLE, headers={"Retry-After": "5"})

    @app.get("/broken")
    async def broken():
        raise ValueError("private detail")

    @app.get("/typed/{number}")
    async def typed(number: int):
        return number

    return app


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as opened:
        yield opened


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [
        ("/known", 503, "database_unavailable"),
        ("/broken", 500, "internal_error"),
        ("/typed/private-input", 422, "invalid_request"),
        ("/nothing", 404, "not_found"),
    ],
)
async def test_every_error_has_one_shape(client, path, status, code):
    response = await client.get(path, headers={"X-Request-ID": "request-1234"})
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"code", "message", "request_id"}
    assert body["code"] == code
    assert body["request_id"] == "request-1234"
    assert response.headers["X-Request-ID"] == "request-1234"
    assert "private" not in response.text


async def test_headers_of_an_app_error_are_kept(client):
    assert (await client.get("/known")).headers["Retry-After"] == "5"


async def test_unsafe_request_id_is_replaced(client):
    response = await client.get("/known", headers={"X-Request-ID": "bad id\\n"})
    assert response.json()["request_id"] != "bad id\\n"
    assert len(response.json()["request_id"]) == 32
