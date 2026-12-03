"""FastAPI application (Phase 1 endpoints: pipeline control and read access to every stage's output)."""
from __future__ import annotations

from fastapi import FastAPI

from backend.app.api.alerts import router as alerts_router
from backend.app.api.announcements import router as announcements_router
from backend.app.api.routes import router
from backend.app.api.workflow import router as workflow_router
from backend.app.api.learning import router as learning_router
from backend.app.core.config import settings
from backend.app.database.session import init_engine
from backend.app.models import Base

app = FastAPI(title="Tariff Recovery Intelligence API", version="0.1.0")


@app.on_event("startup")
def _startup() -> None:
    Base.metadata.create_all(init_engine())


app.include_router(router, prefix="/api")
app.include_router(workflow_router, prefix="/api")
app.include_router(learning_router, prefix="/api")
app.include_router(alerts_router, prefix="/api")
app.include_router(announcements_router, prefix="/api")


@app.get("/")
def root() -> dict:
    return {"app": "Tariff Recovery Intelligence", "ai_mode": settings.ai_active,
            "docs": "/docs"}
