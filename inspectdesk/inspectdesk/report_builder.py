"""Create, regenerate, edit and finalise inspection reports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from . import findings as findings_mod
from .audit import AuditLog
from .auth import AccessPolicy
from .config import Settings
from .database import Database
from .errors import ConflictError, ReportLockedError
from .glossary import build_glossary
from .llm_client import TextModel
from .models import InspectionStatus, Report, ReportStatus, ReportVersion, Role, User
from .notifications import Notifier
from .prompt_builder import build_prompt
from .template_store import TemplateStore
from .utils.ids import report_reference
from .version_manager import VersionManager


@dataclass
class BuiltReport:
    report: Report
    version: ReportVersion
    missing_fields: list[str]


class ReportService:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        templates: TemplateStore,
        model: TextModel,
        audit: AuditLog,
        notifier: Notifier,
    ):
        self.db = db
        self.settings = settings
        self.templates = templates
        self.model = model
        self.audit = audit
        self.notifier = notifier
        self.versions = VersionManager(db)
        self.access = AccessPolicy(db)

    # -- creation -------------------------------------------------------------
    def create(self, inspection_id: int, actor: User, now: datetime) -> BuiltReport:
        if actor.role == Role.CLIENT:
            raise ConflictError("Clients cannot create reports")
        inspection = self.db.inspections.get(inspection_id)
        if inspection.status not in (InspectionStatus.IN_PROGRESS, InspectionStatus.COMPLETED):
            raise ConflictError("A report can only be created once the inspection has started")
        if self.db.reports.for_inspection(inspection_id):
            raise ConflictError("This inspection already has a report")
        report = self.db.reports.add(Report(None, inspection_id, ReportStatus.DRAFT, 0, 0, "", now, None))
        self.audit.record("report", report.id, "created", actor.id, now)
        return self._build(report, actor, now, note="First draft")

    def regenerate(self, report_id: int, actor: User, now: datetime, note: str = "Regenerated") -> BuiltReport:
        report = self.db.reports.get(report_id)
        self.access.check_edit_report(actor, report)
        if report.locked:
            raise ReportLockedError("This report is final and can no longer be changed")
        return self._build(report, actor, now, note=note)

    def _build(self, report: Report, actor: User, now: datetime, note: str) -> BuiltReport:
        inspection = self.db.inspections.get(report.inspection_id)
        prop = self.db.properties.get(inspection.property_id)
        found = self.db.findings.for_inspection(inspection.id)
        report.risk_score = findings_mod.risk_score(found)
        if any(f.severity.value == "critical" for f in found) and report.status == ReportStatus.DRAFT:
            report.status = ReportStatus.URGENT
        report.summary = self.summarise(prop, inspection, found)
        template = self.templates.report_template(prop.property_type)
        context = self.render_context(report, now)
        result = template.render_full(context)
        content = result.text
        if result.sections:
            content = content.replace("[[TOC]]", result.table_of_contents())
        version = self.versions.add(report, content, actor.id, now, note)
        return BuiltReport(report, version, result.missing)

    def summarise(self, prop, inspection, found) -> str:
        prompt = build_prompt("summary", prop, inspection, found, word_limit=self.settings.summary_word_limit)
        try:
            completion = self.model.complete(prompt)
        except Exception:
            return "A written summary could not be generated. Please see the findings below."
        return completion.text.strip()

    def render_context(self, report: Report, now: datetime) -> dict:
        inspection = self.db.inspections.get(report.inspection_id)
        prop = self.db.properties.get(inspection.property_id)
        client = self.db.users.get(inspection.client_id)
        inspector = self.db.users.get(inspection.inspector_id) if inspection.inspector_id else None
        found = self.db.findings.for_inspection(inspection.id)
        summary = findings_mod.summarise(found)
        created = report.created_at or now
        return {
            "report": {
                "reference": report_reference(report.id, created),
                "status": report.status.value,
                "urgent": report.status == ReportStatus.URGENT,
                "risk_score": report.risk_score,
                "risk_band": findings_mod.risk_band(report.risk_score),
                "summary": report.summary,
                "generated_at": now,
            },
            "property": {
                "address": prop.address,
                "postcode": prop.postcode,
                "type": prop.property_type.value,
                "floor_area_sqm": prop.floor_area_sqm,
                "year_built": prop.year_built,
            },
            "client": {"name": client.name, "email": client.email},
            "inspector": {"name": inspector.name, "email": inspector.email} if inspector else None,
            "inspection": {
                "date": inspection.starts_at,
                "starts_at": inspection.starts_at,
                "ends_at": inspection.ends_at,
                "notes": inspection.notes,
            },
            "findings": found,
            "rooms": findings_mod.group_by_room(found),
            "counts": summary.by_severity,
            "categories": findings_mod.CATEGORIES,
            "glossary": build_glossary(found) if self.settings.glossary_enabled else [],
        }

    # -- editing --------------------------------------------------------------
    def edit(self, report_id: int, actor: User, content: str, now: datetime, note: str = "") -> ReportVersion:
        report = self.db.reports.get(report_id)
        self.access.check_edit_report(actor, report)
        version = self.versions.add(report, content, actor.id, now, note or "Manual edit")
        self.audit.record("report", report.id, "edited", actor.id, now, f"v{version.number}")
        return version

    def finalise(self, report_id: int, actor: User, now: datetime) -> Report:
        report = self.db.reports.get(report_id)
        self.access.check_edit_report(actor, report)
        if report.locked:
            raise ReportLockedError("This report is already final")
        if not report.current_version:
            raise ConflictError("A report needs at least one version before it can be finalised")
        previous = report.status
        report.status = ReportStatus.FINAL
        report.finalised_at = now
        self.db.reports.update(report)
        self.audit.record("report", report.id, "finalised", actor.id, now, f"from={previous.value}")
        inspection = self.db.inspections.get(report.inspection_id)
        client = self.db.users.get(inspection.client_id)
        self.notifier.report_final(client, report, now)
        return report

    # -- reading --------------------------------------------------------------
    def get_for(self, report_id: int, viewer: User) -> Report:
        report = self.db.reports.get(report_id)
        self.access.check_view_report(viewer, report)
        return report

    def content_for(self, report_id: int, viewer: User, number: int | None = None) -> ReportVersion:
        report = self.get_for(report_id, viewer)
        if number is None:
            current = self.versions.current(report)
            if current is None:
                raise ConflictError("This report has no content yet")
            return current
        return self.versions.get(report.id, number)

    def visible_reports(self, viewer: User) -> list[Report]:
        return [r for r in self.db.reports.all() if self.access.can_view_report(viewer, r)]
