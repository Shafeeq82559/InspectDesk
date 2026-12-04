import json
from datetime import date, datetime

import pytest

from conftest import NOW, WEDNESDAY_10, started_inspection
from inspectdesk.checklists import Checklist, ChecklistStore, ItemState, items_for
from inspectdesk.client_portal import ClientPortal, greeting_for
from inspectdesk.data_requests import DataRequests
from inspectdesk.errors import ConflictError, NotFoundError, PermissionDenied, ValidationError
from inspectdesk.holidays import easter_sunday, england_and_wales, holiday_name, holidays_between, is_bank_holiday
from inspectdesk.models import PropertyType


@pytest.mark.parametrize("year, expected", [(2024, date(2024, 3, 31)), (2025, date(2025, 4, 20)), (2026, date(2026, 4, 5))])
def test_easter(year, expected):
    assert easter_sunday(year) == expected


def test_bank_holidays_2026():
    days = england_and_wales(2026)
    assert days[date(2026, 4, 3)] == "Good Friday"
    assert days[date(2026, 4, 6)] == "Easter Monday"
    assert days[date(2026, 5, 4)] == "Early May bank holiday"
    assert days[date(2026, 8, 31)] == "Summer bank holiday"
    assert days[date(2026, 12, 28)] == "Boxing Day"  # 26th is a Saturday
    assert len(days) == 8


def test_holiday_helpers():
    assert is_bank_holiday(date(2026, 12, 25))
    assert not is_bank_holiday(date(2026, 12, 24))
    assert holiday_name(date(2027, 1, 1)) == "New Year's Day"
    assert [d for d, _ in holidays_between(date(2026, 4, 1), date(2026, 4, 30))] == [date(2026, 4, 3), date(2026, 4, 6)]


def test_checklist_progress():
    checklist = Checklist(1, PropertyType.RESIDENTIAL)
    total = len(items_for(PropertyType.RESIDENTIAL))
    assert checklist.progress() == (0, total)
    checklist.mark("SRV-01", ItemState.FINDING)
    checklist.mark("RES-02", "not_applicable", "Bungalow, no stairs")
    assert checklist.progress() == (2, total)
    assert [i.code for i in checklist.needing_findings()] == ["SRV-01"]
    assert checklist.notes["RES-02"] == "Bungalow, no stairs"
    assert not checklist.is_complete()


def test_checklist_rules():
    checklist = Checklist(1, PropertyType.COMMERCIAL)
    with pytest.raises(ValidationError):
        checklist.mark("COM-03", "not_applicable")
    with pytest.raises(NotFoundError):
        checklist.mark("RES-01", "checked")
    assert "Safety" in checklist.by_area()


def test_checklist_store():
    store = ChecklistStore()
    first = store.open(3, PropertyType.RESIDENTIAL)
    assert store.open(3, PropertyType.RESIDENTIAL) is first
    with pytest.raises(NotFoundError):
        store.get(4)


def test_portal_home(desk, client, house, admin, inspector):
    upcoming = desk.scheduling.request_inspection(client, house.id, datetime(2026, 3, 10, 9, 0), NOW)
    desk.scheduling.assign(upcoming.id, admin, NOW, inspector_id=inspector.id)
    desk.pricing.quote(client, house.id, NOW)
    home = ClientPortal(desk.db, desk.settings.base_url).home(client, NOW)
    assert home.greeting == "Good morning, Sam"
    assert home.upcoming[0].detail == "Tuesday 10 March 2026 at 09:00 (Booked)"
    assert home.quotes[0].detail.startswith("£300.00 including VAT")
    assert home.reports == []


def test_portal_is_for_clients(desk, admin):
    with pytest.raises(PermissionDenied):
        ClientPortal(desk.db, "https://x").home(admin, NOW)


def test_greeting_times(client):
    assert greeting_for(client, datetime(2026, 3, 2, 19, 0)) == "Good evening, Sam"


def test_data_export(desk, client, house, admin):
    desk.pricing.quote(client, house.id, NOW)
    exported = json.loads(DataRequests(desk.db, desk.audit).export(client.id, client, NOW))
    assert exported["account"]["email"] == "sam@example.com"
    assert exported["properties"][0]["postcode"] == "BS1 4DJ"
    assert len(exported["quotes"]) == 1
    assert desk.audit.actions("user", client.id) == ["data_exported"]


def test_data_export_permissions(desk, client, other_client):
    with pytest.raises(PermissionDenied):
        DataRequests(desk.db, desk.audit).export(client.id, other_client, NOW)


def test_anonymise(desk, client, house, admin, inspector):
    requests = DataRequests(desk.db, desk.audit)
    inspection = started_inspection(desk, client, house, admin, inspector)
    with pytest.raises(ConflictError):
        requests.anonymise(client.id, admin, NOW)
    desk.scheduling.complete(inspection.id, inspector, WEDNESDAY_10)
    requests.anonymise(client.id, admin, NOW)
    user = desk.db.users.get(client.id)
    assert user.name == "Deleted client"
    assert not user.active
    assert desk.db.inspections.get(inspection.id).notes == ""
