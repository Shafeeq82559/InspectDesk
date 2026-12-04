"""CSV export of findings (one row per finding)."""

from __future__ import annotations

import csv
import io

from ..findings import CATEGORIES
from ..models import Finding

COLUMNS = ["id", "room", "category", "category_label", "severity", "description", "photo_ref"]


def findings_to_csv(findings: list[Finding]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    for f in sorted(findings, key=lambda f: (f.room, -f.severity.rank, f.id or 0)):
        writer.writerow([f.id, f.room, f.category, CATEGORIES.get(f.category, f.category), f.severity.value, f.description, f.photo_ref or ""])
    return buffer.getvalue()
