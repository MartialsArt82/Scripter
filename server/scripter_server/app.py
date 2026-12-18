from contextlib import asynccontextmanager
import asyncio
import logging
from pathlib import Path
import sqlite3

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

from . import accounts, archive, collaboration, management, projects
from .db import migrate, transaction
from .maintenance import data_lock
from .security import identity, send_mail
from .settings import Settings

STATIC = Path(__file__).with_name("static")


class RequestLimits:
    def __init__(self, app, limit):
        self.app, self.limit = app, limit
        self.slots = asyncio.Semaphore(2)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def secured(message):
            if message["type"] == "http.response.start":
                message["headers"].extend([
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"content-security-policy", b"default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'"),
                    (b"strict-transport-security", b"max-age=31536000"),
                ])
            await send(message)

        if scope["path"] == "/healthz":
            return await self.app(scope, receive, secured)
        if self.slots.locked():
            return await JSONResponse({"detail": "busy"}, status_code=503, headers={"Retry-After": "2"})(scope, receive, secured)

        async with self.slots:
            path = scope["path"]
            if (path == "/v1/projects/import" and scope["method"] == "POST"
                    or scope["method"] == "PUT" and path.count("/") == 5 and "/materials/" in path):
                return await self.app(scope, receive, secured)
            chunks, length = [], 0
            limit = min(self.limit, 6 * 1024**2)
            try:
                async with asyncio.timeout(30):
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        chunk = message.get("body", b"")
                        length += len(chunk)
                        if length > limit:
                            return await JSONResponse({"detail": "request_limit"}, status_code=413)(scope, receive, secured)
                        if chunk:
                            chunks.append(chunk)
                        if not message.get("more_body"):
                            break
            except TimeoutError:
                return await JSONResponse({"detail": "request_timeout"}, status_code=408)(scope, receive, secured)

            body = b"".join(chunks)
            chunks.clear()

            async def replay():
                nonlocal body
                if body is None:
                    return await receive()
                message = {"type": "http.request", "body": body}
                body = None
                return message

            await self.app(scope, replay, secured)


def create_app(settings=None, mailer=send_mail):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        with data_lock(settings):
            migrate(settings)
            settings.spool.mkdir(mode=0o700, exist_ok=True)
            yield

    app = FastAPI(title="Scripter Sync", version="1", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings, app.state.mailer = settings, mailer
    app.add_middleware(RequestLimits, limit=settings.body_limit)

    @app.exception_handler(RequestValidationError)
    def invalid(_request, _error):
        return JSONResponse({"detail": "invalid_input"}, status_code=422)

    @app.exception_handler(sqlite3.OperationalError)
    def database_error(_request, failure):
        if failure.sqlite_errorcode in (sqlite3.SQLITE_FULL, sqlite3.SQLITE_TOOBIG):
            return JSONResponse({"detail": "storage_limit"}, status_code=507)
        logging.getLogger("scripter").error("Database operation failed")
        return JSONResponse({"detail": "storage_unavailable"}, status_code=503, headers={"Retry-After": "2"})

    @app.get("/healthz", include_in_schema=False)
    def health():
        with transaction(settings) as db:
            db.execute("SELECT id FROM accounts LIMIT 1").fetchone()
        return {"status": "ok"}

    @app.get("/v1/server")
    def server():
        with transaction(settings) as db:
            return identity(db)

    @app.get("/account", include_in_schema=False)
    def account():
        return FileResponse(STATIC / "account.html")

    @app.get("/account.js", include_in_schema=False)
    def account_script():
        return FileResponse(STATIC / "account.js", media_type="text/javascript")

    @app.get("/account.css", include_in_schema=False)
    def account_style():
        return FileResponse(STATIC / "account.css", media_type="text/css")

    for router in (accounts.router, projects.router, management.router, collaboration.router, archive.router):
        app.include_router(router)
    return app
