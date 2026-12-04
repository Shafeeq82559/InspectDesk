"""Input validation helpers shared by the API and importers."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .errors import ValidationError

# UK postcode, simplified from the official pattern: outward code + inward code.
_POSTCODE = re.compile(r"^(GIR ?0AA|[A-PR-UWYZ][A-HK-Y]?\d[A-Z\d]? ?\d[ABD-HJLNP-UW-Z]{2})$", re.IGNORECASE)
_PHONE = re.compile(r"^\+?[\d\s()-]{7,20}$")
_SAFE_FILENAME = re.compile(r"^[\w\-. ]{1,120}$")

ADDRESS_ABBREVIATIONS = {
    "st": "Street",
    "rd": "Road",
    "ave": "Avenue",
    "ln": "Lane",
    "dr": "Drive",
    "ct": "Court",
    "pl": "Place",
    "sq": "Square",
    "cres": "Crescent",
    "gdns": "Gardens",
}

REQUIRED_REPORT_HEADINGS = ("summary", "findings")


@dataclass
class FieldProblem:
    field: str
    message: str


def normalise_postcode(value: str) -> str:
    compact = re.sub(r"\s+", "", value or "").upper()
    if not _POSTCODE.match(compact):
        raise ValidationError(f"'{value}' is not a valid postcode", field="postcode")
    return compact[:-3] + " " + compact[-3:]


def postcode_area(postcode: str) -> str:
    """The letters at the start of a postcode, e.g. 'SW' for 'SW1A 1AA'."""
    match = re.match(r"^[A-Z]+", normalise_postcode(postcode))
    return match.group(0) if match else ""


def normalise_address(value: str) -> str:
    parts = [p.strip() for p in (value or "").split(",") if p.strip()]
    if not parts:
        raise ValidationError("Address is required", field="address")
    out = []
    for part in parts:
        words = []
        for word in part.split():
            key = word.lower().rstrip(".")
            words.append(ADDRESS_ABBREVIATIONS.get(key, word[:1].upper() + word[1:]))
        out.append(" ".join(words))
    return ", ".join(out)


def check_phone(value: str) -> str:
    value = (value or "").strip()
    if not _PHONE.match(value) or sum(c.isdigit() for c in value) < 7:
        raise ValidationError(f"'{value}' is not a valid phone number", field="phone")
    return value


def check_filename(name: str) -> str:
    name = (name or "").strip()
    if not _SAFE_FILENAME.match(name) or name.startswith("."):
        raise ValidationError("File name contains characters that are not allowed", field="filename")
    return name


def check_floor_area(value) -> int:
    try:
        area = int(value)
    except (TypeError, ValueError):
        raise ValidationError("Floor area must be a whole number", field="floor_area_sqm")
    if area <= 0 or area > 200_000:
        raise ValidationError("Floor area must be between 1 and 200,000 m²", field="floor_area_sqm")
    return area


def check_year_built(value, current_year: int) -> int | None:
    if value in (None, ""):
        return None
    try:
        year = int(value)
    except (TypeError, ValueError):
        raise ValidationError("Year built must be a year", field="year_built")
    if year < 1000 or year > current_year:
        raise ValidationError(f"Year built must be between 1000 and {current_year}", field="year_built")
    return year


def report_content_problems(content: str) -> list[FieldProblem]:
    """Checks applied to manually edited report content before it is saved as a version."""
    problems: list[FieldProblem] = []
    headings = [line.lstrip("#").strip().lower() for line in content.splitlines() if line.startswith("#")]
    for required in REQUIRED_REPORT_HEADINGS:
        if not any(required in h for h in headings):
            problems.append(FieldProblem("content", f"Report must keep a heading containing '{required}'"))
    if "{{" in content or "{%" in content:
        problems.append(FieldProblem("content", "Report content must not contain template tags"))
    if len(content) > 500_000:
        problems.append(FieldProblem("content", "Report content is too long"))
    return problems


def collect(problems: list[FieldProblem]) -> None:
    if problems:
        raise ValidationError("; ".join(p.message for p in problems), fields=[p.field for p in problems])
