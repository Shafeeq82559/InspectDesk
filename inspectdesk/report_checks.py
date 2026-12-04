"""Quality checks shown to the inspector before a report is finalised.

Checks never block finalising; they return warnings for the reviewer.
"""

from __future__ import annotations

from dataclasses import dataclass

from .database import Database
from .findings import risk_score
from .models import Report
from .utils.text import word_count
from .validators import report_content_problems


@dataclass
class Warning:
    code: str
    message: str


class ReportChecker:
    def __init__(self, db: Database):
        self.db = db

    def check(self, report: Report) -> list[Warning]:
        warnings: list[Warning] = []
        findings = self.db.findings.for_inspection(report.inspection_id)
        if not report.summary.strip():
            warnings.append(Warning("summary_missing", "The report has no summary."))
        elif word_count(report.summary) < 15:
            warnings.append(Warning("summary_short", "The summary is very short."))
        if report.risk_score != risk_score(findings):
            warnings.append(Warning("risk_stale", "The risk score is out of date; regenerate the report."))
        if not findings:
            warnings.append(Warning("no_findings", "No findings were recorded. Confirm the property has no defects."))
        descriptions = [f.description.strip().lower() for f in findings]
        if len(descriptions) != len(set(descriptions)):
            warnings.append(Warning("repeated_text", "Two or more findings have identical descriptions."))
        short = [f for f in findings if word_count(f.description) < 4]
        if short:
            warnings.append(Warning("short_descriptions", f"{len(short)} finding(s) have very short descriptions."))
        if report.current_version:
            version = self.db.versions.get(report.id, report.current_version)
            for problem in report_content_problems(version.content):
                warnings.append(Warning("content", problem.message))
        return warnings
