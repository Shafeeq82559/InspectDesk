"""Inspection findings and the report risk score."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime

from .audit import AuditLog
from .database import Database
from .errors import ConflictError, PermissionDenied, ValidationError
from .models import SEVERITY_ORDER, Finding, InspectionStatus, Report, ReportStatus, Role, Severity, User

CATEGORIES = {
    "structural": "Structure",
    "damp": "Damp and moisture",
    "electrical": "Electrical",
    "plumbing": "Plumbing",
    "heating": "Heating and ventilation",
    "roof": "Roof and gutters",
    "fire_safety": "Fire safety",
    "asbestos": "Asbestos",
    "windows": "Windows and doors",
    "finishes": "Internal finishes",
    "drainage": "Drainage",
    "access": "Access and egress",
}

# Points each finding adds to the report risk score.
SEVERITY_WEIGHTS = {
    Severity.MINOR: 1,
    Severity.MODERATE: 3,
    Severity.MAJOR: 7,
    Severity.CRITICAL: 12,
}

RISK_SCORE_CAP = 100


def parse_severity(value: str | Severity) -> Severity:
    if isinstance(value, Severity):
        return value
    try:
        return Severity(str(value).strip().lower())
    except ValueError:
        allowed = ", ".join(s.value for s in SEVERITY_ORDER)
        raise ValidationError(f"Unknown severity '{value}'. Use one of: {allowed}", field="severity")


def normalise_category(value: str) -> str:
    key = value.strip().lower().replace(" ", "_").replace("-", "_")
    if key not in CATEGORIES:
        raise ValidationError(f"Unknown category '{value}'", field="category")
    return key


def risk_score(findings: list[Finding]) -> int:
    score = sum(SEVERITY_WEIGHTS[f.severity] for f in findings)
    return min(score, RISK_SCORE_CAP)


def risk_band(score: int) -> str:
    if score >= 60:
        return "high"
    if score >= 25:
        return "medium"
    return "low"


@dataclass
class FindingSummary:
    total: int
    by_severity: dict[str, int]
    by_category: dict[str, int]
    worst: Severity | None
    rooms: list[str]


def summarise(findings: list[Finding]) -> FindingSummary:
    by_severity = Counter(f.severity.value for f in findings)
    by_category = Counter(f.category for f in findings)
    worst = max((f.severity for f in findings), key=lambda s: s.rank, default=None)
    rooms = sorted({f.room for f in findings})
    return FindingSummary(
        total=len(findings),
        by_severity={s.value: by_severity.get(s.value, 0) for s in SEVERITY_ORDER},
        by_category=dict(sorted(by_category.items())),
        worst=worst,
        rooms=rooms,
    )


def group_by_room(findings: list[Finding]) -> dict[str, list[Finding]]:
    grouped: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        grouped[finding.room].append(finding)
    for room in grouped:
        grouped[room].sort(key=lambda f: (-f.severity.rank, f.id or 0))
    return dict(sorted(grouped.items()))


class FindingService:
    def __init__(self, db: Database, audit: AuditLog):
        self.db = db
        self.audit = audit

    def _editable_inspection(self, inspection_id: int, actor: User):
        inspection = self.db.inspections.get(inspection_id)
        if actor.role == Role.CLIENT:
            raise PermissionDenied("Clients cannot record findings")
        if inspection.status not in (InspectionStatus.IN_PROGRESS, InspectionStatus.COMPLETED):
            raise ConflictError("Findings can only be recorded once the inspection has started")
        report = self.db.reports.for_inspection(inspection_id)
        if report is not None and report.locked:
            raise ConflictError("The report for this inspection is final; findings can no longer change")
        return inspection, report

    def add(
        self,
        inspection_id: int,
        actor: User,
        room: str,
        category: str,
        severity: str | Severity,
        description: str,
        now: datetime,
        photo_ref: str | None = None,
    ) -> Finding:
        _, report = self._editable_inspection(inspection_id, actor)
        if not room.strip():
            raise ValidationError("Room is required", field="room")
        if not description.strip():
            raise ValidationError("Description is required", field="description")
        room = room.strip()
        category = normalise_category(category)
        severity = parse_severity(severity)
        description = description.strip()

        # Check for existing finding with same inspection_id, room, and category
        existing = self._find_existing(inspection_id, room, category)
        if existing is not None:
            self._merge(existing, severity, description)
            self.audit.record("finding", existing.id, "merged", actor.id, now, f"{existing.severity.value} {existing.category}")
            if report is not None:
                self.refresh_report(report, actor, now)
            return existing

        finding = Finding(
            id=None,
            inspection_id=inspection_id,
            room=room,
            category=category,
            severity=severity,
            description=description,
            photo_ref=(photo_ref or None),
            created_at=now,
        )
        self.db.findings.add(finding)
        self.audit.record("finding", finding.id, "added", actor.id, now, f"{finding.severity.value} {finding.category}")
        if report is not None:
            self.refresh_report(report, actor, now)
        return finding

    def _find_existing(self, inspection_id: int, room: str, category: str) -> Finding | None:
        """Return the first finding on this inspection matching room and category, or None."""
        for f in self.db.findings.for_inspection(inspection_id):
            if f.room == room and f.category == category:
                return f
        return None

    def _merge(self, existing: Finding, new_severity: Severity, new_description: str) -> Finding:
        """Merge a new finding into an existing one: keep higher severity, combine descriptions."""
        if new_severity.rank > existing.severity.rank:
            existing.severity = new_severity
        if existing.description:
            existing.description = f"{existing.description}; {new_description}"
        else:
            existing.description = new_description
        self.db.findings.update(existing)
        return existing

    def update(self, finding_id: int, actor: User, now: datetime, **changes) -> Finding:
        finding = self.db.findings.get(finding_id)
        old_room = finding.room
        old_category = finding.category
        _, report = self._editable_inspection(finding.inspection_id, actor)
        if "room" in changes:
            finding.room = changes["room"].strip()
        if "category" in changes:
            finding.category = normalise_category(changes["category"])
        if "severity" in changes:
            finding.severity = parse_severity(changes["severity"])
        if "description" in changes:
            finding.description = changes["description"].strip()
        if "photo_ref" in changes:
            finding.photo_ref = changes["photo_ref"] or None

        # Check if the updated room+category now matches a different existing finding
        new_room = finding.room
        new_category = finding.category
        if old_room != new_room or old_category != new_category:
            other = self._find_existing(finding.inspection_id, new_room, new_category)
            if other is not None and other.id != finding.id:
                # Merge into the other finding
                self._merge(other, finding.severity, finding.description)
                self.db.findings.delete(finding.id)
                finding = other
                self.audit.record("finding", finding.id, "updated", actor.id, now, ",".join(sorted(changes)))
                if report is not None:
                    self.refresh_report(report, actor, now)
                return finding

        self.db.findings.update(finding)
        self.audit.record("finding", finding.id, "updated", actor.id, now, ",".join(sorted(changes)))
        if report is not None:
            self.refresh_report(report, actor, now)
        return finding

    def remove(self, finding_id: int, actor: User, now: datetime) -> None:
        finding = self.db.findings.get(finding_id)
        _, report = self._editable_inspection(finding.inspection_id, actor)
        self.db.findings.delete(finding_id)
        self.audit.record("finding", finding_id, "removed", actor.id, now)
        if report is not None:
            self.refresh_report(report, actor, now)

    def for_inspection(self, inspection_id: int) -> list[Finding]:
        return self.db.findings.for_inspection(inspection_id)

    def refresh_report(self, report: Report, actor: User, now: datetime) -> Report:
        """Recompute the risk score and raise the report to urgent if needed."""
        findings = self.db.findings.for_inspection(report.inspection_id)
        report.risk_score = risk_score(findings)
        if any(f.severity == Severity.CRITICAL for f in findings) and report.status == ReportStatus.DRAFT:
            report.status = ReportStatus.URGENT
        self.db.reports.update(report)
        return report
