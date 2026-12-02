from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from musico_api.config import Settings, get_settings
from musico_api.routers import ai, assets, daw, jobs, me, projects, timeline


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
