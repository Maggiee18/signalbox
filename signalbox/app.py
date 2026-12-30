"""Builds the web app: connections, health checks and the safety net around every request."""

import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import redis.asyncio as redis
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from signalbox import dashboard, gateway, logs, owner, providers
from signalbox.catalogue import catalogue
from signalbox.config import Settings
from signalbox.db import make_engine

log = logging.getLogger("signalbox.app")

PAGES = Path(__file__).parent / "dist"  # the built dashboard; missing until it is built
# The browser runs only our own script files. Text from the database can never run as code.
PAGE_RULES = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
              "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
HEADERS = [(b"x-content-type-options", b"nosniff"), (b"cache-control", b"no-store"),
           (b"content-security-policy", PAGE_RULES.encode()), (b"x-frame-options", b"DENY"),
           (b"referrer-policy", b"no-referrer")]


class SafetyNet:
    """Adds safe headers, and turns any unexpected crash into a plain 500 whose text never reaches a log."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id, started = uuid.uuid4().hex, False

        async def send_safely(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message["headers"] = [*message.get("headers", []), (b"x-request-id", request_id.encode()), *HEADERS]
            await send(message)

        try:
            await self.app(scope, receive, send_safely)
        except Exception as exc:
            log.error("request crashed", extra={"request_id": request_id, **logs.describe(exc)})
            if not started:
                body = {"error": {"message": "Signalbox had an internal error.", "type": "signalbox_error",
                                  "code": "internal_error"}}
                await JSONResponse(body, 500)(scope, receive, send_safely)


def make_redis(url):
    return redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)


def create_app(settings=None):
    settings = settings or Settings.from_env()
    settings.check()

    @asynccontextmanager
    async def lifespan(app):
        state = app.state
        state.engine, state.redis, state.http = (make_engine(settings.database_url), make_redis(settings.redis_url),
                                                 providers.make_client())
        yield
        await state.http.aclose()
        await state.redis.aclose()
        await state.engine.dispose()

    app = FastAPI(title="Signalbox", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings, app.state.catalogue = settings, catalogue(settings)
    app.state.providers = providers.providers(settings)
    for part in (gateway, owner, dashboard):
        app.include_router(part.router)

    @app.exception_handler(gateway.Refused)
    async def refused(request, exc):
        return gateway.error_reply(exc)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        """FastAPI's own reply repeats what was sent, so it is replaced."""
        return gateway.error_reply(gateway.Refused(422, "invalid_request", "Something in the address isn't valid."))

    @app.get("/healthz")
    async def healthz():
        """The process is running."""
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz():
        """Signalbox can do its job: both stores answer."""
        checks = {"postgresql": True, "redis": True}
        try:
            async with app.state.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except (SQLAlchemyError, OSError):
            checks["postgresql"] = False
        try:
            await app.state.redis.ping()
        except (RedisError, OSError):
            checks["redis"] = False
        ready = all(checks.values())
        return JSONResponse({"ready": ready, **checks}, 200 if ready else 503)

    if PAGES.is_dir():
        app.mount("/", StaticFiles(directory=PAGES, html=True))
    app.add_middleware(SafetyNet)
    return app
