"""Personal data requests: export everything held about a client, or anonymise them.

Reports and findings are kept after anonymisation because they describe the
building, not the person, and may be needed for insurance claims.
"""

from __future__ import annotations

import json
from datetime import datetime

from .audit import AuditLog
from .database import Database
from .errors import ConflictError, PermissionDenied
from .models import InspectionStatus, Role, User


class DataRequests:
    def __init__(self, db: Database, audit: AuditLog):
        self.db = db
        self.audit = audit

    def export(self, client_id: int, actor: User, now: datetime) -> str:
        if actor.role != Role.ADMIN and actor.id != client_id:
            raise PermissionDenied("You can only export your own data")
        client = self.db.users.get(client_id)
        properties = self.db.properties.for_client(client_id)
        inspections = self.db.inspections.for_client(client_id)
        quotes = [
            self.db.quotes.get(r[0]).to_dict()
            for r in self.db.conn.execute("SELECT id FROM quotes WHERE client_id = ?", (client_id,)).fetchall()
        ]
        emails = [
            {"subject": e.subject, "sent_at": e.sent_at.isoformat() if e.sent_at else None, "status": e.status.value}
            for e in self.db.emails.to(client.email)
        ]
        payload = {
            "generated_at": now.isoformat(timespec="minutes"),
            "account": client.public(),
            "properties": [
                {"id": p.id, "address": p.address, "postcode": p.postcode, "type": p.property_type.value} for p in properties
            ],
            "inspections": [
                {"id": i.id, "starts_at": i.starts_at.isoformat(), "status": i.status.value, "notes": i.notes} for i in inspections
            ],
            "quotes": quotes,
            "emails": emails,
        }
        self.audit.record("user", client_id, "data_exported", actor.id, now)
        return json.dumps(payload, indent=2, sort_keys=True)

    def anonymise(self, client_id: int, actor: User, now: datetime) -> None:
        if actor.role != Role.ADMIN:
            raise PermissionDenied("Only admins can anonymise accounts")
        client = self.db.users.get(client_id)
        if client.role != Role.CLIENT:
            raise ConflictError("Only client accounts can be anonymised")
        active = [i for i in self.db.inspections.for_client(client_id) if i.status in (InspectionStatus.SCHEDULED, InspectionStatus.IN_PROGRESS)]
        if active:
            raise ConflictError("The client has inspections in progress or booked")
        placeholder = f"deleted-{client_id}@invalid.example"
        self.db.conn.execute(
            "UPDATE users SET email = ?, name = ?, password_hash = '', salt = '', active = 0 WHERE id = ?",
            (placeholder, "Deleted client", client_id),
        )
        self.db.conn.execute("UPDATE inspections SET notes = '' WHERE client_id = ?", (client_id,))
        self.db.conn.execute("UPDATE emails SET recipient = ?, body = '' WHERE recipient = ?", (placeholder, client.email))
        self.db.conn.commit()
        self.db.sessions.delete_for_user(client_id)
        self.audit.record("user", client_id, "anonymised", actor.id, now)
