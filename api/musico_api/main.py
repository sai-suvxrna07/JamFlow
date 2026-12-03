import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from musico_api.config import Settings, get_settings
from musico_api.routers import ai, assets, daw, jobs, me, projects, timeline

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()

    application = FastAPI(
        title="Musico API",
        version="0.1.0",
    )
    application.state.settings = cfg

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception on %s %s: %s", request.method, request.url.path, exc)
        headers: dict[str, str] = {}
        origin = request.headers.get("origin")
        allowed_origins = application.state.settings.cors_origin_list
        if origin and ("*" in allowed_origins or origin in allowed_origins):
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
            headers["Vary"] = "Origin"
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error."},
            headers=headers,
        )

    @application.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "musico-api"}

    application.include_router(me.router, prefix="/api")
    application.include_router(projects.router, prefix="/api")
    application.include_router(timeline.router, prefix="/api")
    application.include_router(daw.router, prefix="/api")
    application.include_router(ai.router, prefix="/api")
    application.include_router(assets.router, prefix="/api")
    application.include_router(jobs.router, prefix="/api")

    return application


app = create_app()
