"""Load demo data into a SQLite file for local testing of the API.

    python scripts/seed_demo.py demo.db

Creates one admin, three inspectors, four clients with properties, a week of
inspections, findings and reports. All passwords are 'demo-password-1'.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from inspectdesk import InspectDesk, Settings  # noqa: E402
from inspectdesk.models import Property, PropertyType, Role  # noqa: E402

PASSWORD = "demo-password-1"
START = datetime(2026, 3, 2, 8, 0)  # a Monday

INSPECTORS = [("Priya Shah", "priya"), ("Tom Okafor", "tom"), ("Lena Novak", "lena")]
CLIENTS = [
    ("Sam Example", "sam", [("14 Orchard Lane, Bristol", "BS1 4DJ", PropertyType.RESIDENTIAL, 96, 1931)]),
    ("Northgate Lettings", "northgate", [
        ("2 Mill Road, Leeds", "LS1 5AB", PropertyType.RESIDENTIAL, 74, 1998),
        ("Flat 3, 40 Kings Court, Leeds", "LS2 7XY", PropertyType.RESIDENTIAL, 55, 2004),
    ]),
    ("Harbour Foods Ltd", "harbour", [("Unit 7, Dockside Park, Cardiff", "CF10 4AA", PropertyType.COMMERCIAL, 1240, 1987)]),
    ("Asha Rao", "asha", [("9 Station Street, Cambridge", "CB1 2JW", PropertyType.RESIDENTIAL, 120, None)]),
]

FINDINGS = [
    ("Kitchen", "electrical", "major", "Sockets near the sink have no RCD protection."),
    ("Bathroom", "damp", "moderate", "Condensation mould on the ceiling above the shower."),
    ("Loft", "roof", "minor", "Two slipped tiles visible from inside the loft."),
    ("Hallway", "fire_safety", "critical", "No working smoke alarm on any floor."),
    ("Front elevation", "structural", "moderate", "Stepped cracking above the bay window lintel."),
]


def main(path: str) -> None:
    settings = Settings(database_path=path)
    desk = InspectDesk.create(settings, storage_root=Path(path).with_suffix(".storage"))
    admin = desk.accounts.register("admin@inspectdesk.example", "Ann Admin", PASSWORD, Role.ADMIN, START)
    inspectors = [
        desk.accounts.register(f"{slug}@inspectdesk.example", name, PASSWORD, Role.INSPECTOR, START) for name, slug in INSPECTORS
    ]
    slot = START.replace(hour=9) + timedelta(days=1)
    made = 0
    for name, slug, properties in CLIENTS:
        client = desk.accounts.register(f"{slug}@example.com", name, PASSWORD, Role.CLIENT, START)
        for address, postcode, kind, area, year in properties:
            prop = desk.db.properties.add(Property(None, client.id, address, postcode, kind, area, year))
            inspection = desk.scheduling.request_inspection(client, prop.id, slot, START)
            inspection = desk.scheduling.assign(inspection.id, admin, START)
            inspector = desk.db.users.get(inspection.inspector_id)
            desk.scheduling.start(inspection.id, inspector, slot)
            for room, category, severity, text in FINDINGS[: 2 + made % 4]:
                desk.findings.add(inspection.id, inspector, room, category, severity, text, slot)
            desk.scheduling.complete(inspection.id, inspector, slot + timedelta(hours=2))
            desk.reports.create(inspection.id, inspector, slot + timedelta(hours=3))
            made += 1
            slot += timedelta(hours=2) if slot.hour < 14 else timedelta(days=1, hours=-(slot.hour - 9))
    print(f"Seeded {made} inspections for {len(CLIENTS)} clients and {len(inspectors)} inspectors into {path}")
    desk.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "demo.db")
