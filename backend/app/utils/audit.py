from sqlalchemy.orm import Session

from backend.app.models.entities import AuditLog


def audit(db: Session, action: str, entity_type: str, entity_id: str, details: dict | None = None,
          actor: str = "system") -> None:
    db.add(AuditLog(actor=actor, action=action, entity_type=entity_type, entity_id=str(entity_id), details=details))
