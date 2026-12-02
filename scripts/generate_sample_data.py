"""Regenerate the synthetic dataset under data/.  Usage: python scripts/generate_sample_data.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.services.sample_data.generator import generate_all  # noqa: E402

if __name__ == "__main__":
    print(json.dumps(generate_all(), indent=2))
