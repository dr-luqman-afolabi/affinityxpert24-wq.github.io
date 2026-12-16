"""FastAPI application factory (B0: health, readiness, public metadata, security baseline)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import get_args

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app import errors
from app.ai import CrossrefLookup
from app.config import Settings, get_settings
from app.db import make_engine
from app.policy import Policy, get_policy
from app.routers import admin as admin_router
from app.routers import ai as ai_router
from app.routers import auth as auth_router
from app.routers import editorial as editorial_router
from app.routers import indexing as indexing_router
from app.routers import insight as insight_router
from app.routers import manuscripts as manuscripts_router
from app.routers import production as production_router
from app.routers import public as public_router
from app.routers import reports as reports_router
from app.routers import reviews as reviews_router
from app.routers import tasks as tasks_router
from app.routers.manuscripts import CREDIT_ROLES, SUBJECTS, UploadKind
from app.scan import Scanner, make_scanner
from app.storage import Storage, make_storage

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}


def create_app(
    settings: Settings | None = None,
    policy: Policy | None = None,
    storage: Storage | None = None,
    scanner: Scanner | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    policy = policy or get_policy()
    app = FastAPI(
        title="JETED IJMPS API",
        version="0.1.0",
        docs_url="/api/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.docs_enabled else None,
    )
    engine = make_engine(settings)
    app.state.engine, app.state.settings, app.state.policy = engine, settings, policy
    app.state.storage = storage or make_storage(settings)
    app.state.scanner = scanner or make_scanner(settings)
    app.state.crossref = CrossrefLookup(
        settings.mail_from
    )  # used only when both the deployment and the journal allow lookups
    errors.install(app)
    app.include_router(auth_router.router, prefix="/api/v1")
    app.include_router(admin_router.router, prefix="/api/v1")
    app.include_router(manuscripts_router.router, prefix="/api/v1")
    app.include_router(editorial_router.router, prefix="/api/v1")
    app.include_router(reviews_router.router, prefix="/api/v1")
    app.include_router(insight_router.router, prefix="/api/v1")
    app.include_router(production_router.router, prefix="/api/v1")
    app.include_router(indexing_router.router, prefix="/api/v1")
    app.include_router(reports_router.router, prefix="/api/v1")
    app.include_router(tasks_router.router, prefix="/api/v1")
    app.include_router(ai_router.router, prefix="/api/v1")
    app.include_router(public_router.router, prefix="/api/v1")

    @app.middleware("http")
    async def baseline(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            if k == "Content-Security-Policy" and request.url.path.startswith("/api/docs"):
                continue  # Swagger UI needs its own assets; disabled entirely in production
            response.headers.setdefault(k, v)
        response.headers["X-Request-ID"] = rid
        return response

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", include_in_schema=False)
    def ready() -> Response:
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    @app.get("/api/v1/meta")
    def meta() -> dict[str, object]:
        """Public, non-sensitive metadata (no permissions are exposed)."""
        return {
            "name": "JETED IJMPS API",
            "version": app.version,
            "states": sorted(policy.states),
            "reminder_ladder": [{"step": s, "offset_days": o} for s, o in policy.reminder_ladder],
            "default_deadlines_days": policy.default_deadlines_days,
            "submission": {  # what the submission form needs to show and check before it asks the server
                "declarations": policy.raw["declarations"],
                "abstract_min_chars": policy.abstract_min_chars,
                "keywords_min": policy.keywords_min,
                "max_file_mb": policy.max_file_mb,
                "allowed_ext": sorted(policy.allowed_ext),
                "credit_roles": sorted(CREDIT_ROLES),
                "countries": [{"code": c, "name": n} for c, n in policy.countries.items()],
                "subjects": list(SUBJECTS),
                "article_types": [
                    {"key": t["key"], "name": t["name"], "research": t["research"]}
                    for t in policy.raw["article_types"]  # type: ignore[attr-defined]
                ],
                "file_kinds": list(get_args(UploadKind)),
            },
        }

    return app


app = create_app() if get_settings().env != "test" else None
