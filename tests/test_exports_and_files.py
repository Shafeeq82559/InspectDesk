from datetime import timedelta

import pytest

from conftest import NOW, WEDNESDAY_10
from inspectdesk.errors import DeliveryError, ImportFormatError, NotFoundError, ValidationError
from inspectdesk.exporters import HtmlExporter, MarkdownExporter, findings_to_csv
from inspectdesk.exporters.html_exporter import markdown_to_html
from inspectdesk.file_reader import import_findings_csv
from inspectdesk.models import EmailStatus

LATER = WEDNESDAY_10 + timedelta(hours=3)


@pytest.fixture
def report_with_findings(desk, live_inspection, inspector):
    desk.findings.add(live_inspection.id, inspector, "Kitchen", "electrical", "major", "Socket <b>scorched</b> & loose", WEDNESDAY_10)
    desk.findings.add(live_inspection.id, inspector, "Hall", "finishes", "minor", "Scuffed skirting board.", WEDNESDAY_10)
    built = desk.reports.create(live_inspection.id, inspector, LATER)
    return built


# -- exporters ---------------------------------------------------------------

def test_markdown_to_html_basics():
    html = markdown_to_html("# Title\n\nSome **bold** text.\n\n- one\n- two\n\n1. first\n")
    assert '<h1 id="title">Title</h1>' in html
    assert "<p>Some <strong>bold</strong> text.</p>" in html
    assert "<ul>\n<li>one</li>\n<li>two</li>\n</ul>" in html
    assert "<ol>\n<li>first</li>\n</ol>" in html


def test_markdown_to_html_escapes_text():
    assert "&lt;script&gt;" in markdown_to_html("Hello <script>alert(1)</script>")


def test_html_export_escapes_finding_descriptions(desk, report_with_findings):
    built = report_with_findings
    found = desk.db.findings.for_inspection(built.report.inspection_id)
    html = HtmlExporter().export(built.report, built.version, found, "Report <1>")
    assert "Socket &lt;b&gt;scorched&lt;/b&gt; &amp; loose" in html
    assert "<title>Report &lt;1&gt;</title>" in html
    assert '<td class="sev-major">Major</td>' in html


def test_html_export_escapes_room_names(desk, live_inspection, inspector):
    desk.findings.add(live_inspection.id, inspector, "Kitchen<script>alert(1)</script>", "electrical", "minor", "Wiring OK.", WEDNESDAY_10)
    built = desk.reports.create(live_inspection.id, inspector, LATER)
    found = desk.db.findings.for_inspection(built.report.inspection_id)
    html = HtmlExporter().export(built.report, built.version, found, "R")
    assert "Kitchen&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_html_export_escapes_photo_references(desk, live_inspection, inspector):
    desk.findings.add(live_inspection.id, inspector, "Hall", "finishes", "minor", "Scuff mark.", WEDNESDAY_10, photo_ref='<img src=x onerror=alert(1)>')
    built = desk.reports.create(live_inspection.id, inspector, LATER)
    found = desk.db.findings.for_inspection(built.report.inspection_id)
    html = HtmlExporter().export(built.report, built.version, found, "R")
    assert "&lt;img src=x onerror=alert(1)&gt;" in html


def test_html_export_urgent_banner(desk, live_inspection, inspector):
    desk.findings.add(live_inspection.id, inspector, "Hall", "fire_safety", "critical", "No smoke alarms.", WEDNESDAY_10)
    built = desk.reports.create(live_inspection.id, inspector, LATER)
    html = HtmlExporter().export(built.report, built.version, desk.db.findings.for_inspection(live_inspection.id), "R")
    assert 'class="urgent"' in html


def test_markdown_export_table(desk, report_with_findings):
    built = report_with_findings
    found = desk.db.findings.for_inspection(built.report.inspection_id)
    md = MarkdownExporter().export(built.report, built.version, found, "R")
    assert "| Room | Category | Severity | Description |" in md
    assert "| Hall | Internal finishes | Minor | Scuffed skirting board. |" in md
    assert md.rstrip().endswith("_Version 1_")


def test_csv_export(desk, report_with_findings):
    found = desk.db.findings.for_inspection(report_with_findings.report.inspection_id)
    lines = findings_to_csv(found).splitlines()
    assert lines[0] == "id,room,category,category_label,severity,description,photo_ref"
    assert lines[1].startswith("2,Hall,finishes,Internal finishes,minor")
    assert len(lines) == 3


# -- CSV import --------------------------------------------------------------

def test_import_csv(desk, live_inspection, inspector):
    content = b"Room,Category,Severity,Note\nKitchen,damp,minor,Mould behind fridge\nLoft,roof,major,Daylight through tiles\n"
    result = import_findings_csv(content, live_inspection.id, inspector, desk.findings, WEDNESDAY_10)
    assert result.count == 2
    assert [f.room for f in desk.findings.for_inspection(live_inspection.id)] == ["Kitchen", "Loft"]


def test_import_accepts_synonyms_and_semicolons(desk, live_inspection, inspector):
    content = "Location;Type;Priority;Comments;Photo\nGarage;electrical;moderate;Loose socket;p/1.jpg\n".encode("utf-8-sig")
    result = import_findings_csv(content, live_inspection.id, inspector, desk.findings, WEDNESDAY_10)
    assert result.count == 1
    assert result.created[0].photo_ref == "p/1.jpg"


def test_import_missing_column(desk, live_inspection, inspector):
    with pytest.raises(ImportFormatError, match="note"):
        import_findings_csv(b"room,category,severity\nA,damp,minor\n", live_inspection.id, inspector, desk.findings, WEDNESDAY_10)


def test_import_empty_file(desk, live_inspection, inspector):
    with pytest.raises(ImportFormatError):
        import_findings_csv(b"\n\n", live_inspection.id, inspector, desk.findings, WEDNESDAY_10)


# -- storage -----------------------------------------------------------------

def test_storage_round_trip(desk):
    stored = desk.storage.put("reports/1/r.html", b"<p>x</p>", "text/html", NOW, {"report": 1})
    assert stored.size == 8
    assert desk.storage.get("reports/1/r.html") == b"<p>x</p>"
    assert desk.storage.info("reports/1/r.html").metadata == {"report": 1}
    assert desk.storage.list("reports/") == ["reports/1/r.html"]
    desk.storage.delete("reports/1/r.html")
    with pytest.raises(NotFoundError):
        desk.storage.get("reports/1/r.html")


def test_upload_limit_is_10_mb(desk):
    desk.storage.put("big/ok.bin", b"x" * (10 * 1024 * 1024), "application/octet-stream", NOW)
    with pytest.raises(ValidationError, match="10 MB"):
        desk.storage.put("big/too.bin", b"x" * (10 * 1024 * 1024 + 1), "application/octet-stream", NOW)


@pytest.mark.parametrize("key", ["", "/abs", "../escape", "a/../b"])
def test_bad_storage_keys(desk, key):
    with pytest.raises(ValidationError):
        desk.storage.put(key, b"x", "text/plain", NOW)


def test_photo_upload(desk):
    stored = desk.photos.upload(5, "kitchen 1.jpg", b"\xff\xd8fakejpeg", NOW)
    assert stored.key.startswith("inspections/5/photos/")
    assert stored.key.endswith("kitchen_1.jpg")
    assert desk.photos.exists(stored.key)
    with pytest.raises(ValidationError):
        desk.photos.upload(5, "notes.txt", b"hello", NOW)


# -- email -------------------------------------------------------------------

def test_send_email(desk):
    email = desk.notifier.send("a@example.com", "Hi", "Body", NOW)
    assert email.status == EmailStatus.SENT
    assert email.attempts == 1
    assert desk.transport.to("a@example.com")[0]["from"] == "reports@inspectdesk.example"


def test_email_retried_after_failure(desk):
    desk.transport.fail_times = 1
    email = desk.notifier.send("a@example.com", "Hi", "Body", NOW)
    assert email.status == EmailStatus.SENT
    assert email.attempts == 2


def test_email_template_needs_subject(desk, tmp_path):
    from inspectdesk.template_store import TemplateStore

    (tmp_path / "emails").mkdir()
    (tmp_path / "emails" / "report_final.txt").write_text("No subject here", encoding="utf-8")
    desk.notifier.templates = TemplateStore(tmp_path)
    with pytest.raises(DeliveryError):
        desk.notifier.render("report_final", {})
