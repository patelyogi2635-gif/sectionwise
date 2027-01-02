import httpx
from fastapi import Request
from google.genai import Client
from google.genai.types import HttpOptions
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from config import Settings, require_secret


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
