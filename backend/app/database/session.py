"""Engine/session management. PostgreSQL only (no fallback database)."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import settings
from backend.app.core.logging import get_logger

log = get_logger(__name__)

_engine: Engine | None = None
_SessionLocal: sessionmaker | None = None
_backend_name = "unconfigured"


def _make_engine(url: str) -> Engine:
    if not url.startswith("postgresql"):
        raise RuntimeError("Only PostgreSQL is supported. Set DATABASE_URL=postgresql+psycopg2://user:pass@host:5432/db")
    return create_engine(url, pool_pre_ping=True, future=True, connect_args={"connect_timeout": 3})


def init_engine(url: str | None = None, force: bool = False) -> Engine:
    """Create (once) the global engine. PostgreSQL is required; there is no fallback database."""
    global _engine, _SessionLocal, _backend_name
    if _engine is not None and not force:
        return _engine
    url = url or settings.database_url
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and start PostgreSQL (docker compose up -d).")
    engine = _make_engine(url)
    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Cannot connect to PostgreSQL ({exc.__class__.__name__}). Start Docker Desktop, then run "
                           "'docker compose up -d' and retry.") from exc
    _backend_name = engine.dialect.name
    _engine = engine
    _SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    log.info("Database backend: %s", _backend_name)
    return engine


def backend_name() -> str:
    init_engine()
    return _backend_name


def get_engine() -> Engine:
    return init_engine()


@contextmanager
def session_scope() -> Iterator[Session]:
    init_engine()
    assert _SessionLocal is not None
    s = _SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    init_engine()
    assert _SessionLocal is not None
    s = _SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def health() -> dict:
    try:
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
        return {"ok": True, "backend": backend_name()}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "backend": backend_name(), "error": str(exc)}
