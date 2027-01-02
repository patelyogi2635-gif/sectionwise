import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated
from uuid import uuid4

import structlog
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from config import get_settings, origin_list
from controllers import llm
from controllers.store import check_health, ensure_indexes
from core.clients import get_db, open_http, open_mongo
from core.errors import add_error_handlers
from core.logger import bind_request_id, configure_logging
from routers import admin, sections

log = structlog.get_logger()
REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open the shared clients once and close them at shutdown."""
    settings = get_settings()
    mongo = open_mongo(settings)
    http = open_http(settings)
    app.state.mongo = mongo
    app.state.http = http
    app.state.db = mongo[settings.mongodb_db]
    limiter = llm.new_limiter(settings.voyage_rpm, settings.voyage_tpm)
    embed = partial(llm.embed_texts, settings=settings, http=http, db=app.state.db, limiter=limiter)
    app.state.embed = embed if settings.llm_mode == "live" else None
    try:
        try:
            await ensure_indexes(app.state.db)
        except PyMongoError as error:
            log.error("startup_indexes_failed", error_type=type(error).__name__)
        yield
    finally:
        await http.aclose()
        await mongo.close()


def request_id_middleware(app: ASGIApp) -> ASGIApp:
    """Give every request an ID, in the logs and in the response header.

    Args:
        app: The next ASGI application.

    Returns:
        The wrapped application.
    """

    async def run(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        given = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = given if REQUEST_ID.fullmatch(given) else uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        bind_request_id(request_id)

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        await app(scope, receive, send_with_id)

    return run


def create_app() -> FastAPI:
    """Build the application with its middleware, handlers and routes."""
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(title="SectionWise", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origin_list(settings),
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "Idempotency-Key", "X-Session-Token", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(request_id_middleware)
    add_error_handlers(app)
    app.include_router(sections.router, prefix="/api/v1/sections", tags=["sections"])
    app.include_router(admin.router, prefix="/api/v1/admin", tags=["admin"])
    return app


app = create_app()


@app.get("/health", tags=["health"])
async def health(db: Annotated[AsyncDatabase, Depends(get_db)]) -> JSONResponse:
    """Report whether MongoDB answers and the search indexes are ready."""
    report = await check_health(db, get_settings().health_timeout_seconds)
    return JSONResponse(report, status_code=503 if report["mongodb"] == "down" else 200)
