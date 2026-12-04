"""Markdown export: the stored report body plus a findings table."""

from __future__ import annotations

from ..findings import CATEGORIES, group_by_room
from ..models import Finding, Report, ReportVersion


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


class MarkdownExporter:
    content_type = "text/markdown; charset=utf-8"
    extension = "md"

    def export(self, report: Report, version: ReportVersion, findings: list[Finding], title: str) -> str:
        parts = [version.content.rstrip(), "", "## Findings table", "", self.findings_table(findings), "", f"_Version {version.number}_", ""]
        return "\n".join(parts)

    def findings_table(self, findings: list[Finding]) -> str:
        if not findings:
            return "No findings were recorded."
        lines = ["| Room | Category | Severity | Description |", "| --- | --- | --- | --- |"]
        for room, items in group_by_room(findings).items():
            for f in items:
                lines.append(
                    f"| {_cell(room)} | {_cell(CATEGORIES.get(f.category, f.category))} | {f.severity.value.title()} | {_cell(f.description)} |"
                )
        return "\n".join(lines)
