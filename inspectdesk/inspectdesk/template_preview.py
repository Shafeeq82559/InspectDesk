"""Sample data for previewing and linting report templates."""

from __future__ import annotations

from datetime import datetime

from .findings import CATEGORIES, group_by_room
from .glossary import build_glossary
from .models import Finding, Severity


def sample_findings() -> list[Finding]:
    when = datetime(2026, 3, 4, 11, 0)
    return [
        Finding(1, 1, "Kitchen", "electrical", Severity.CRITICAL, "Consumer unit has no RCD protection on socket circuits.", "photos/k1.jpg", when),
        Finding(2, 1, "Kitchen", "plumbing", Severity.MINOR, "Slow drip from the cold tap.", None, when),
        Finding(3, 1, "Rear bedroom", "damp", Severity.MAJOR, "Rising damp up to 900 mm on the external wall.", "photos/b2.jpg", when),
        Finding(4, 1, "Roof", "roof", Severity.MODERATE, "Lead flashing at the chimney has lifted.", None, when),
    ]


def sample_context() -> dict:
    findings = sample_findings()
    return {
        "report": {
            "reference": "IR-2026-000123",
            "status": "urgent",
            "urgent": True,
            "risk_score": 26,
            "risk_band": "medium",
            "summary": "Sample summary text for previewing the layout.",
            "generated_at": datetime(2026, 3, 5, 9, 30),
        },
        "property": {
            "address": "14 Orchard Lane, Bristol",
            "postcode": "BS1 4DJ",
            "type": "residential",
            "floor_area_sqm": 96,
            "year_built": 1931,
        },
        "client": {"name": "Sam Example", "email": "sam@example.com"},
        "inspector": {"name": "Priya Shah", "email": "priya@inspectdesk.example"},
        "inspection": {
            "date": datetime(2026, 3, 4, 10, 0),
            "starts_at": datetime(2026, 3, 4, 10, 0),
            "ends_at": datetime(2026, 3, 4, 12, 0),
            "notes": "Key with neighbour at number 12.",
        },
        "findings": findings,
        "rooms": group_by_room(findings),
        "counts": {"minor": 1, "moderate": 1, "major": 1, "critical": 1},
        "categories": CATEGORIES,
        "glossary": build_glossary(findings),
    }
