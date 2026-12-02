"""Throw-away PostgreSQL databases for tests and isolated evaluation runs (never touches the real database)."""
from __future__ import annotations

import atexit
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from backend.app.core.config import settings

_created: list[str] = []


def _admin_engine():
    url = make_url(settings.database_url).set(database="postgres")
    return create_engine(url, isolation_level="AUTOCOMMIT", future=True)


def new_database(prefix: str = "tariff_scratch") -> str:
    """Create an empty database on the configured server and return its SQLAlchemy URL."""
    name = f"{prefix}_{uuid.uuid4().hex[:10]}"
    eng = _admin_engine()
    with eng.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    eng.dispose()
    _created.append(name)
    return make_url(settings.database_url).set(database=name).render_as_string(hide_password=False)


def drop_database(url: str) -> None:
    name = make_url(url).database
    eng = _admin_engine()
    with eng.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    eng.dispose()
    if name in _created:
        _created.remove(name)


@atexit.register
def _cleanup() -> None:
    for name in list(_created):
        try:
            drop_database(make_url(settings.database_url).set(database=name).render_as_string(hide_password=False))
        except Exception:  # noqa: BLE001 - best effort
            pass
