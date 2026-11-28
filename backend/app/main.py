"""FastAPI app: the API under /api and, in the container image, the built frontend."""

from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.staticfiles import StaticFiles

from app import db, settings
from app.observability import RequestLogMiddleware, configure_logging


def build_info() -> dict[str, str]:
    """What is running: set when the image is built (Dockerfile), "dev" outside an image."""
    return {
        "version": settings.get("APP_VERSION"),
        "commit": settings.get("APP_COMMIT"),
        "environment": settings.environment(),
    }


def create_app(static_dir: str | None = None) -> FastAPI:
    """Build the app; `static_dir` is the built frontend, served at / when the folder exists."""
    configure_logging()
    # An environment that lacks a required setting stops here, before serving anything.
    settings.check()
    # The schema is brought up to date before the first request (no database: nothing to do).
    if path := db.database_path():
        db.migrate(path)
    api = FastAPI(title="app")
    api.add_middleware(RequestLogMiddleware)

    @api.get("/api/health")
    def health() -> dict[str, str]:
        """Liveness: the process answers. Must not depend on anything else."""
        return {"status": "ok"}

    @api.get("/api/ready")
    def ready(response: Response) -> dict[str, str]:
        """Readiness: the app can serve requests. Check here what it depends on."""
        if reason := db.problem(db.database_path()):
            response.status_code = 503
            return {"status": "not ready", "reason": reason}
        return {"status": "ready"}

    @api.get("/api/version")
    def version() -> dict[str, str]:
        return build_info()

    if static_dir and Path(static_dir).is_dir():
        api.mount("/", StaticFiles(directory=static_dir, html=True), name="frontend")
    return api


app = create_app(settings.get("STATIC_DIR"))
