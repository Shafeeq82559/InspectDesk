"""Audit trail.

Records who changed what and when. Entries are append-only.
"""

from __future__ import annotations

from datetime import datetime

from .database import Database
from .models import AuditEntry


class AuditLog:
    def __init__(self, db: Database):
        self.db = db

    def record(self, entity: str, entity_id: int, action: str, user_id: int | None, at: datetime, detail: str = "") -> AuditEntry:
        if not entity or not action:
            raise ValueError("entity and action are required")
        return self.db.audit.add(AuditEntry(None, entity, entity_id, action, user_id, at, detail))

    def history(self, entity: str, entity_id: int) -> list[AuditEntry]:
        return self.db.audit.for_entity(entity, entity_id)

    def last_action(self, entity: str, entity_id: int) -> AuditEntry | None:
        entries = self.history(entity, entity_id)
        return entries[-1] if entries else None

    def actions(self, entity: str, entity_id: int) -> list[str]:
        return [e.action for e in self.history(entity, entity_id)]
