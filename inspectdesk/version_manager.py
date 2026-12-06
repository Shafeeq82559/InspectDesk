"""Report versions.

Every change to a report's content is stored as a new version; earlier
versions are never modified.
"""

from __future__ import annotations

from datetime import datetime

from .database import Database
from .errors import ReportLockedError, ValidationError
from .models import Report, ReportVersion


class VersionManager:
    def __init__(self, db: Database):
        self.db = db

    def next_number(self, report: Report) -> int:
        return self.db.versions.highest_number(report.id) + 1

    def add(self, report: Report, content: str, user_id: int, now: datetime, note: str = "") -> ReportVersion:
        if report.locked:
            raise ReportLockedError("This report is final and can no longer be changed")
        if not content.strip():
            raise ValidationError("Report content cannot be empty", field="content")
        version = ReportVersion(
            id=None,
            report_id=report.id,
            number=self.next_number(report),
            content=content,
            created_by=user_id,
            created_at=now,
            note=note.strip(),
        )
        self.db.versions.add(version)
        report.current_version = version.number
        self.db.reports.update(report)
        return version

    def history(self, report_id: int) -> list[ReportVersion]:
        return self.db.versions.for_report(report_id)

    def get(self, report_id: int, number: int) -> ReportVersion:
        return self.db.versions.get(report_id, number)

    def current(self, report: Report) -> ReportVersion | None:
        if not report.current_version:
            return None
        return self.db.versions.get(report.id, report.current_version)

    def summary(self, report_id: int) -> list[dict]:
        return [
            {
                "number": v.number,
                "created_by": v.created_by,
                "created_at": v.created_at.isoformat(timespec="minutes"),
                "note": v.note,
                "length": len(v.content),
            }
            for v in self.history(report_id)
        ]
