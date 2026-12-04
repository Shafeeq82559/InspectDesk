"""Report turnaround targets.

Target: a report is final within 3 working days of the inspection ending
(5 working days for commercial premises). Working days skip weekends and
bank holidays.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from .database import Database
from .holidays import is_bank_holiday
from .models import PropertyType, ReportStatus

TARGET_WORKING_DAYS = {PropertyType.RESIDENTIAL: 3, PropertyType.COMMERCIAL: 5}
END_OF_DAY = time(17, 30)


def is_working_day(day: date) -> bool:
    return day.weekday() < 5 and not is_bank_holiday(day)


def add_working_days(day: date, count: int) -> date:
    current = day
    added = 0
    while added < count:
        current += timedelta(days=1)
        if is_working_day(current):
            added += 1
    return current


def working_days_between(start: date, end: date) -> int:
    if end <= start:
        return 0
    days = 0
    current = start
    while current < end:
        current += timedelta(days=1)
        if is_working_day(current):
            days += 1
    return days


@dataclass
class SlaStatus:
    report_id: int | None
    inspection_id: int
    due_at: datetime
    finished_at: datetime | None
    met: bool | None
    working_days_late: int

    @property
    def state(self) -> str:
        if self.met is None:
            return "open"
        return "met" if self.met else "missed"


class SlaTracker:
    def __init__(self, db: Database):
        self.db = db

    def due_at(self, inspection_id: int) -> datetime:
        inspection = self.db.inspections.get(inspection_id)
        prop = self.db.properties.get(inspection.property_id)
        target = TARGET_WORKING_DAYS[prop.property_type]
        due_day = add_working_days(inspection.ends_at.date(), target)
        return datetime.combine(due_day, END_OF_DAY)

    def status(self, inspection_id: int, now: datetime) -> SlaStatus:
        due = self.due_at(inspection_id)
        report = self.db.reports.for_inspection(inspection_id)
        finished = report.finalised_at if report and report.status == ReportStatus.FINAL else None
        if finished is not None:
            met = finished <= due
            late = 0 if met else working_days_between(due.date(), finished.date())
            return SlaStatus(report.id, inspection_id, due, finished, met, late)
        if now > due:
            return SlaStatus(report.id if report else None, inspection_id, due, None, False, working_days_between(due.date(), now.date()))
        return SlaStatus(report.id if report else None, inspection_id, due, None, None, 0)

    def at_risk(self, now: datetime, within_hours: int = 24) -> list[SlaStatus]:
        risky = []
        for inspection in self.db.inspections.all():
            if inspection.ends_at > now:
                continue
            status = self.status(inspection.id, now)
            if status.state == "open" and status.due_at - now <= timedelta(hours=within_hours):
                risky.append(status)
            elif status.state == "missed" and status.finished_at is None:
                risky.append(status)
        return sorted(risky, key=lambda s: s.due_at)
