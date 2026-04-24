from fastapi import FastAPI

from config import settings
from routers.calls import router as calls_router
from routers.dashboard import router as dashboard_router
from routers.stream import router as stream_router
from routers.webhooks import router as webhooks_router


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        debug=settings.debug,
    )

    app.include_router(calls_router)
    app.include_router(dashboard_router)
    app.include_router(stream_router)
    app.include_router(webhooks_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
