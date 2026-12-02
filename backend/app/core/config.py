"""Application configuration. All secrets come from environment variables / .env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(PROJECT_ROOT / ".env")


def _f(name: str, default: str) -> str:
    return os.getenv(name, default)


@dataclass
class Settings:
    project_root: Path = PROJECT_ROOT
    data_dir: Path = PROJECT_ROOT / "data"
    generated_dir: Path = PROJECT_ROOT / "generated"
    database_url: str = field(default_factory=lambda: _f("DATABASE_URL", ""))
    ai_mode: str = field(default_factory=lambda: _f("AI_MODE", "mock").lower())
    anthropic_api_key: str = field(default_factory=lambda: _f("ANTHROPIC_API_KEY", ""))
    claude_model: str = field(default_factory=lambda: _f("CLAUDE_MODEL", "claude-sonnet-5-5"))
    openrouter_api_key: str = field(default_factory=lambda: _f("OPENROUTER_API_KEY", ""))
    openrouter_model: str = field(default_factory=lambda: _f("OPENROUTER_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free"))
    price_anomaly_threshold_pct: float = field(
        default_factory=lambda: float(_f("PRICE_ANOMALY_THRESHOLD_PCT", "5"))
    )
    # Clauses/extractions below this confidence are always routed to human review.
    review_confidence_threshold: float = 0.75
    api_base_url: str = field(default_factory=lambda: _f("API_BASE_URL", "http://127.0.0.1:8000"))

    @property
    def ai_enabled(self) -> bool:
        return self.ai_active != "mock"

    @property
    def ai_active(self) -> str:
        """Provider actually in use: needs both the mode and the matching key."""
        if self.ai_mode == "claude" and self.anthropic_api_key:
            return "claude"
        if self.ai_mode == "openrouter" and self.openrouter_api_key:
            return "openrouter"
        return "mock"

    @property
    def active_model(self) -> str:
        return self.openrouter_model if self.ai_active == "openrouter" else self.claude_model


settings = Settings()
