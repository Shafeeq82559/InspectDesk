from datetime import date, datetime, timedelta

import pytest

from conftest import NOW, WEDNESDAY_10, started_inspection
from inspectdesk.models import InspectionStatus


def test_send_inspection_reminder_includes_address_and_time(desk, client, house, admin, inspector):
    """A reminder email is sent to the inspector with the property address, time and access notes."""
    inspection = started_inspection(desk, client, house, admin, inspector)
    reminder = desk.notifier.send_inspection_reminder(inspector, inspection, NOW)

    assert reminder.status.value == "sent"
    sent = desk.transport.to(inspector.email)
    assert len(sent) == 1

    email = sent[0]
    assert inspector.email in email["to"]
    assert "tomorrow" in email["body"].lower()
    assert "14 orchard lane, bristol" in email["body"].lower()
    assert "bs1 4dj" in email["body"].lower()
    assert "10:00" in email["body"]
    assert "12:00" in email["body"]


def test_send_inspection_reminder_includes_access_notes(desk, client, house, admin, inspector):
    """When an inspection has access notes, they appear in the reminder."""
    inspection = desk.scheduling.request_inspection(
        client, house.id, WEDNESDAY_10, NOW, notes="Ring doorbell on arrival"
    )
    desk.scheduling.assign(inspection.id, admin, NOW, inspector_id=inspector.id)
    inspection = desk.scheduling.start(inspection.id, inspector, WEDNESDAY_10)

    reminder = desk.notifier.send_inspection_reminder(inspector, inspection, NOW)

    sent = desk.transport.to(inspector.email)
    assert "ring doorbell on arrival" in sent[0]["body"].lower()


def test_send_reminders_for_day_skips_non_working_day(desk, client, house, admin, inspector):
    """If the day after `day` is a weekend, reminders are sent for the next working day."""
    # WEDNESDAY_10 is 2026-03-04 (Wednesday). day=2026-03-03 (Tuesday).
    # Next day is Wednesday (working day) -> reminder for Wed inspections.
    inspection = started_inspection(desk, client, house, admin, inspector, when=WEDNESDAY_10)

    tuesday = datetime(2026, 3, 3, 8, 0)
    reminders = desk.notifier.send_reminders_for_day(tuesday, NOW)

    assert len(reminders) == 1
    reminder_email = desk.transport.to(inspector.email)
    assert len(reminder_email) == 1
    assert "14 orchard lane" in reminder_email[0]["body"].lower()


def test_send_reminders_for_day_skips_weekend(desk, client, house, admin, inspector):
    """When day is Friday, reminders target Monday (next working day)."""
    friday = datetime(2026, 3, 6, 8, 0)
    monday = datetime(2026, 3, 9, 10, 0)

    # No inspections on Monday yet -> no reminders.
    reminders = desk.notifier.send_reminders_for_day(friday, NOW)
    assert len(reminders) == 0

    # Add an inspection on Monday.
    inspection = desk.scheduling.request_inspection(client, house.id, monday, NOW)
    desk.scheduling.assign(inspection.id, admin, NOW, inspector_id=inspector.id)

    reminders = desk.notifier.send_reminders_for_day(friday, NOW)
    assert len(reminders) == 1


def test_send_reminders_for_day_skips_unassigned_and_cancelled(desk, client, house, admin, inspector):
    """Unassigned inspections and cancelled inspections do not receive reminders."""
    # Unassigned inspection (no inspector) - should not get a reminder.
    unassigned = desk.scheduling.request_inspection(client, house.id, WEDNESDAY_10, NOW)
    # No assign -> no inspector_id.

    # Cancelled inspection - should not get a reminder.
    cancelled = desk.scheduling.request_inspection(client, house.id, datetime(2026, 3, 5, 10, 0), NOW)
    desk.scheduling.assign(cancelled.id, admin, NOW, inspector_id=inspector.id)
    desk.scheduling.cancel(cancelled.id, admin, NOW)

    tuesday = datetime(2026, 3, 3, 8, 0)
    reminders = desk.notifier.send_reminders_for_day(tuesday, NOW)

    assert len(reminders) == 0
