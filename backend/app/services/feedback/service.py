"""Reviewer feedback capture (Phase 3 will consume this for prompts/thresholds and evaluation)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from backend.app.models import ReviewerFeedback
from backend.app.utils.audit import audit

CATEGORIES = {"INCORRECT_TARIFF_DETECTION", "INCORRECT_CLAUSE_INTERPRETATION", "WRONG_MATCH", "INCORRECT_EXTRACTED_AMOUNT",
              "INCORRECT_CALCULATION_INPUT", "REJECTED_CLAIM", "INCORRECT_SUPPLIER_EXTRACTION"}


def add_feedback(db: Session, category: str, original: dict | None, corrected: dict | None, decision: str | None,
                 reason: str | None, document: str | None, reviewer: str, claim_id: str | None) -> ReviewerFeedback:
    if category not in CATEGORIES:
        raise ValueError(f"Unknown feedback category {category}")
    fb = ReviewerFeedback(claim_id=claim_id, category=category, original_value=original, corrected_value=corrected,
                          decision=decision, reason=reason, related_document=document, reviewer=reviewer)
    db.add(fb)
    audit(db, "FEEDBACK_RECORDED", "ReviewerFeedback", claim_id or "-", dict(category=category), reviewer)
    db.flush()
    return fb
