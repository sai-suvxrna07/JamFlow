import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from musico_api import __version__
from musico_api.bootstrap import ensure_schema
from musico_api.config import Settings, get_settings
from musico_api.db import check_database
from musico_api.observability import configure_logging, init_sentry
from musico_api.routers import admin, ai, assets, daw, jobs, me, projects, session, studio, timeline
from musico_api.security import SecurityMiddleware, SecurityState

logger = logging.getLogger(__name__)

_DB_CHECK_TTL_S = 10.0
_SPA_SKIP_PREFIXES = ("/api/", "/healthz", "/readyz", "/docs", "/redoc", "/openapi.json")


class _DbHealth:
    """Caches the DB probe so /healthz floods cannot hammer Postgres."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._checked_at = 0.0
        self._status = "unknown"

    def status(self) -> str:
        if not self.settings.database_url:
            return "not_configured"
        with self._lock:
            now = time.monotonic()
            if now - self._checked_at < _DB_CHECK_TTL_S:
                return self._status
            try:
                self._status = "ok" if check_database(self.settings) else "error"
            except Exception as exc:
                logger.warning("Database health check failed: %s", type(exc).__name__)
                self._status = "error"
            self._checked_at = now
            return self._status


def _frontend_dist(settings: Settings) -> Path | None:
    raw = (settings.frontend_dist_dir or "").strip()
    if raw:
        path = Path(raw)
        return path if path.is_dir() else None
    fallback = Path(__file__).resolve().parents[2] / "web" / "dist"
    return fallback if fallback.is_dir() else None


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(cfg.log_level, cfg.log_format)
    init_sentry(
        cfg.sentry_dsn,
        environment=cfg.app_env,
        release=f"musicly-api@{__version__}",
        traces_sample_rate=cfg.sentry_traces_sample_rate,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if cfg.database_url:
            try:
                ensure_schema(cfg)
            except Exception:
                logger.exception("Failed to ensure database schema")
        yield

    docs_enabled = cfg.api_docs_enabled
    application = FastAPI(
        title="Musicly API",
        version=__version__,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )
    application.state.settings = cfg
    application.state.security = SecurityState(cfg)
    application.state.db_health = _DbHealth(cfg)

    origins = cfg.cors_origin_list
    if cfg.is_production and "*" in origins:
        logger.warning("CORS_ORIGINS contains '*' in production; restrict it to the web origin.")

    # Starlette runs the last-added middleware first: CORS wraps the security layer so even
    # 413/429 responses carry CORS headers and the browser can surface them.
    application.add_middleware(SecurityMiddleware, state=application.state.security)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
        max_age=600,
    )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled exception on %s %s: %s", request.method, request.url.path, type(exc).__name__
        )
        headers: dict[str, str] = {}
        origin = request.headers.get("origin")
        allowed_origins = application.state.settings.cors_origin_list
        if origin and ("*" in allowed_origins or origin in allowed_origins):
            headers["Access-Control-Allow-Origin"] = origin
            headers["Vary"] = "Origin"
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error."},
            headers=headers,
        )

    @application.get("/healthz", tags=["health"])
    def healthz() -> dict[str, str]:
        """Liveness for Render (always 200) plus DB connectivity for uptime monitors."""
        db_status = application.state.db_health.status()
        return {
            "status": "ok" if db_status in {"ok", "not_configured"} else "degraded",
            "service": "musico-api",
            "db": db_status,
        }

    @application.get("/readyz", tags=["health"])
    def readyz() -> JSONResponse:
        """503 when the database is unreachable, for keyword-free uptime alerts."""
        db_status = application.state.db_health.status()
        ready = db_status == "ok"
        return JSONResponse(
            status_code=200 if ready else 503,
            content={"status": "ready" if ready else "not_ready", "db": db_status},
        )

    application.include_router(session.router, prefix="/api")
    application.include_router(studio.router, prefix="/api")
    application.include_router(me.router, prefix="/api")
    application.include_router(projects.router, prefix="/api")
    application.include_router(timeline.router, prefix="/api")
    application.include_router(daw.router, prefix="/api")
    application.include_router(ai.router, prefix="/api")
    application.include_router(assets.router, prefix="/api")
    application.include_router(jobs.router, prefix="/api")
    application.include_router(admin.router, prefix="/api")

    dist = _frontend_dist(cfg)
    if dist is not None:
        assets_dir = dist / "assets"
        if assets_dir.is_dir():
            application.mount("/assets", StaticFiles(directory=assets_dir), name="frontend-assets")

        @application.exception_handler(404)
        async def spa_fallback(request: Request, exc: HTTPException):
            path = request.url.path
            if path.startswith(_SPA_SKIP_PREFIXES) or path in {"/healthz", "/readyz"}:
                return JSONResponse(status_code=404, content={"detail": exc.detail})
            relative = path.lstrip("/")
            candidate = (dist / relative).resolve() if relative else dist / "index.html"
            try:
                candidate.relative_to(dist.resolve())
            except ValueError:
                return JSONResponse(status_code=404, content={"detail": "Not found."})
            if relative and candidate.is_file():
                return FileResponse(candidate)
            index = dist / "index.html"
            if index.is_file():
                return FileResponse(index)
            return JSONResponse(status_code=404, content={"detail": "Frontend build is missing."})

    return application


app = create_app()
