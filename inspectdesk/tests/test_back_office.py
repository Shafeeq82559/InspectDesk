import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from conftest import NOW, WEDNESDAY_10, started_inspection
from inspectdesk import geo, validators
from inspectdesk.analytics import Analytics
from inspectdesk.errors import AuthError, ConflictError, ValidationError
from inspectdesk.glossary import build_glossary, terms_in_text
from inspectdesk.invoicing import InvoiceService, InvoiceStatus
from inspectdesk.jobs import JobRunner
from inspectdesk.migrations import MIGRATIONS, current_version, migrate
from inspectdesk.models import Finding, QuoteStatus, Severity
from inspectdesk.rate_limit import LoginLimiter
from inspectdesk.report_checks import ReportChecker
from inspectdesk.schedule_planner import SchedulePlanner, week_days
from inspectdesk.search import FindingIndex, SearchFilters
from inspectdesk.utils import dates, text
from inspectdesk.webhooks import RecordingPoster, WebhookService, verify


# -- validators ----------------------------------------------------------------

@pytest.mark.parametrize("raw, clean", [("sw1a1aa", "SW1A 1AA"), (" bs1 4dj ", "BS1 4DJ"), ("M1 1AE", "M1 1AE")])
def test_postcodes(raw, clean):
    assert validators.normalise_postcode(raw) == clean


@pytest.mark.parametrize("bad", ["", "12345", "QQ1 1QQ1"])
def test_bad_postcodes(bad):
    with pytest.raises(ValidationError):
        validators.normalise_postcode(bad)


def test_address_normalisation():
    assert validators.normalise_address("14 orchard ln., bristol") == "14 Orchard Lane, Bristol"


def test_report_content_problems():
    problems = validators.report_content_problems("# Report\n\nNo headings we need {{ x }}")
    messages = [p.message for p in problems]
    assert any("summary" in m for m in messages)
    assert any("template tags" in m for m in messages)


def test_year_built():
    assert validators.check_year_built("", 2026) is None
    assert validators.check_year_built("1931", 2026) == 1931
    with pytest.raises(ValidationError):
        validators.check_year_built("2030", 2026)


# -- utils -------------------------------------------------------------------

def test_dates_helpers():
    assert dates.next_weekday(date(2026, 3, 6)) == date(2026, 3, 9)
    assert dates.add_working_days(date(2026, 3, 6), 2) == date(2026, 3, 10)
    assert dates.subtract_months(datetime(2026, 3, 31), 1) == datetime(2026, 2, 28)
    assert dates.format_duration(135) == "2 h 15 min"
    assert dates.parse_datetime("2026-03-04 10:30:45Z") == datetime(2026, 3, 4, 10, 30)


def test_text_helpers():
    assert text.truncate_words("a b c d", 2) == "a b..."
    assert text.slugify("Fire Safety & Egress") == "fire-safety-egress"
    assert text.join_human(["a", "b", "c"]) == "a, b and c"
    assert text.mask_email("priya@x.com") == "p***a@x.com"


# -- glossary ----------------------------------------------------------------

def test_glossary_terms_and_aliases():
    assert terms_in_text("Damp proof course bridged by render; rising damp present.") == {"dpc", "rising damp"}
    findings = [Finding(1, 1, "Hall", "electrical", Severity.MAJOR, "Old fuse board, no RCD.")]
    assert [e.term for e in build_glossary(findings)] == ["Consumer unit", "RCD"]


# -- geo ---------------------------------------------------------------------

def test_regions_and_travel():
    assert geo.region_for("SW1A 1AA") == "London"
    assert geo.region_for("CF10 4AA") == "Wales"
    estimate = geo.estimate_travel("BS1 4DJ", "CF10 4AA")
    assert 40 < estimate.distance_km < 70
    assert geo.estimate_travel("BS1 4DJ", "ZE1 0AA") is None
    assert geo.long_drives(["BS1 4DJ", "EH1 1AA"])


# -- search ------------------------------------------------------------------

def test_search_index(desk, live_inspection, inspector):
    desk.findings.add(live_inspection.id, inspector, "Kitchen", "electrical", "major", "Sockets have no RCD protection.", WEDNESDAY_10)
    desk.findings.add(live_inspection.id, inspector, "Loft", "roof", "minor", "Slipped tiles near the chimney.", WEDNESDAY_10)
    index = FindingIndex(desk.db)
    assert index.rebuild() == 2
    assert [h.finding.room for h in index.search("rcd sockets")] == ["Kitchen"]
    assert [h.finding.room for h in index.search("electr")] == ["Kitchen"]
    assert [h.finding.room for h in index.search("", SearchFilters(severities={Severity.MINOR}))] == ["Loft"]
    assert index.suggest("ch") == ["chimney"]


# -- analytics ---------------------------------------------------------------

def test_analytics(desk, client, house, admin, inspector):
    inspection = started_inspection(desk, client, house, admin, inspector)
    desk.findings.add(inspection.id, inspector, "Hall", "damp", "major", "Rising damp on the party wall.", WEDNESDAY_10)
    desk.scheduling.complete(inspection.id, inspector, WEDNESDAY_10 + timedelta(hours=2))
    report = desk.reports.create(inspection.id, inspector, WEDNESDAY_10 + timedelta(hours=3)).report
    desk.reports.finalise(report.id, inspector, WEDNESDAY_10 + timedelta(hours=26))
    analytics = Analytics(desk.db)
    assert analytics.inspections_by_status()["completed"] == 1
    assert analytics.inspections_per_month(2, NOW) == {"2026-02": 0, "2026-03": 1}
    assert analytics.report_turnaround().average_hours == 24.0
    [stats] = analytics.inspector_stats(NOW)
    assert (stats.completed, stats.findings_recorded, stats.average_risk) == (1, 1, 7)
    assert analytics.findings_by_category()["Damp and moisture"]["major"] == 1


# -- invoicing ---------------------------------------------------------------

def test_invoice_from_accepted_quote(desk, client, house, admin, inspector):
    quote = desk.pricing.quote(client, house.id, NOW)
    desk.pricing.accept(quote.id, client, NOW)
    inspection = started_inspection(desk, client, house, admin, inspector)
    service = InvoiceService(desk.db)
    with pytest.raises(ConflictError):
        service.raise_for(inspection.id, NOW)
    desk.scheduling.complete(inspection.id, inspector, WEDNESDAY_10)
    invoice = service.raise_for(inspection.id, datetime(2026, 3, 5, 9, 0))
    assert invoice.number == "INV-2026-0001"
    assert (invoice.net, invoice.vat, invoice.total) == (Decimal("250.00"), Decimal("50.00"), Decimal("300.00"))
    assert invoice.due_at == datetime(2026, 4, 4, 9, 0)
    assert service.overdue(datetime(2026, 4, 10, 9, 0))[0].days_overdue(datetime(2026, 4, 10, 9, 0)) == 6
    assert service.mark_paid(invoice.id, datetime(2026, 3, 20, 9, 0)).status == InvoiceStatus.PAID
    assert "INVOICE INV-2026-0001" in service.as_text(service.get(invoice.id))


def test_invoice_needs_accepted_quote(desk, client, house, admin, inspector):
    inspection = started_inspection(desk, client, house, admin, inspector)
    desk.scheduling.complete(inspection.id, inspector, WEDNESDAY_10)
    with pytest.raises(ConflictError, match="accepted quote"):
        InvoiceService(desk.db).raise_for(inspection.id, NOW)


# -- jobs --------------------------------------------------------------------

def test_expire_quotes_job(desk, client, house):
    quote = desk.pricing.quote(client, house.id, NOW)
    runner = JobRunner(desk)
    assert runner.run("expire_quotes", NOW + timedelta(days=29)) == {"expired": 0}
    assert runner.run("expire_quotes", NOW + timedelta(days=31)) == {"expired": 1}
    assert desk.db.quotes.get(quote.id).status == QuoteStatus.EXPIRED
    assert runner.history("expire_quotes") == [("2026-03-31T08:00", True), ("2026-04-02T08:00", True)]


def test_retry_failed_emails_job(desk):
    desk.transport.fail_times = 2
    email = desk.notifier.send("a@example.com", "Hi", "Body", NOW)
    assert email.status.value == "failed"
    assert JobRunner(desk).run("retry_failed_emails", NOW + timedelta(hours=1)) == {"retried": 1, "sent": 1}


def test_nightly_run_includes_lint(desk):
    results = JobRunner(desk).run_nightly(NOW)
    assert set(results) == {"expire_quotes", "lint_templates", "purge_sessions", "retry_failed_emails"}
    assert results["lint_templates"]["errors"] == []


# -- migrations --------------------------------------------------------------

def test_migrations_are_idempotent():
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE findings (id INTEGER PRIMARY KEY);"
        "CREATE TABLE reports (id INTEGER PRIMARY KEY);"
        "CREATE TABLE inspections (id INTEGER PRIMARY KEY);"
        "CREATE TABLE report_versions (id INTEGER PRIMARY KEY, report_id INTEGER, number INTEGER, note TEXT);"
    )
    assert migrate(conn, NOW) == [1, 2, 3, 4, 5]
    assert migrate(conn, NOW) == []
    assert current_version(conn) == len(MIGRATIONS)


# -- webhooks ----------------------------------------------------------------

def test_webhook_signed_delivery():
    poster = RecordingPoster()
    service = WebhookService(poster)
    service.register(7, "https://agent.example/hooks", "s3cret-s3cret-s3cret")
    delivery = service.emit(7, "report.finalised", {"report_id": 1}, NOW)
    assert delivery.status == 200
    sent = poster.requests[0]
    assert verify("s3cret-s3cret-s3cret", sent["body"], sent["headers"]["X-InspectDesk-Signature"])


def test_webhook_validation_and_disable_after_failures():
    service = WebhookService(RecordingPoster(status=500))
    with pytest.raises(ValidationError):
        service.register(1, "http://insecure.example", "s3cret-s3cret-s3cret")
    endpoint = service.register(1, "https://down.example", "s3cret-s3cret-s3cret")
    for _ in range(5):
        service.emit(1, "quote.issued", {}, NOW)
    assert endpoint.active is False
    assert service.emit(1, "quote.issued", {}, NOW) is None


# -- rate limiting -----------------------------------------------------------

def test_login_limiter():
    limiter = LoginLimiter(max_failures=3)
    for minute in range(3):
        limiter.record_failure("a@x.com", NOW + timedelta(minutes=minute))
    with pytest.raises(AuthError):
        limiter.check("A@x.com", NOW + timedelta(minutes=5))
    limiter.check("a@x.com", NOW + timedelta(minutes=20))
    assert limiter.remaining("a@x.com", NOW + timedelta(minutes=20)) == 3


# -- planner and checks ------------------------------------------------------

def test_week_days_skip_weekend():
    assert [d.day for d in week_days(date(2026, 3, 5))] == [2, 3, 4, 5, 6]


def test_rota_table(desk, client, house, admin, inspector, other_inspector):
    started_inspection(desk, client, house, admin, inspector)
    table = SchedulePlanner(desk.db, desk.settings).as_table(date(2026, 3, 4))
    assert "Priya Shah" in table and "Tom Okafor" in table
    assert table.splitlines()[0].startswith("Inspector")


def test_report_checks(desk, live_inspection, inspector):
    desk.findings.add(live_inspection.id, inspector, "Hall", "damp", "minor", "Damp.", WEDNESDAY_10)
    report = desk.reports.create(live_inspection.id, inspector, WEDNESDAY_10).report
    codes = {w.code for w in ReportChecker(desk.db).check(report)}
    assert "short_descriptions" in codes
    assert "risk_stale" not in codes
