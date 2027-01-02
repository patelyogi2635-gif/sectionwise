import secrets
from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated

import httpx
from fastapi import Depends, Request, Security
from fastapi.security import APIKeyHeader
from google.genai import Client
from google.genai.types import HttpOptions
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from config import Settings, get_settings, require_secret
from core.errors import ErrorCode, app_error

ADMIN_KEY = APIKeyHeader(
    name="X-Admin-Key", auto_error=False, description="The ADMIN_API_KEY from .env"
)
Embed = Callable[[Sequence[str], str], Awaitable[list[list[float]]]]


def open_mongo(settings: Settings) -> AsyncMongoClient:
    """Create the one MongoDB client. It connects on first use.

    Args:
        settings: The application settings.

    Returns:
        A client with a bounded pool and a timeout on every step.
    """
    return AsyncMongoClient(
        settings.mongodb_uri.get_secret_value(),
        maxPoolSize=settings.mongodb_max_pool_size,
        waitQueueTimeoutMS=settings.mongodb_timeout_ms,
        serverSelectionTimeoutMS=settings.mongodb_timeout_ms,
        connectTimeoutMS=settings.mongodb_timeout_ms,
        socketTimeoutMS=settings.mongodb_timeout_ms * 4,
        tz_aware=True,
    )


def open_http(settings: Settings) -> httpx.AsyncClient:
    """Create the one shared HTTP client."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(settings.http_timeout_seconds),
        limits=httpx.Limits(
            max_connections=settings.http_max_connections,
            max_keepalive_connections=settings.http_max_connections,
        ),
    )


def open_gemini(settings: Settings, http: httpx.AsyncClient) -> Client:
    """Create the Gemini client on top of the shared HTTP client, with its own retries off.

    Raises:
        RuntimeError: GEMINI_API_KEY is not set.
    """
    return Client(
        api_key=require_secret(settings.gemini_api_key, "GEMINI_API_KEY"),
        http_options=HttpOptions(
            timeout=round(settings.http_timeout_seconds * 1000),
            retry_options=None,
            httpx_async_client=http,
        ),
    )


def get_db(request: Request) -> AsyncDatabase:
    """Hand the database to a route."""
    return request.app.state.db


def get_embed(request: Request) -> Embed | None:
    """Hand the embedding call to a route. It is None while LLM_MODE is fake."""
    return request.app.state.embed


def require_admin(
    key: Annotated[str | None, Security(ADMIN_KEY)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """Let a request pass only with the right admin key.

    Raises:
        HTTPException: ADMIN_KEY_WRONG when the key is missing or different.
    """
    expected = settings.admin_api_key.get_secret_value().encode()
    if not expected or not secrets.compare_digest((key or "").encode(), expected):
        raise app_error(ErrorCode.ADMIN_KEY_WRONG)
