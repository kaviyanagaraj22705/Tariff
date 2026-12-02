from __future__ import annotations

import pytest

from backend.app.database import scratch
from backend.app.database import session as dbs
from backend.app.services import pipeline
from backend.app.services.evaluation.evaluator import load_truth
from backend.app.services.sample_data.generator import generate_all


@pytest.fixture(scope="session")
def dataset(tmp_path_factory):
    d = tmp_path_factory.mktemp("data")
    generate_all(d)
    return d


@pytest.fixture(scope="session")
def truth(dataset):
    return load_truth(dataset / "evaluation" / "ground_truth.json")


@pytest.fixture(scope="session")
def db(dataset, tmp_path_factory):
    """Fully processed pipeline DB (isolated scratch PostgreSQL database) over the synthetic dataset."""
    url = scratch.new_database("tariff_test")
    dbs.init_engine(url, force=True)
    with dbs.session_scope() as s:
        pipeline.run_full_pipeline(s, data_dir=dataset)
    with dbs.session_scope() as s:
        yield s
    dbs.get_engine().dispose()
    scratch.drop_database(url)


@pytest.fixture(autouse=True)
def _tests_never_call_a_live_llm(monkeypatch):
    """.env may enable Claude/OpenRouter for the app; the test suite must stay deterministic and offline."""
    from backend.app.core.config import settings
    monkeypatch.setattr(settings, "ai_mode", "mock")
