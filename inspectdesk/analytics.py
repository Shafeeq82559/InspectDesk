"""Management statistics for the admin dashboard."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import mean, median

from .database import Database
from .findings import CATEGORIES, risk_band
from .models import InspectionStatus, ReportStatus, Role, Severity


@dataclass
class InspectorStats:
    inspector_id: int
    name: str
    completed: int
    cancelled: int
    upcoming: int
    average_risk: float | None
    findings_recorded: int


@dataclass
class Turnaround:
    reports: int
    average_hours: float | None
    median_hours: float | None
    slowest_hours: float | None


def _month_key(moment: datetime | date) -> str:
    return f"{moment.year}-{moment.month:02d}"


class Analytics:
    def __init__(self, db: Database):
        self.db = db

    def inspections_by_status(self) -> dict[str, int]:
        counts = Counter(i.status.value for i in self.db.inspections.all())
        return {s.value: counts.get(s.value, 0) for s in InspectionStatus}

    def inspections_per_month(self, months: int, now: datetime) -> dict[str, int]:
        keys = []
        cursor = date(now.year, now.month, 1)
        for _ in range(months):
            keys.append(_month_key(cursor))
            cursor = (cursor - timedelta(days=1)).replace(day=1)
        keys.reverse()
        counts = Counter(_month_key(i.starts_at) for i in self.db.inspections.all() if i.status != InspectionStatus.CANCELLED)
        return {k: counts.get(k, 0) for k in keys}

    def inspector_stats(self, now: datetime) -> list[InspectorStats]:
        stats = []
        inspections = self.db.inspections.all()
        for inspector in self.db.users.with_role(Role.INSPECTOR):
            mine = [i for i in inspections if i.inspector_id == inspector.id]
            risks = []
            findings_count = 0
            for inspection in mine:
                report = self.db.reports.for_inspection(inspection.id)
                if report:
                    risks.append(report.risk_score)
                findings_count += len(self.db.findings.for_inspection(inspection.id))
            stats.append(
                InspectorStats(
                    inspector_id=inspector.id,
                    name=inspector.name,
                    completed=sum(1 for i in mine if i.status == InspectionStatus.COMPLETED),
                    cancelled=sum(1 for i in mine if i.status == InspectionStatus.CANCELLED),
                    upcoming=sum(1 for i in mine if i.is_active() and i.starts_at > now),
                    average_risk=round(mean(risks), 1) if risks else None,
                    findings_recorded=findings_count,
                )
            )
        return sorted(stats, key=lambda s: (-s.completed, s.name))

    def findings_by_category(self) -> dict[str, dict[str, int]]:
        table: dict[str, Counter] = defaultdict(Counter)
        for inspection in self.db.inspections.all():
            for finding in self.db.findings.for_inspection(inspection.id):
                table[finding.category][finding.severity.value] += 1
        return {
            CATEGORIES.get(cat, cat): {s.value: counts.get(s.value, 0) for s in Severity}
            for cat, counts in sorted(table.items())
        }

    def risk_distribution(self) -> dict[str, int]:
        bands = Counter(risk_band(r.risk_score) for r in self.db.reports.all())
        return {band: bands.get(band, 0) for band in ("low", "medium", "high")}

    def report_turnaround(self) -> Turnaround:
        hours = []
        for report in self.db.reports.all():
            if report.status != ReportStatus.FINAL or not report.finalised_at:
                continue
            inspection = self.db.inspections.get(report.inspection_id)
            hours.append((report.finalised_at - inspection.ends_at).total_seconds() / 3600)
        if not hours:
            return Turnaround(0, None, None, None)
        return Turnaround(len(hours), round(mean(hours), 1), round(median(hours), 1), round(max(hours), 1))

    def cancellation_rate(self) -> float:
        inspections = self.db.inspections.all()
        if not inspections:
            return 0.0
        cancelled = sum(1 for i in inspections if i.status == InspectionStatus.CANCELLED)
        return round(cancelled / len(inspections), 3)

    def busiest_days(self, top: int = 5) -> list[tuple[str, int]]:
        counts = Counter(
            i.starts_at.date().isoformat() for i in self.db.inspections.all() if i.status != InspectionStatus.CANCELLED
        )
        return counts.most_common(top)

    def dashboard(self, now: datetime) -> dict:
        turnaround = self.report_turnaround()
        return {
            "inspections_by_status": self.inspections_by_status(),
            "inspections_per_month": self.inspections_per_month(6, now),
            "risk_distribution": self.risk_distribution(),
            "cancellation_rate": self.cancellation_rate(),
            "turnaround_hours": {
                "reports": turnaround.reports,
                "average": turnaround.average_hours,
                "median": turnaround.median_hours,
                "slowest": turnaround.slowest_hours,
            },
            "inspectors": [s.__dict__ for s in self.inspector_stats(now)],
        }
