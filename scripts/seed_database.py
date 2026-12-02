"""Reset the database and load the sample data through the full pipeline.  python scripts/seed_database.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.database.session import backend_name, session_scope  # noqa: E402
from backend.app.services.pipeline import run_full_pipeline  # noqa: E402

if __name__ == "__main__":
    with session_scope() as db:
        result = run_full_pipeline(db, regenerate_data="--regen" in sys.argv)
    print(f"Database backend: {backend_name()}")
    print(json.dumps(result, indent=2, default=str))
