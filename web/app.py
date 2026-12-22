from contextlib import asynccontextmanager
from zoneinfo import ZoneInfoNotFoundError

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from core.app_server import AppServerError
from core.config_manager import Config, ROOT
from core.runtime import Runtime
from web import api, ui
from web.auth import auth_middleware


def create_app(config=None, *, server=None):
    config = config or Config()
    if len(config.password) < 16 or len(config.session_secret) < 32:
        raise RuntimeError("Run scripts/setup.ps1 to generate the dashboard credentials in .env")
    rt = Runtime(config, server=server)

    @asynccontextmanager
    async def lifespan(app):
        async with rt.lifespan():
            yield

    app = FastAPI(title="Codex Workflow Manager", version=config.version, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url="/api/v1/openapi.json")
    app.state.runtime = rt
    auth_middleware(app, config)
    app.mount("/static", StaticFiles(directory=ROOT / "web/static"), name="static")
    app.include_router(api.router)
    app.include_router(ui.router)

    @app.exception_handler(AppServerError)
    @app.exception_handler(ValueError)
    @app.exception_handler(ValidationError)
    @app.exception_handler(ZoneInfoNotFoundError)
    @app.exception_handler(IntegrityError)
    @app.exception_handler(OSError)
    async def input_error(request: Request, exc):
        detail = error_text(exc, config)
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": detail}, 422)
        return ui.error_page(request, detail, 422)

    return app


def error_text(exc, config):
    if isinstance(exc, IntegrityError):
        return "A record already exists or is referenced by other records."
    if isinstance(exc, ZoneInfoNotFoundError):
        return "Select a valid IANA timezone, for example Europe/Berlin."
    if isinstance(exc, ValidationError):
        return "; ".join(".".join(map(str, issue["loc"])) + " " + issue["msg"]
                         for issue in exc.errors(include_input=False))[:1000]
    return config.redact(str(exc))[:1000] or "The operation could not be completed."
