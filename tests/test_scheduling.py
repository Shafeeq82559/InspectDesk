from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from conftest import NOW, WEDNESDAY_10, started_inspection
from inspectdesk.errors import ConflictError, NotFoundError, SchedulingError, ValidationError
from inspectdesk.models import InspectionStatus


def test_client_requests_inspection(desk, client, house):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW, notes="  Key under mat ")
    assert inspection.status == InspectionStatus.REQUESTED
    assert inspection.ends_at == WEDNESDAY_10 + timedelta(minutes=120)
    assert inspection.notes == "Key under mat"
    assert desk.audit.actions("inspection", inspection.id) == ["requested"]


def test_cannot_request_for_someone_elses_property(desk, other_client, house):
    with pytest.raises(NotFoundError):
        desk.scheduling.request_inspection(other_client, house.id, WEDNESDAY_10, NOW)


def test_inspector_cannot_request(desk, inspector, house):
    with pytest.raises(ValidationError):
        desk.scheduling.request_inspection(inspector, house.id, WEDNESDAY_10, NOW)


def test_must_be_in_the_future(desk, client, house):
    with pytest.raises(SchedulingError):
        desk.scheduling.request_inspection(client, house.id, NOW - timedelta(hours=1), NOW)


def test_no_weekend_bookings(desk, client, house):
    saturday = datetime(2026, 3, 7, 10, 0)
    with pytest.raises(SchedulingError, match="weekend"):
        desk.scheduling.request_inspection(client, house.id, saturday, NOW)


@pytest.mark.parametrize("hour", [6, 7])
def test_too_early(desk, client, house, hour):
    with pytest.raises(SchedulingError):
        desk.scheduling.request_inspection(client, house.id, datetime(2026, 3, 4, hour, 0), NOW)


def test_must_finish_by_end_of_day(desk, client, house):
    with pytest.raises(SchedulingError, match="finish"):
        desk.scheduling.request_inspection(client, house.id, datetime(2026, 3, 4, 17, 0), NOW)


def test_last_slot_of_day_allowed(desk, client, house):
    inspection = desk.scheduling.request_inspection(client, house.id, datetime(2026, 3, 4, 16, 0), NOW)
    assert inspection.ends_at.hour == 18


def test_assign_picks_least_busy_inspector(desk, client, house, admin, inspector, other_inspector):
    started_inspection(desk, client, house, admin, inspector, datetime(2026, 3, 4, 8, 0))
    inspection = desk.scheduling.request_inspection(client, house.id, datetime(2026, 3, 4, 12, 0), NOW)
    assigned = desk.scheduling.assign(inspection.id, admin, NOW)
    assert assigned.inspector_id == other_inspector.id
    assert assigned.status == InspectionStatus.SCHEDULED


def test_assign_tie_goes_to_first_name_alphabetically(desk, client, house, admin, inspector, other_inspector):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    assigned = desk.scheduling.assign(inspection.id, admin, NOW)
    assert assigned.inspector_id == inspector.id  # "Priya Shah" before "Tom Okafor"


def test_assign_skips_busy_inspector(desk, client, house, admin, inspector, other_inspector):
    started_inspection(desk, client, house, admin, inspector, WEDNESDAY_10)
    started_inspection(desk, client, house, admin, other_inspector, datetime(2026, 3, 4, 14, 0))
    overlapping = desk.scheduling.request_inspection(client, house.id, datetime(2026, 3, 4, 11, 0), NOW)
    assert desk.scheduling.assign(overlapping.id, admin, NOW).inspector_id == other_inspector.id


def test_daily_limit_of_four(desk, client, house, admin, inspector):
    for hour in (8, 10, 12, 14):
        inspection = desk.scheduling.request_inspection(client, house.id, datetime(2026, 3, 4, hour, 0), NOW)
        desk.scheduling.assign(inspection.id, admin, NOW, inspector_id=inspector.id)
    fifth = desk.scheduling.request_inspection(client, house.id, datetime(2026, 3, 4, 16, 0), NOW)
    with pytest.raises(SchedulingError):
        desk.scheduling.assign(fifth.id, admin, NOW, inspector_id=inspector.id)


def test_no_inspector_available(desk, client, house, admin):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    with pytest.raises(SchedulingError, match="No inspector"):
        desk.scheduling.assign(inspection.id, admin, NOW)


def test_assign_rejects_non_inspector(desk, client, house, admin):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    with pytest.raises(ValidationError):
        desk.scheduling.assign(inspection.id, admin, NOW, inspector_id=client.id)


def test_lifecycle(desk, client, house, admin, inspector):
    inspection = started_inspection(desk, client, house, admin, inspector)
    assert inspection.status == InspectionStatus.IN_PROGRESS
    done = desk.scheduling.complete(inspection.id, inspector, WEDNESDAY_10 + timedelta(hours=2))
    assert done.status == InspectionStatus.COMPLETED
    assert desk.audit.actions("inspection", inspection.id) == ["requested", "scheduled", "started", "completed"]


def test_only_assigned_inspector_can_start(desk, client, house, admin, inspector, other_inspector):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    desk.scheduling.assign(inspection.id, admin, NOW, inspector_id=inspector.id)
    with pytest.raises(ConflictError):
        desk.scheduling.start(inspection.id, other_inspector, WEDNESDAY_10)


def test_cannot_complete_before_start(desk, client, house, admin, inspector):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    with pytest.raises(ConflictError):
        desk.scheduling.complete(inspection.id, admin, NOW)


def test_client_cancels(desk, client, house):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    cancelled = desk.scheduling.cancel(inspection.id, client, NOW, "Sold the house")
    assert cancelled.status == InspectionStatus.CANCELLED
    assert cancelled.cancelled_at == NOW
    assert desk.audit.last_action("inspection", inspection.id).detail == "Sold the house"


def test_other_client_cannot_cancel(desk, client, other_client, house):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    with pytest.raises(NotFoundError):
        desk.scheduling.cancel(inspection.id, other_client, NOW)


def test_cannot_cancel_completed(desk, client, house, admin, inspector):
    inspection = started_inspection(desk, client, house, admin, inspector)
    desk.scheduling.complete(inspection.id, inspector, WEDNESDAY_10)
    with pytest.raises(ConflictError):
        desk.scheduling.cancel(inspection.id, client, NOW)


def test_reschedule(desk, client, house, admin, inspector):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    desk.scheduling.assign(inspection.id, admin, NOW, inspector_id=inspector.id)
    moved = desk.scheduling.reschedule(inspection.id, client, datetime(2026, 3, 5, 9, 0), NOW)
    assert moved.starts_at == datetime(2026, 3, 5, 9, 0)
    assert moved.ends_at == datetime(2026, 3, 5, 11, 0)


def test_reschedule_respects_rules(desk, client, house):
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    with pytest.raises(SchedulingError):
        desk.scheduling.reschedule(inspection.id, client, datetime(2026, 3, 8, 9, 0), NOW)


def test_free_slots(desk, inspector):
    slots = desk.scheduling.free_slots(date(2026, 3, 4))
    assert [s.starts_at.hour for s in slots] == [8, 10, 12, 14, 16]
    assert desk.scheduling.free_slots(date(2026, 3, 7)) == []


def test_day_sheet_hides_cancelled(desk, client, house, admin, inspector):
    keep = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    desk.scheduling.assign(keep.id, admin, NOW, inspector_id=inspector.id)
    drop = desk.scheduling.request_inspection(client, house.id, datetime(2026, 3, 4, 14, 0), NOW)
    desk.scheduling.assign(drop.id, admin, NOW, inspector_id=inspector.id)
    desk.scheduling.cancel(drop.id, admin, NOW)
    assert [i.id for i in desk.scheduling.day_sheet(inspector.id, date(2026, 3, 4))] == [keep.id]


def test_late_cancellation_less_than_24_hours_charges_fee(desk, client, house, admin):
    """Cancel less than 24 hours before start: 50% of residential base fee charged."""
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    # Cancel within 24 hours of the start
    cancel_time = datetime(2026, 3, 4, 6, 0)  # 4 hours before start
    cancelled = desk.scheduling.cancel(inspection.id, client, cancel_time, "Late cancel")
    assert cancelled.status == InspectionStatus.CANCELLED
    assert cancelled.cancellation_fee == Decimal("125.00")


def test_early_cancellation_24_hours_or_more_is_free(desk, client, house):
    """Cancel 24+ hours before start: no fee charged."""
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    # NOW is exactly 54 hours before WEDNESDAY_10, so more than 24 hours
    cancelled = desk.scheduling.cancel(inspection.id, client, NOW, "Early cancel")
    assert cancelled.status == InspectionStatus.CANCELLED
    assert cancelled.cancellation_fee == Decimal("0.00")


def test_cancellation_fee_boundary_24_hours_exact(desk, client, house):
    """Cancel exactly 24 hours before start: no fee (boundary is free)."""
    inspection = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    # Cancel exactly 24 hours before start
    cancel_time = datetime(2026, 3, 3, 10, 0)  # exactly 24 hours before WEDNESDAY_10
    cancelled = desk.scheduling.cancel(inspection.id, client, cancel_time, "Exact boundary")
    assert cancelled.status == InspectionStatus.CANCELLED
    assert cancelled.cancellation_fee == Decimal("0.00")
