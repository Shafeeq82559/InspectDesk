"""HTML export.

Converts the Markdown report body to simple HTML and appends a findings
table. All text that came from users must be escaped.
"""

from __future__ import annotations

import re

from ..findings import CATEGORIES, group_by_room
from ..models import Finding, Report, ReportVersion
from ..utils.text import html_escape

STYLE = """
body { font-family: Arial, sans-serif; max-width: 860px; margin: 2rem auto; color: #1d2433; line-height: 1.5; }
h1 { color: #17375e; border-bottom: 2px solid #17375e; padding-bottom: .3rem; }
h2 { color: #17375e; margin-top: 2rem; }
table { border-collapse: collapse; width: 100%; margin: 1rem 0; }
th, td { border: 1px solid #c9d1de; padding: .4rem .6rem; text-align: left; vertical-align: top; }
th { background: #eef2f8; }
.sev-critical { color: #b00020; font-weight: bold; }
.sev-major { color: #c45a00; font-weight: bold; }
.sev-moderate { color: #8a6d00; }
.sev-minor { color: #3b6e3b; }
.urgent { background: #fde8ea; border: 1px solid #b00020; padding: .6rem 1rem; }
"""

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET = re.compile(r"^[-*]\s+(.*)$")
_NUMBERED = re.compile(r"^\d+\.\s+(.*)$")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")


def inline(text: str) -> str:
    escaped = html_escape(text)
    escaped = _BOLD.sub(r"<strong>\1</strong>", escaped)
    escaped = _ITALIC.sub(r"<em>\1</em>", escaped)
    escaped = _LINK.sub(lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', escaped)
    return escaped


def markdown_to_html(markdown: str) -> str:
    out: list[str] = []
    paragraph: list[str] = []
    list_kind: str | None = None

    def close_paragraph():
        if paragraph:
            out.append("<p>" + " ".join(inline(p) for p in paragraph) + "</p>")
            paragraph.clear()

    def close_list():
        nonlocal list_kind
        if list_kind:
            out.append(f"</{list_kind}>")
            list_kind = None

    for raw in markdown.splitlines():
        line = raw.rstrip()
        if not line.strip():
            close_paragraph()
            close_list()
            continue
        heading = _HEADING.match(line)
        if heading:
            close_paragraph()
            close_list()
            level = len(heading.group(1))
            title = heading.group(2)
            anchor = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
            out.append(f'<h{level} id="{anchor}">{inline(title)}</h{level}>')
            continue
        bullet = _BULLET.match(line) or _NUMBERED.match(line)
        if bullet:
            close_paragraph()
            kind = "ol" if _NUMBERED.match(line) else "ul"
            if list_kind != kind:
                close_list()
                out.append(f"<{kind}>")
                list_kind = kind
            out.append(f"<li>{inline(bullet.group(1))}</li>")
            continue
        close_list()
        paragraph.append(line.strip())
    close_paragraph()
    close_list()
    return "\n".join(out)


class HtmlExporter:
    content_type = "text/html; charset=utf-8"
    extension = "html"

    def export(self, report: Report, version: ReportVersion, findings: list[Finding], title: str) -> str:
        body = markdown_to_html(version.content)
        banner = ""
        if report.status.value == "urgent":
            banner = '<div class="urgent">This report contains critical findings that need immediate attention.</div>'
        return (
            "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            f"<title>{html_escape(title)}</title>\n<style>{STYLE}</style>\n</head>\n<body>\n"
            f"{banner}\n{body}\n<h2 id=\"findings-table\">Findings table</h2>\n{self.findings_table(findings)}\n"
            f"<footer><p>Version {version.number}</p></footer>\n</body>\n</html>\n"
        )

    def findings_table(self, findings: list[Finding]) -> str:
        if not findings:
            return "<p>No findings were recorded.</p>"
        rows = []
        for room, items in group_by_room(findings).items():
            for f in items:
                rows.append(
                    "<tr>"
                    f"<td>{html_escape(room)}</td>"
                    f"<td>{html_escape(CATEGORIES.get(f.category, f.category))}</td>"
                    f'<td class="sev-{f.severity.value}">{f.severity.value.title()}</td>'
                    f"<td>{html_escape(f.description)}</td>"
                    f"<td>{html_escape(f.photo_ref or '')}</td>"
                    "</tr>"
                )
        header = "<tr><th>Room</th><th>Category</th><th>Severity</th><th>Description</th><th>Photo</th></tr>"
        return "<table>\n" + header + "\n" + "\n".join(rows) + "\n</table>"
