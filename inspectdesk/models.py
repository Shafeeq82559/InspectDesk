"""Domain models.

Models are plain dataclasses. Repositories convert them to and from SQLite
rows; services never touch rows directly.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum


class Role(str, Enum):
    ADMIN = "admin"
    INSPECTOR = "inspector"
    CLIENT = "client"


class PropertyType(str, Enum):
    RESIDENTIAL = "residential"
    COMMERCIAL = "commercial"


class InspectionStatus(str, Enum):
    REQUESTED = "requested"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class Severity(str, Enum):
    MINOR = "minor"
    MODERATE = "moderate"
    MAJOR = "major"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return SEVERITY_ORDER.index(self)


SEVERITY_ORDER = [Severity.MINOR, Severity.MODERATE, Severity.MAJOR, Severity.CRITICAL]


class ReportStatus(str, Enum):
    DRAFT = "draft"
    URGENT = "urgent"
    FINAL = "final"


class QuoteStatus(str, Enum):
    OPEN = "open"
    ACCEPTED = "accepted"
    EXPIRED = "expired"


class EmailStatus(str, Enum):
    QUEUED = "queued"
    SENT = "sent"
    FAILED = "failed"


@dataclass
class User:
    id: int | None
    email: str
    name: str
    role: Role
    password_hash: str = ""
    salt: str = ""
    active: bool = True
    created_at: datetime | None = None

    def public(self) -> dict:
        return {"id": self.id, "email": self.email, "name": self.name, "role": self.role.value}


@dataclass
class Property:
    id: int | None
    client_id: int
    address: str
    postcode: str
    property_type: PropertyType
    floor_area_sqm: int
    year_built: int | None = None


@dataclass
class Inspection:
    id: int | None
    property_id: int
    client_id: int
    inspector_id: int | None
    starts_at: datetime
    ends_at: datetime
    status: InspectionStatus = InspectionStatus.REQUESTED
    notes: str = ""
    created_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancellation_fee: Decimal = Decimal("0.00")

    @property
    def day(self):
        return self.starts_at.date()

    def is_active(self) -> bool:
        return self.status not in (InspectionStatus.CANCELLED, InspectionStatus.COMPLETED)


@dataclass
class Finding:
    id: int | None
    inspection_id: int
    room: str
    category: str
    severity: Severity
    description: str
    photo_ref: str | None = None
    created_at: datetime | None = None


@dataclass
class Report:
    id: int | None
    inspection_id: int
    status: ReportStatus = ReportStatus.DRAFT
    current_version: int = 0
    risk_score: int = 0
    summary: str = ""
    created_at: datetime | None = None
    finalised_at: datetime | None = None

    @property
    def locked(self) -> bool:
        return self.status == ReportStatus.FINAL


@dataclass
class ReportVersion:
    id: int | None
    report_id: int
    number: int
    content: str
    created_by: int
    created_at: datetime
    note: str = ""


@dataclass
class Quote:
    id: int | None
    client_id: int
    property_id: int
    net: Decimal
    discount: Decimal
    vat: Decimal
    total: Decimal
    issued_at: datetime
    valid_until: datetime
    status: QuoteStatus = QuoteStatus.OPEN
    accepted_at: datetime | None = None

    def to_dict(self) -> dict:
        data = asdict(self)
        for key in ("net", "discount", "vat", "total"):
            data[key] = str(data[key])
        for key in ("issued_at", "valid_until", "accepted_at"):
            data[key] = data[key].isoformat() if data[key] else None
        data["status"] = self.status.value
        return data


@dataclass
class Session:
    token: str
    user_id: int
    created_at: datetime
    expires_at: datetime


@dataclass
class AuditEntry:
    id: int | None
    entity: str
    entity_id: int
    action: str
    user_id: int | None
    at: datetime
    detail: str = ""


@dataclass
class Email:
    id: int | None
    to: str
    subject: str
    body: str
    status: EmailStatus = EmailStatus.QUEUED
    attempts: int = 0
    last_error: str = ""
    created_at: datetime | None = None
    sent_at: datetime | None = None


@dataclass
class StoredFile:
    key: str
    size: int
    content_type: str
    uploaded_at: datetime
    metadata: dict = field(default_factory=dict)
