"""Identifier helpers: tokens, reference numbers, storage keys."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime


def new_token(nbytes: int = 24) -> str:
    return secrets.token_urlsafe(nbytes)


def report_reference(report_id: int, created_at: datetime) -> str:
    """Human-facing report reference, e.g. IR-2026-000042."""
    return f"IR-{created_at.year}-{report_id:06d}"


def quote_reference(quote_id: int, issued_at: datetime) -> str:
    return f"Q-{issued_at:%y%m}-{quote_id:05d}"


def storage_key(prefix: str, name: str, content: bytes) -> str:
    digest = hashlib.sha256(content).hexdigest()[:16]
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
    return f"{prefix.strip('/')}/{digest}/{safe}"


def checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
