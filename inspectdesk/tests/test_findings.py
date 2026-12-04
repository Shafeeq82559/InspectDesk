import pytest

from conftest import NOW, WEDNESDAY_10
from inspectdesk.errors import ConflictError, PermissionDenied, ValidationError
from inspectdesk.findings import group_by_room, normalise_category, parse_severity, risk_band, risk_score, summarise
from inspectdesk.models import Finding, ReportStatus, Severity


def make(severity, room="Kitchen", category="damp", fid=1):
    return Finding(fid, 1, room, category, severity, "text")


def test_add_finding(desk, live_inspection, inspector):
    finding = desk.findings.add(live_inspection.id, inspector, " Kitchen ", "Electrical", "MAJOR", " No RCD ", WEDNESDAY_10)
    assert finding.room == "Kitchen"
    assert finding.category == "electrical"
    assert finding.severity == Severity.MAJOR
    assert finding.description == "No RCD"


def test_client_cannot_add_findings(desk, live_inspection, client):
    with pytest.raises(PermissionDenied):
        desk.findings.add(live_inspection.id, client, "Kitchen", "damp", "minor", "x", WEDNESDAY_10)


def test_findings_need_started_inspection(desk, client, house, inspector):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    with pytest.raises(ConflictError):
        desk.findings.add(inspection.id, inspector, "Kitchen", "damp", "minor", "x", WEDNESDAY_10)


@pytest.mark.parametrize("bad", ["", "  "])
def test_room_and_description_required(desk, live_inspection, inspector, bad):
    with pytest.raises(ValidationError):
        desk.findings.add(live_inspection.id, inspector, bad, "damp", "minor", "x", WEDNESDAY_10)
    with pytest.raises(ValidationError):
        desk.findings.add(live_inspection.id, inspector, "Hall", "damp", "minor", bad, WEDNESDAY_10)


def test_unknown_severity_and_category():
    with pytest.raises(ValidationError, match="Unknown severity"):
        parse_severity("terrible")
    with pytest.raises(ValidationError, match="Unknown category"):
        normalise_category("gardening")


def test_category_normalisation():
    assert normalise_category("Fire Safety") == "fire_safety"
    assert normalise_category("fire-safety") == "fire_safety"


def test_update_and_remove(desk, live_inspection, inspector):
    finding = desk.findings.add(live_inspection.id, inspector, "Kitchen", "damp", "minor", "Mould", WEDNESDAY_10)
    updated = desk.findings.update(finding.id, inspector, WEDNESDAY_10, severity="moderate", room="Utility")
    assert (updated.severity, updated.room) == (Severity.MODERATE, "Utility")
    desk.findings.remove(finding.id, inspector, WEDNESDAY_10)
    assert desk.findings.for_inspection(live_inspection.id) == []
    assert desk.audit.actions("finding", finding.id) == ["added", "updated", "removed"]


def test_risk_score_weights():
    assert risk_score([make(Severity.MINOR)]) == 1
    assert risk_score([make(Severity.MODERATE)]) == 3
    assert risk_score([make(Severity.MAJOR)]) == 7
    assert risk_score([make(Severity.MINOR), make(Severity.MAJOR), make(Severity.MAJOR)]) == 15


def test_risk_score_is_capped_at_100():
    assert risk_score([make(Severity.MAJOR)] * 20) == 100


@pytest.mark.parametrize("score, band", [(0, "low"), (24, "low"), (25, "medium"), (59, "medium"), (60, "high"), (100, "high")])
def test_risk_bands(score, band):
    assert risk_band(score) == band


def test_critical_finding_makes_report_urgent(desk, live_inspection, inspector):
    desk.findings.add(live_inspection.id, inspector, "Hall", "fire_safety", "minor", "Alarm battery low", WEDNESDAY_10)
    built = desk.reports.create(live_inspection.id, inspector, WEDNESDAY_10)
    assert built.report.status == ReportStatus.DRAFT
    desk.findings.add(live_inspection.id, inspector, "Hall", "fire_safety", "critical", "No smoke alarm on any floor", WEDNESDAY_10)
    assert desk.db.reports.get(built.report.id).status == ReportStatus.URGENT


def test_findings_locked_after_final(desk, live_inspection, inspector):
    desk.findings.add(live_inspection.id, inspector, "Hall", "damp", "minor", "Small damp patch", WEDNESDAY_10)
    built = desk.reports.create(live_inspection.id, inspector, WEDNESDAY_10)
    desk.reports.finalise(built.report.id, inspector, WEDNESDAY_10)
    with pytest.raises(ConflictError):
        desk.findings.add(live_inspection.id, inspector, "Hall", "damp", "minor", "Another", WEDNESDAY_10)


def test_summary_and_grouping():
    findings = [
        make(Severity.MINOR, "Kitchen", "damp", 1),
        make(Severity.MAJOR, "Kitchen", "electrical", 2),
        make(Severity.MODERATE, "Attic", "roof", 3),
    ]
    summary = summarise(findings)
    assert summary.total == 3
    assert summary.worst == Severity.MAJOR
    assert summary.by_severity == {"minor": 1, "moderate": 1, "major": 1, "critical": 0}
    assert summary.rooms == ["Attic", "Kitchen"]
    grouped = group_by_room(findings)
    assert list(grouped) == ["Attic", "Kitchen"]
    assert [f.id for f in grouped["Kitchen"]] == [2, 1]
