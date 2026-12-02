"""Configurable LLM access. mock mode = no calls at all (callers use deterministic rules).

Guardrails live with the callers: LLM output is only ever accepted after grounding checks
(quotes must exist verbatim in the source text; percentages must appear inside the quote).
"""
from __future__ import annotations

import json
import re

import requests

from backend.app.core.config import settings
from backend.app.core.logging import get_logger

log = get_logger(__name__)


class LLMClient:
    @property
    def mode(self) -> str:
        return settings.ai_active

    @property
    def available(self) -> bool:
        return settings.ai_enabled

    def _openrouter(self, system: str, user: str, max_tokens: int) -> str:
        r = requests.post("https://openrouter.ai/api/v1/chat/completions", timeout=90,
                          headers={"Authorization": f"Bearer {settings.openrouter_api_key}",
                                   "X-Title": "Tariff Recovery Intelligence"},
                          json=dict(model=settings.openrouter_model, max_tokens=max_tokens, temperature=0,
                                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}]))
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"] or ""

    def complete_json(self, system: str, user: str, max_tokens: int = 2000) -> dict | list | None:
        """Structured JSON response, or None on any failure (caller then falls back to rules)."""
        if not self.available:
            return None
        try:
            sys_json = system + "\nRespond with a single valid JSON value only. No prose."
            if self.mode == "openrouter":
                text = self._openrouter(sys_json, user, max_tokens)
            else:
                import anthropic

                client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
                resp = client.messages.create(model=settings.claude_model, max_tokens=max_tokens, system=sys_json,
                                              messages=[{"role": "user", "content": user}])
                text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
            m = re.search(r"[\[{].*[\]}]", text, re.S)
            return json.loads(m.group(0)) if m else None
        except Exception as exc:  # noqa: BLE001
            log.warning("LLM call failed (%s); falling back to deterministic rules", exc.__class__.__name__)
            return None

    def complete_text(self, system: str, user: str, max_tokens: int = 700) -> str | None:
        if not self.available:
            return None
        try:
            if self.mode == "openrouter":
                return self._openrouter(system, user, max_tokens)
            import anthropic

            client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
            resp = client.messages.create(model=settings.claude_model, max_tokens=max_tokens, system=system,
                                          messages=[{"role": "user", "content": user}])
            return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        except Exception as exc:  # noqa: BLE001
            log.warning("LLM call failed (%s)", exc.__class__.__name__)
            return None


llm = LLMClient()
