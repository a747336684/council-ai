"""FastAPI entrypoint for Council AI (Local Edition).

Single process: serves API + SSE and, when built, hosts the frontend bundle.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.chat import router as chat_router
from app.api.health import router as health_router
from app.api.models import router as models_router
from app.core.config import APP_VERSION, settings
from app.core.logging import configure_logging, get_logger
from app.db import chat_store as store
from app.db.database import get_connection, init_db

configure_logging()
logger = get_logger(__name__)


def _resolve_dist_dir() -> Path:
    """Locate web/dist (built UI or the synced index.html fallback)."""
    here = Path(__file__).resolve().parent
    candidates = [
        here.parent / "web" / "dist",
        Path.cwd() / "web" / "dist",
    ]
    for c in candidates:
        if (c / "index.html").is_file():
            return c
    return candidates[0]


_DIST_DIR = _resolve_dist_dir()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    # In-memory run tasks do not survive a restart; mark orphaned runs failed
    # so a browser refresh does not reattach to a run that can never finish.
    conn = get_connection()
    try:
        abandoned = store.abandon_stale_runs(conn)
    finally:
        conn.close()
    logger.info(
        "startup_complete",
        default_mode=settings.default_mode,
        abandoned_runs=abandoned,
        dist_dir=str(_DIST_DIR),
    )
    yield


app = FastAPI(title="Council AI (Local)", version=APP_VERSION, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        f"http://{settings.host}:{settings.port}",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# /healthz at root (matches spec); feature APIs live under /api.
app.include_router(health_router)
app.include_router(models_router)
app.include_router(chat_router)


if (_DIST_DIR / "index.html").is_file():
    _assets = _DIST_DIR / "assets"
    if _assets.is_dir():
        app.mount("/assets", StaticFiles(directory=_assets), name="assets")

    @app.get("/")
    def _serve_index() -> FileResponse:
        return FileResponse(_DIST_DIR / "index.html")

else:

    @app.get("/")
    def _dev_placeholder() -> JSONResponse:
        return JSONResponse(
            {
                "message": "Council AI backend is running.",
                "frontend_dev": "http://localhost:5173",
                "health": "/healthz",
            }
        )
