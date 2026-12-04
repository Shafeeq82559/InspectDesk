from datetime import datetime

import pytest

from inspectdesk import InspectDesk, Settings
from inspectdesk.models import Property, PropertyType, Role

# Monday 2 March 2026, 08:00. Tests pass "now" explicitly; the code never reads the system clock.
NOW = datetime(2026, 3, 2, 8, 0)
WEDNESDAY_10 = datetime(2026, 3, 4, 10, 0)
PASSWORD = "correct-horse-7"


@pytest.fixture(autouse=True)
def fast_password_hashing(monkeypatch):
    # Full-strength hashing makes the suite slow; strength is not under test here.
    monkeypatch.setattr("inspectdesk.auth.PBKDF2_ROUNDS", 1_000)


@pytest.fixture
def desk(tmp_path):
    d = InspectDesk.create(Settings(), storage_root=tmp_path / "storage", sleeper=lambda s: None)
    yield d
    d.close()


@pytest.fixture
def admin(desk):
    return desk.accounts.register("admin@inspectdesk.example", "Ann Admin", PASSWORD, Role.ADMIN, NOW)


@pytest.fixture
def inspector(desk):
    return desk.accounts.register("priya@inspectdesk.example", "Priya Shah", PASSWORD, Role.INSPECTOR, NOW)


@pytest.fixture
def other_inspector(desk):
    return desk.accounts.register("tom@inspectdesk.example", "Tom Okafor", PASSWORD, Role.INSPECTOR, NOW)


@pytest.fixture
def client(desk):
    return desk.accounts.register("sam@example.com", "Sam Example", PASSWORD, Role.CLIENT, NOW)


@pytest.fixture
def other_client(desk):
    return desk.accounts.register("lee@example.com", "Lee Other", PASSWORD, Role.CLIENT, NOW)


@pytest.fixture
def house(desk, client):
    return desk.db.properties.add(Property(None, client.id, "14 Orchard Lane, Bristol", "BS1 4DJ", PropertyType.RESIDENTIAL, 96, 1931))


@pytest.fixture
def warehouse(desk, client):
    return desk.db.properties.add(Property(None, client.id, "Unit 7, Dockside Park, Cardiff", "CF10 4AA", PropertyType.COMMERCIAL, 1240, 1987))


def started_inspection(desk, client, prop, admin, inspector, when=WEDNESDAY_10):
    """Request, assign to `inspector` and start an inspection."""
    inspection = desk.scheduling.request_inspection(client, prop.id, when, NOW)
    desk.scheduling.assign(inspection.id, admin, NOW, inspector_id=inspector.id)
    return desk.scheduling.start(inspection.id, inspector, when)


@pytest.fixture
def live_inspection(desk, client, house, admin, inspector):
    return started_inspection(desk, client, house, admin, inspector)
