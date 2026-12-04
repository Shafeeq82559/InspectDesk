from datetime import date, datetime, timedelta

import pytest

from conftest import NOW, WEDNESDAY_10, started_inspection
from inspectdesk.errors import ValidationError
from inspectdesk.photo_tools import check_evidence_photo, inspect_image, jpeg_header, png_header
from inspectdesk.sla import SlaTracker, add_working_days, is_working_day, working_days_between


def test_png_dimensions():
    info = inspect_image(png_header(800, 600))
    assert (info.format, info.width, info.height, info.orientation) == ("png", 800, 600, "landscape")
    assert info.megapixels == 0.48


def test_jpeg_dimensions():
    info = inspect_image(jpeg_header(1200, 1600))
    assert (info.format, info.width, info.height, info.orientation) == ("jpeg", 1200, 1600, "portrait")


def test_unreadable_image():
    assert inspect_image(b"not an image") is None
    with pytest.raises(ValidationError, match="readable"):
        check_evidence_photo(b"not an image")


def test_photo_size_limits():
    assert check_evidence_photo(png_header(640, 480)).width == 640
    with pytest.raises(ValidationError, match="at least"):
        check_evidence_photo(png_header(200, 900))
    with pytest.raises(ValidationError, match="too large"):
        check_evidence_photo(png_header(13000, 900))


def test_working_days():
    assert is_working_day(date(2026, 3, 4))
    assert not is_working_day(date(2026, 3, 7))
    assert not is_working_day(date(2026, 4, 3))  # Good Friday
    assert add_working_days(date(2026, 4, 1), 2) == date(2026, 4, 7)  # skips Good Friday, weekend, Easter Monday
    assert working_days_between(date(2026, 3, 2), date(2026, 3, 9)) == 5


def test_sla_due_and_met(desk, client, house, admin, inspector):
    inspection = started_inspection(desk, client, house, admin, inspector)
    tracker = SlaTracker(desk.db)
    assert tracker.due_at(inspection.id) == datetime(2026, 3, 9, 17, 30)
    assert tracker.status(inspection.id, WEDNESDAY_10).state == "open"
    report = desk.reports.create(inspection.id, inspector, WEDNESDAY_10).report
    desk.reports.finalise(report.id, inspector, datetime(2026, 3, 6, 12, 0))
    assert tracker.status(inspection.id, datetime(2026, 3, 6, 12, 0)).state == "met"


def test_sla_missed_and_at_risk(desk, client, house, admin, inspector):
    inspection = started_inspection(desk, client, house, admin, inspector)
    tracker = SlaTracker(desk.db)
    late = tracker.status(inspection.id, datetime(2026, 3, 11, 9, 0))
    assert (late.state, late.working_days_late) == ("missed", 2)
    assert [s.inspection_id for s in tracker.at_risk(datetime(2026, 3, 9, 9, 0))] == [inspection.id]
    assert tracker.at_risk(datetime(2026, 3, 5, 9, 0)) == []


def test_commercial_target_is_five_days(desk, client, warehouse, admin, inspector):
    inspection = started_inspection(desk, client, warehouse, admin, inspector)
    assert SlaTracker(desk.db).due_at(inspection.id) == datetime(2026, 3, 11, 17, 30)
