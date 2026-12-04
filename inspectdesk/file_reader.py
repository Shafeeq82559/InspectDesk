"""Import inspection notes from files.

Inspectors often record notes on a tablet and upload a CSV afterwards.
Expected columns: room, category, severity, note. An optional photo column
holds a storage key. Header names are matched case-insensitively and common
synonyms are accepted.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import datetime

from .errors import ImportFormatError, ValidationError
from .findings import FindingService, normalise_category, parse_severity
from .models import Finding, User

REQUIRED_COLUMNS = ("room", "category", "severity", "note")

COLUMN_SYNONYMS = {
    "room": {"room", "location", "area", "space"},
    "category": {"category", "type", "trade"},
    "severity": {"severity", "priority", "rating", "level"},
    "note": {"note", "notes", "description", "comment", "comments", "observation"},
    "photo": {"photo", "photo_ref", "image", "picture"},
}

MAX_ROWS = 500


@dataclass
class ImportResult:
    created: list[Finding] = field(default_factory=list)
    skipped: int = 0

    @property
    def count(self) -> int:
        return len(self.created)


def decode(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ImportFormatError("File is not valid text")


def map_columns(header: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for index, name in enumerate(header):
        key = name.strip().lower().replace(" ", "_")
        for column, synonyms in COLUMN_SYNONYMS.items():
            if key in synonyms and column not in mapping:
                mapping[column] = index
    missing = [c for c in REQUIRED_COLUMNS if c not in mapping]
    if missing:
        raise ImportFormatError(f"Missing column(s): {', '.join(missing)}", missing=missing)
    return mapping


def sniff_dialect(text: str) -> type[csv.Dialect] | csv.Dialect:
    sample = text[:2048]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        return csv.excel


def parse_rows(text: str) -> tuple[dict[str, int], list[list[str]]]:
    reader = csv.reader(io.StringIO(text), sniff_dialect(text))
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        raise ImportFormatError("File is empty")
    mapping = map_columns(rows[0])
    body = rows[1:]
    if len(body) > MAX_ROWS:
        raise ImportFormatError(f"File has {len(body)} rows; the limit is {MAX_ROWS}")
    return mapping, body


def import_findings_csv(content: bytes, inspection_id: int, actor: User, service: FindingService, now: datetime) -> ImportResult:
    mapping, body = parse_rows(decode(content))
    result = ImportResult()
    for row in body:
        def cell(column: str) -> str:
            index = mapping.get(column)
            return row[index].strip() if index is not None and index < len(row) else ""

        try:
            severity = parse_severity(cell("severity"))
            category = normalise_category(cell("category"))
        except ValidationError:
            result.skipped += 1
            continue
        finding = service.add(
            inspection_id,
            actor,
            room=cell("room"),
            category=category,
            severity=severity,
            description=cell("note"),
            now=now,
            photo_ref=cell("photo") or None,
        )
        result.created.append(finding)
    return result
