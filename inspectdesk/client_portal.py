"""Read-only views for the client portal home page."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .database import Database
from .errors import PermissionDenied
from .models import InspectionStatus, QuoteStatus, ReportStatus, Role, User
from .utils.dates import format_date_long, format_time
from .utils.ids import report_reference


@dataclass
class PortalItem:
    kind: str
    title: str
    detail: str
    link: str
    sort_key: str


@dataclass
class PortalHome:
    greeting: str
    upcoming: list[PortalItem] = field(default_factory=list)
    reports: list[PortalItem] = field(default_factory=list)
    quotes: list[PortalItem] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)


def greeting_for(user: User, now: datetime) -> str:
    part = "morning" if now.hour < 12 else "afternoon" if now.hour < 18 else "evening"
    first = user.name.split()[0] if user.name.strip() else "there"
    return f"Good {part}, {first}"


class ClientPortal:
    def __init__(self, db: Database, base_url: str):
        self.db = db
        self.base_url = base_url.rstrip("/")

    def home(self, user: User, now: datetime) -> PortalHome:
        if user.role != Role.CLIENT:
            raise PermissionDenied("The portal is for clients")
        home = PortalHome(greeting_for(user, now))
        inspections = self.db.inspections.for_client(user.id)
        for inspection in inspections:
            prop = self.db.properties.get(inspection.property_id)
            if inspection.is_active() and inspection.starts_at >= now:
                state = "Booked" if inspection.status == InspectionStatus.SCHEDULED else "Awaiting confirmation"
                home.upcoming.append(
                    PortalItem(
                        "inspection",
                        prop.address,
                        f"{format_date_long(inspection.starts_at.date())} at {format_time(inspection.starts_at)} ({state})",
                        f"{self.base_url}/inspections/{inspection.id}",
                        inspection.starts_at.isoformat(),
                    )
                )
            report = self.db.reports.for_inspection(inspection.id)
            if report is None:
                continue
            label = {ReportStatus.DRAFT: "In preparation", ReportStatus.URGENT: "In preparation (urgent items)", ReportStatus.FINAL: "Ready"}[
                report.status
            ]
            reference = report_reference(report.id, report.created_at or now)
            home.reports.append(
                PortalItem("report", f"{reference}: {prop.address}", label, f"{self.base_url}/reports/{report.id}", reference)
            )
            if report.status == ReportStatus.URGENT:
                home.alerts.append(f"Urgent items were found at {prop.address}. Your report is being finalised.")
        rows = self.db.conn.execute("SELECT id FROM quotes WHERE client_id = ? ORDER BY issued_at DESC", (user.id,)).fetchall()
        for (quote_id,) in rows:
            quote = self.db.quotes.get(quote_id)
            if quote.status != QuoteStatus.OPEN:
                continue
            prop = self.db.properties.get(quote.property_id)
            home.quotes.append(
                PortalItem(
                    "quote",
                    prop.address,
                    f"£{quote.total} including VAT, valid until {format_date_long(quote.valid_until.date())}",
                    f"{self.base_url}/quotes/{quote.id}",
                    quote.issued_at.isoformat(),
                )
            )
        home.upcoming.sort(key=lambda i: i.sort_key)
        home.reports.sort(key=lambda i: i.sort_key, reverse=True)
        return home
