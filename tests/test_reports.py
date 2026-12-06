from datetime import datetime, timedelta

import pytest

from conftest import NOW, WEDNESDAY_10, started_inspection
from inspectdesk.errors import ConflictError, PermissionDenied, ReportLockedError
from inspectdesk.llm_client import FailingModel
from inspectdesk.models import ReportStatus

LATER = WEDNESDAY_10 + timedelta(hours=3)


@pytest.fixture
def with_findings(desk, live_inspection, inspector):
    desk.findings.add(live_inspection.id, inspector, "Kitchen", "electrical", "major", "Sockets near the sink have no RCD protection.", WEDNESDAY_10)
    desk.findings.add(live_inspection.id, inspector, "Bathroom", "damp", "moderate", "Condensation mould on the ceiling.", WEDNESDAY_10)
    desk.findings.add(live_inspection.id, inspector, "Loft", "roof", "minor", "Two slipped tiles visible from the loft.", WEDNESDAY_10)
    return live_inspection


def test_create_report(desk, with_findings, inspector):
    built = desk.reports.create(with_findings.id, inspector, LATER)
    report = built.report
    assert report.status == ReportStatus.DRAFT
    assert report.risk_score == 11
    assert report.current_version == 1
    assert built.version.number == 1
    content = built.version.content
    assert "# Building Inspection Report" in content
    assert "14 Orchard Lane, Bristol" in content
    assert "Priya Shah" in content
    assert "Sockets near the sink have no RCD protection." in content
    assert "Overall risk score:** 11 / 100 (low)" in content


def test_residential_template_has_contents_list(desk, with_findings, inspector):
    content = desk.reports.create(with_findings.id, inspector, LATER).version.content
    assert "[[TOC]]" not in content
    assert "1. [Summary](#summary)" in content
    assert "[Findings by room](#findings-by-room)" in content


def test_commercial_report_uses_commercial_template(desk, client, warehouse, admin, inspector):
    inspection = started_inspection(desk, client, warehouse, admin, inspector)
    desk.findings.add(inspection.id, inspector, "Loading bay", "fire_safety", "moderate", "Fire door wedged open.", WEDNESDAY_10)
    content = desk.reports.create(inspection.id, inspector, LATER).version.content
    assert "## Executive summary" in content
    assert "## Compliance items" in content
    assert "Fire safety findings: 1" in content


def test_summary_comes_from_model(desk, with_findings, inspector):
    report = desk.reports.create(with_findings.id, inspector, LATER).report
    assert report.summary.startswith("The inspection of the residential property at 14 Orchard Lane, Bristol recorded 3 findings.")
    prompt = desk.model.calls[-1]
    assert "<data>" in prompt and "Use at most 120 words." in prompt


def test_summary_fallback_when_model_fails(desk, with_findings, inspector):
    desk.reports.model = FailingModel()
    report = desk.reports.create(with_findings.id, inspector, LATER).report
    assert report.summary == "A written summary could not be generated. Please see the findings below."


def test_glossary_lists_terms_used(desk, with_findings, inspector):
    content = desk.reports.create(with_findings.id, inspector, LATER).version.content
    assert "## Glossary" in content
    assert "**RCD**" in content
    assert "**Condensation**" in content
    assert "Subsidence" not in content


def test_no_glossary_when_no_terms(desk, live_inspection, inspector):
    desk.findings.add(live_inspection.id, inspector, "Hall", "finishes", "minor", "Scuffed paintwork.", WEDNESDAY_10)
    content = desk.reports.create(live_inspection.id, inspector, LATER).version.content
    assert "## Glossary" not in content


def test_report_needs_started_inspection(desk, client, house, inspector):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    with pytest.raises(ConflictError):
        desk.reports.create(inspection.id, inspector, LATER)


def test_one_report_per_inspection(desk, with_findings, inspector):
    desk.reports.create(with_findings.id, inspector, LATER)
    with pytest.raises(ConflictError):
        desk.reports.create(with_findings.id, inspector, LATER)


def test_client_cannot_create_report(desk, with_findings, client):
    with pytest.raises(ConflictError):
        desk.reports.create(with_findings.id, client, LATER)


def test_versions_increment(desk, with_findings, inspector):
    report = desk.reports.create(with_findings.id, inspector, LATER).report
    desk.reports.edit(report.id, inspector, "# Report\n\n## Summary\n\nEdited.\n\n## Findings\n", LATER, "Tidy wording")
    built = desk.reports.regenerate(report.id, inspector, LATER)
    history = desk.reports.versions.history(report.id)
    assert [v.number for v in history] == [1, 2, 3]
    assert [v.note for v in history] == ["First draft", "Tidy wording", "Regenerated"]
    assert built.report.current_version == 3


def test_old_versions_are_kept(desk, with_findings, inspector):
    report = desk.reports.create(with_findings.id, inspector, LATER).report
    first = desk.reports.versions.get(report.id, 1).content
    desk.reports.edit(report.id, inspector, "replacement text", LATER)
    assert desk.reports.versions.get(report.id, 1).content == first
    assert desk.reports.content_for(report.id, inspector).content == "replacement text"


def test_finalise_locks_report(desk, with_findings, inspector):
    report = desk.reports.create(with_findings.id, inspector, LATER).report
    final = desk.reports.finalise(report.id, inspector, LATER)
    assert final.status == ReportStatus.FINAL
    assert final.finalised_at == LATER
    with pytest.raises(ReportLockedError):
        desk.reports.edit(report.id, inspector, "late change", LATER)
    with pytest.raises(ReportLockedError):
        desk.reports.regenerate(report.id, inspector, LATER)
    with pytest.raises(ReportLockedError):
        desk.reports.finalise(report.id, inspector, LATER)


def test_finalise_is_audited(desk, with_findings, inspector):
    report = desk.reports.create(with_findings.id, inspector, LATER).report
    desk.reports.finalise(report.id, inspector, LATER)
    assert desk.audit.actions("report", report.id) == ["created", "finalised"]
    entry = desk.audit.last_action("report", report.id)
    assert entry.user_id == inspector.id and entry.at == LATER


def test_client_emailed_when_final(desk, with_findings, inspector, client):
    report = desk.reports.create(with_findings.id, inspector, LATER).report
    desk.reports.finalise(report.id, inspector, LATER)
    [message] = desk.transport.to(client.email)
    assert message["subject"] == "Your inspection report for 14 Orchard Lane, Bristol is ready"
    assert f"https://reports.inspectdesk.example/reports/{report.id}" in message["body"]


def test_client_sees_only_own_reports(desk, with_findings, inspector, client, other_client):
    report = desk.reports.create(with_findings.id, inspector, LATER).report
    assert desk.reports.get_for(report.id, client).id == report.id
    with pytest.raises(PermissionDenied):
        desk.reports.get_for(report.id, other_client)
    assert desk.reports.visible_reports(other_client) == []


def test_client_cannot_edit(desk, with_findings, inspector, client):
    report = desk.reports.create(with_findings.id, inspector, LATER).report
    with pytest.raises(PermissionDenied):
        desk.reports.edit(report.id, client, "mine now", LATER)


def test_report_reference_format(desk, with_findings, inspector):
    built = desk.reports.create(with_findings.id, inspector, LATER)
    assert f"IR-2026-{built.report.id:06d}" in built.version.content


def test_inspection_date_is_long_format(desk, with_findings, inspector):
    content = desk.reports.create(with_findings.id, inspector, datetime(2026, 3, 4, 15, 0)).version.content
    assert "**Inspection date:** Wednesday 4 March 2026" in content


def test_version_numbers_are_per_report(desk, client, house, warehouse, admin, inspector):
    """Each report starts its version numbering at 1 independently of other reports."""
    inspection_house = started_inspection(desk, client, house, admin, inspector)
    desk.findings.add(inspection_house.id, inspector, "Kitchen", "electrical", "major", "Fault.", WEDNESDAY_10)
    report_house = desk.reports.create(inspection_house.id, inspector, LATER).report

    inspection_warehouse = started_inspection(desk, client, warehouse, admin, inspector, when=WEDNESDAY_10 + timedelta(days=1))
    desk.findings.add(inspection_warehouse.id, inspector, "Bay", "fire_safety", "moderate", "Fault.", WEDNESDAY_10 + timedelta(days=1))
    report_warehouse = desk.reports.create(inspection_warehouse.id, inspector, LATER).report

    assert report_house.current_version == 1
    assert report_warehouse.current_version == 1
    assert desk.reports.versions.get(report_house.id, 1).number == 1
    assert desk.reports.versions.get(report_warehouse.id, 1).number == 1


def test_second_version_starts_at_2_per_report(desk, client, house, warehouse, admin, inspector):
    """Editing each report increments only that report's version count."""
    inspection_house = started_inspection(desk, client, house, admin, inspector)
    desk.findings.add(inspection_house.id, inspector, "Kitchen", "electrical", "major", "Fault.", WEDNESDAY_10)
    report_house = desk.reports.create(inspection_house.id, inspector, LATER).report
    desk.reports.edit(report_house.id, inspector, "Edited house.", LATER, "update")

    inspection_warehouse = started_inspection(desk, client, warehouse, admin, inspector, when=WEDNESDAY_10 + timedelta(days=1))
    desk.findings.add(inspection_warehouse.id, inspector, "Bay", "fire_safety", "moderate", "Fault.", WEDNESDAY_10 + timedelta(days=1))
    report_warehouse = desk.reports.create(inspection_warehouse.id, inspector, LATER).report
    desk.reports.edit(report_warehouse.id, inspector, "Edited warehouse.", LATER, "update")

    house_versions = desk.reports.versions.history(report_house.id)
    assert [v.number for v in house_versions] == [1, 2]
    warehouse_versions = desk.reports.versions.history(report_warehouse.id)
    assert [v.number for v in warehouse_versions] == [1, 2]
    assert desk.reports.get_for(report_house.id, admin).current_version == 2
    assert desk.reports.get_for(report_warehouse.id, admin).current_version == 2


def test_version_number_is_exactly_next_integer_per_report(desk, with_findings, inspector):
    """Each new version number is exactly one greater than the highest for that report."""
    report = desk.reports.create(with_findings.id, inspector, LATER).report
    assert report.current_version == 1

    desk.reports.edit(report.id, inspector, "Second version content", LATER, "edit1")
    history = desk.reports.versions.history(report.id)
    assert history[1].number == 2

    desk.reports.edit(report.id, inspector, "Third version content", LATER, "edit2")
    history = desk.reports.versions.history(report.id)
    assert history[2].number == 3
