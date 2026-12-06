"""Outgoing email.

Messages are rendered from templates under templates/emails, stored in the
emails table, then handed to a transport. Tests use MemoryTransport.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Protocol

from .config import Settings
from .database import Database
from .errors import DeliveryError
from .models import Email, EmailStatus, Inspection, InspectionStatus, Report, User
from .sla import is_working_day
from .template_store import TemplateStore
from .utils.ids import report_reference


class Transport(Protocol):
    def send(self, sender: str, to: str, subject: str, body: str) -> None: ...


@dataclass
class MemoryTransport:
    """Keeps sent messages in memory. `fail_times` makes the next N sends fail."""

    sent: list[dict] = field(default_factory=list)
    fail_times: int = 0
    attempts: int = 0

    def send(self, sender: str, to: str, subject: str, body: str) -> None:
        self.attempts += 1
        if self.fail_times > 0:
            self.fail_times -= 1
            raise DeliveryError("Mail server did not accept the message")
        self.sent.append({"from": sender, "to": to, "subject": subject, "body": body})

    def to(self, address: str) -> list[dict]:
        return [m for m in self.sent if m["to"] == address]


class Notifier:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        templates: TemplateStore,
        transport: Transport,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        self.db = db
        self.settings = settings
        self.templates = templates
        self.transport = transport
        self.sleeper = sleeper

    # -- generic sending ------------------------------------------------------
    def send(self, to: str, subject: str, body: str, now: datetime) -> Email:
        email = self.db.emails.add(Email(None, to, subject, body, EmailStatus.QUEUED, 0, "", now, None))
        for attempt in range(1, 3):
            email.attempts = attempt
            try:
                self.transport.send(self.settings.email_sender, to, subject, body)
            except DeliveryError as exc:
                email.last_error = str(exc)
                continue
            email.status = EmailStatus.SENT
            email.sent_at = now
            self.db.emails.update(email)
            return email
        email.status = EmailStatus.FAILED
        self.db.emails.update(email)
        return email

    def render(self, key: str, data: dict) -> tuple[str, str]:
        """Render an email template. The first line is 'Subject: ...'."""
        text = self.templates.email_template(key).render(data)
        first, _, rest = text.partition("\n")
        if not first.lower().startswith("subject:"):
            raise DeliveryError(f"Email template '{key}' must start with a Subject line")
        return first.split(":", 1)[1].strip(), rest.lstrip("\n")

    # -- specific messages ----------------------------------------------------
    def report_link(self, report: Report) -> str:
        return f"{self.settings.base_url}/reports/{report.id}"

    def report_final(self, client: User, report: Report, now: datetime) -> Email:
        inspection = self.db.inspections.get(report.inspection_id)
        prop = self.db.properties.get(inspection.property_id)
        subject, body = self.render(
            "report_final",
            {
                "client": {"name": client.name},
                "property": {"address": prop.address},
                "report": {
                    "reference": report_reference(report.id, report.created_at or now),
                    "link": self.report_link(report),
                    "risk_score": report.risk_score,
                },
            },
        )
        return self.send(client.email, subject, body, now)

    def urgent_finding(self, client: User, report: Report, now: datetime) -> Email:
        inspection = self.db.inspections.get(report.inspection_id)
        prop = self.db.properties.get(inspection.property_id)
        subject, body = self.render(
            "urgent_finding",
            {
                "client": {"name": client.name},
                "property": {"address": prop.address},
                "report": {"link": self.report_link(report)},
            },
        )
        return self.send(client.email, subject, body, now)

    def quote_issued(self, client: User, quote_data: dict, now: datetime) -> Email:
        subject, body = self.render("quote", {"client": {"name": client.name}, "quote": quote_data})
        return self.send(client.email, subject, body, now)

    # -- inspector reminders --------------------------------------------------

    def send_inspection_reminder(self, inspector: User, inspection: Inspection, now: datetime) -> Email:
        """Send a reminder email to an inspector about an upcoming inspection."""
        prop = self.db.properties.get(inspection.property_id)
        subject, body = self.render(
            "inspection_reminder",
            {
                "inspector": {"name": inspector.name},
                "property": {"address": prop.address, "postcode": prop.postcode},
                "inspection": {
                    "date": inspection.starts_at.date().isoformat(),
                    "time": inspection.starts_at.strftime("%H:%M"),
                    "ends": inspection.ends_at.strftime("%H:%M"),
                    "notes": inspection.notes or "none",
                },
            },
        )
        return self.send(inspector.email, subject, body, now)

    def send_reminders_for_day(self, day: datetime, now: datetime) -> list[Email]:
        """Send reminder emails for inspections starting the next working day after `day`."""
        reminder_day = day.date() + timedelta(days=1)
        while not is_working_day(reminder_day):
            reminder_day += timedelta(days=1)

        reminders: list[Email] = []
        for inspection in self.db.inspections.starting_on(reminder_day):
            if inspection.inspector_id is None or inspection.status == InspectionStatus.CANCELLED:
                continue
            inspector = self.db.users.get(inspection.inspector_id)
            if not inspector.active:
                continue
            reminder = self.send_inspection_reminder(inspector, inspection, now)
            reminders.append(reminder)
        return reminders
