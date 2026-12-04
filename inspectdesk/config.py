"""Application settings.

Settings are plain dataclass fields with defaults that match the BRD. Tests
and scripts build a Settings object directly; the server reads overrides from
environment variables prefixed with INSPECTDESK_.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from datetime import date
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_TEMPLATE_DIR = PACKAGE_DIR / "templates"


@dataclass
class Settings:
    database_path: str = ":memory:"
    template_dir: Path = DEFAULT_TEMPLATE_DIR
    storage_root: Path = Path("storage")
    base_url: str = "https://reports.inspectdesk.example"
    secret_key: str = "dev-secret-change-me"

    # Scheduling
    max_inspections_per_day: int = 4
    working_day_start_hour: int = 8
    working_day_end_hour: int = 18
    default_inspection_minutes: int = 120
    public_holidays: tuple[date, ...] = field(default_factory=tuple)

    # Pricing
    residential_base_fee: str = "250.00"
    commercial_base_fee: str = "600.00"
    commercial_included_sqm: int = 500
    commercial_fee_per_extra_sqm: str = "0.15"
    vat_rate: str = "0.20"
    quote_validity_days: int = 30

    # Sessions and accounts
    session_hours: int = 8
    min_password_length: int = 10

    # Reports
    summary_word_limit: int = 120
    glossary_enabled: bool = True

    # Storage
    max_upload_bytes: int = 10 * 1024 * 1024

    # Email
    email_sender: str = "reports@inspectdesk.example"
    email_max_attempts: int = 3
    email_backoff_seconds: float = 2.0

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "Settings":
        """Build settings, overriding simple fields from INSPECTDESK_* variables."""
        environ = dict(os.environ if environ is None else environ)
        settings = cls()
        for f in fields(cls):
            key = "INSPECTDESK_" + f.name.upper()
            if key not in environ:
                continue
            raw = environ[key]
            current = getattr(settings, f.name)
            if isinstance(current, bool):
                value: object = raw.strip().lower() in {"1", "true", "yes", "on"}
            elif isinstance(current, int):
                value = int(raw)
            elif isinstance(current, float):
                value = float(raw)
            elif isinstance(current, Path):
                value = Path(raw)
            elif isinstance(current, tuple):
                value = tuple(date.fromisoformat(part.strip()) for part in raw.split(",") if part.strip())
            else:
                value = raw
            setattr(settings, f.name, value)
        return settings

    def is_public_holiday(self, day: date) -> bool:
        return day in set(self.public_holidays)
