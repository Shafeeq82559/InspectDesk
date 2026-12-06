"""SQLite connection, schema and repositories.

Datetimes are stored as ISO strings, money as decimal strings. Each
repository maps one table to one model.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from decimal import Decimal
from typing import Iterable

from .errors import NotFoundError
from .models import (
    AuditEntry,
    Email,
    EmailStatus,
    Finding,
    Inspection,
    InspectionStatus,
    Property,
    PropertyType,
    Quote,
    QuoteStatus,
    Report,
    ReportStatus,
    ReportVersion,
    Role,
    Session,
    Severity,
    User,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    password_hash TEXT NOT NULL DEFAULT '',
    salt TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS properties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES users(id),
    address TEXT NOT NULL,
    postcode TEXT NOT NULL,
    property_type TEXT NOT NULL,
    floor_area_sqm INTEGER NOT NULL,
    year_built INTEGER
);
CREATE TABLE IF NOT EXISTS inspections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    property_id INTEGER NOT NULL REFERENCES properties(id),
    client_id INTEGER NOT NULL REFERENCES users(id),
    inspector_id INTEGER REFERENCES users(id),
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL,
    status TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT,
    cancelled_at TEXT,
    cancellation_fee TEXT NOT NULL DEFAULT '0.00'
);
CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_id INTEGER NOT NULL REFERENCES inspections(id),
    room TEXT NOT NULL,
    category TEXT NOT NULL,
    severity TEXT NOT NULL,
    description TEXT NOT NULL,
    photo_ref TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_id INTEGER NOT NULL UNIQUE REFERENCES inspections(id),
    status TEXT NOT NULL,
    current_version INTEGER NOT NULL DEFAULT 0,
    risk_score INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    created_at TEXT,
    finalised_at TEXT
);
CREATE TABLE IF NOT EXISTS report_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL REFERENCES reports(id),
    number INTEGER NOT NULL,
    content TEXT NOT NULL,
    created_by INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS quotes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL,
    property_id INTEGER NOT NULL,
    net TEXT NOT NULL,
    discount TEXT NOT NULL,
    vat TEXT NOT NULL,
    total TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    valid_until TEXT NOT NULL,
    status TEXT NOT NULL,
    accepted_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity TEXT NOT NULL,
    entity_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    user_id INTEGER,
    at TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT,
    sent_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_inspections_inspector ON inspections(inspector_id, starts_at);
CREATE INDEX IF NOT EXISTS idx_findings_inspection ON findings(inspection_id);
CREATE INDEX IF NOT EXISTS idx_versions_report ON report_versions(report_id, number);
"""


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="minutes") if value else None


class Database:
    def __init__(self, path: str = ":memory:"):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.users = UserRepository(self.conn)
        self.properties = PropertyRepository(self.conn)
        self.inspections = InspectionRepository(self.conn)
        self.findings = FindingRepository(self.conn)
        self.reports = ReportRepository(self.conn)
        self.versions = VersionRepository(self.conn)
        self.quotes = QuoteRepository(self.conn)
        self.sessions = SessionRepository(self.conn)
        self.audit = AuditRepository(self.conn)
        self.emails = EmailRepository(self.conn)

    def close(self) -> None:
        self.conn.close()

    def transaction(self):
        return self.conn


class _Repository:
    table = ""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def _one(self, sql: str, params: Iterable = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, tuple(params)).fetchone()

    def _all(self, sql: str, params: Iterable = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, tuple(params)).fetchall()

    def _require(self, row: sqlite3.Row | None, ident) -> sqlite3.Row:
        if row is None:
            raise NotFoundError(f"{self.table[:-1].replace('_', ' ')} {ident} not found")
        return row

    def count(self) -> int:
        return self._one(f"SELECT COUNT(*) FROM {self.table}")[0]


class UserRepository(_Repository):
    table = "users"

    def add(self, user: User) -> User:
        cur = self.conn.execute(
            "INSERT INTO users (email, name, role, password_hash, salt, active, created_at) VALUES (?,?,?,?,?,?,?)",
            (user.email.lower(), user.name, user.role.value, user.password_hash, user.salt, int(user.active), _iso(user.created_at)),
        )
        self.conn.commit()
        user.id = cur.lastrowid
        user.email = user.email.lower()
        return user

    def get(self, user_id: int) -> User:
        return self._from_row(self._require(self._one("SELECT * FROM users WHERE id = ?", (user_id,)), user_id))

    def by_email(self, email: str) -> User | None:
        row = self._one("SELECT * FROM users WHERE email = ?", (email.strip().lower(),))
        return self._from_row(row) if row else None

    def with_role(self, role: Role) -> list[User]:
        return [self._from_row(r) for r in self._all("SELECT * FROM users WHERE role = ? AND active = 1 ORDER BY name", (role.value,))]

    def set_active(self, user_id: int, active: bool) -> None:
        self.conn.execute("UPDATE users SET active = ? WHERE id = ?", (int(active), user_id))
        self.conn.commit()

    @staticmethod
    def _from_row(row: sqlite3.Row) -> User:
        return User(
            id=row["id"],
            email=row["email"],
            name=row["name"],
            role=Role(row["role"]),
            password_hash=row["password_hash"],
            salt=row["salt"],
            active=bool(row["active"]),
            created_at=_dt(row["created_at"]),
        )


class PropertyRepository(_Repository):
    table = "properties"

    def add(self, prop: Property) -> Property:
        cur = self.conn.execute(
            "INSERT INTO properties (client_id, address, postcode, property_type, floor_area_sqm, year_built) VALUES (?,?,?,?,?,?)",
            (prop.client_id, prop.address, prop.postcode, prop.property_type.value, prop.floor_area_sqm, prop.year_built),
        )
        self.conn.commit()
        prop.id = cur.lastrowid
        return prop

    def get(self, property_id: int) -> Property:
        row = self._require(self._one("SELECT * FROM properties WHERE id = ?", (property_id,)), property_id)
        return Property(
            id=row["id"],
            client_id=row["client_id"],
            address=row["address"],
            postcode=row["postcode"],
            property_type=PropertyType(row["property_type"]),
            floor_area_sqm=row["floor_area_sqm"],
            year_built=row["year_built"],
        )

    def for_client(self, client_id: int) -> list[Property]:
        return [self.get(r["id"]) for r in self._all("SELECT id FROM properties WHERE client_id = ? ORDER BY id", (client_id,))]


class InspectionRepository(_Repository):
    table = "inspections"

    def add(self, insp: Inspection) -> Inspection:
        cur = self.conn.execute(
            "INSERT INTO inspections (property_id, client_id, inspector_id, starts_at, ends_at, status, notes, created_at, cancelled_at, cancellation_fee)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                insp.property_id,
                insp.client_id,
                insp.inspector_id,
                _iso(insp.starts_at),
                _iso(insp.ends_at),
                insp.status.value,
                insp.notes,
                _iso(insp.created_at),
                _iso(insp.cancelled_at),
                str(insp.cancellation_fee),
            ),
        )
        self.conn.commit()
        insp.id = cur.lastrowid
        return insp

    def update(self, insp: Inspection) -> None:
        self.conn.execute(
            "UPDATE inspections SET inspector_id=?, starts_at=?, ends_at=?, status=?, notes=?, cancelled_at=?, cancellation_fee=? WHERE id=?",
            (
                insp.inspector_id,
                _iso(insp.starts_at),
                _iso(insp.ends_at),
                insp.status.value,
                insp.notes,
                _iso(insp.cancelled_at),
                str(insp.cancellation_fee),
                insp.id,
            ),
        )
        self.conn.commit()

    def get(self, inspection_id: int) -> Inspection:
        return self._from_row(self._require(self._one("SELECT * FROM inspections WHERE id = ?", (inspection_id,)), inspection_id))

    def for_inspector_on(self, inspector_id: int, day) -> list[Inspection]:
        rows = self._all(
            "SELECT * FROM inspections WHERE inspector_id = ? AND substr(starts_at, 1, 10) = ? ORDER BY starts_at",
            (inspector_id, day.isoformat()),
        )
        return [self._from_row(r) for r in rows]

    def for_client(self, client_id: int) -> list[Inspection]:
        return [self._from_row(r) for r in self._all("SELECT * FROM inspections WHERE client_id = ? ORDER BY starts_at", (client_id,))]

    def starting_on(self, day) -> list[Inspection]:
        rows = self._all("SELECT * FROM inspections WHERE substr(starts_at, 1, 10) = ? ORDER BY starts_at", (day.isoformat(),))
        return [self._from_row(r) for r in rows]

    def all(self) -> list[Inspection]:
        return [self._from_row(r) for r in self._all("SELECT * FROM inspections ORDER BY starts_at")]

    @staticmethod
    def _from_row(row: sqlite3.Row) -> Inspection:
        return Inspection(
            id=row["id"],
            property_id=row["property_id"],
            client_id=row["client_id"],
            inspector_id=row["inspector_id"],
            starts_at=_dt(row["starts_at"]),
            ends_at=_dt(row["ends_at"]),
            status=InspectionStatus(row["status"]),
            notes=row["notes"],
            created_at=_dt(row["created_at"]),
            cancelled_at=_dt(row["cancelled_at"]),
            cancellation_fee=Decimal(row["cancellation_fee"]),
        )


class FindingRepository(_Repository):
    table = "findings"

    def add(self, finding: Finding) -> Finding:
        cur = self.conn.execute(
            "INSERT INTO findings (inspection_id, room, category, severity, description, photo_ref, created_at) VALUES (?,?,?,?,?,?,?)",
            (
                finding.inspection_id,
                finding.room,
                finding.category,
                finding.severity.value,
                finding.description,
                finding.photo_ref,
                _iso(finding.created_at),
            ),
        )
        self.conn.commit()
        finding.id = cur.lastrowid
        return finding

    def update(self, finding: Finding) -> None:
        self.conn.execute(
            "UPDATE findings SET room=?, category=?, severity=?, description=?, photo_ref=? WHERE id=?",
            (finding.room, finding.category, finding.severity.value, finding.description, finding.photo_ref, finding.id),
        )
        self.conn.commit()

    def delete(self, finding_id: int) -> None:
        self.conn.execute("DELETE FROM findings WHERE id = ?", (finding_id,))
        self.conn.commit()

    def get(self, finding_id: int) -> Finding:
        return self._from_row(self._require(self._one("SELECT * FROM findings WHERE id = ?", (finding_id,)), finding_id))

    def for_inspection(self, inspection_id: int) -> list[Finding]:
        rows = self._all("SELECT * FROM findings WHERE inspection_id = ? ORDER BY id", (inspection_id,))
        return [self._from_row(r) for r in rows]

    @staticmethod
    def _from_row(row: sqlite3.Row) -> Finding:
        return Finding(
            id=row["id"],
            inspection_id=row["inspection_id"],
            room=row["room"],
            category=row["category"],
            severity=Severity(row["severity"]),
            description=row["description"],
            photo_ref=row["photo_ref"],
            created_at=_dt(row["created_at"]),
        )


class ReportRepository(_Repository):
    table = "reports"

    def add(self, report: Report) -> Report:
        cur = self.conn.execute(
            "INSERT INTO reports (inspection_id, status, current_version, risk_score, summary, created_at, finalised_at) VALUES (?,?,?,?,?,?,?)",
            (
                report.inspection_id,
                report.status.value,
                report.current_version,
                report.risk_score,
                report.summary,
                _iso(report.created_at),
                _iso(report.finalised_at),
            ),
        )
        self.conn.commit()
        report.id = cur.lastrowid
        return report

    def update(self, report: Report) -> None:
        self.conn.execute(
            "UPDATE reports SET status=?, current_version=?, risk_score=?, summary=?, finalised_at=? WHERE id=?",
            (report.status.value, report.current_version, report.risk_score, report.summary, _iso(report.finalised_at), report.id),
        )
        self.conn.commit()

    def get(self, report_id: int) -> Report:
        return self._from_row(self._require(self._one("SELECT * FROM reports WHERE id = ?", (report_id,)), report_id))

    def for_inspection(self, inspection_id: int) -> Report | None:
        row = self._one("SELECT * FROM reports WHERE inspection_id = ?", (inspection_id,))
        return self._from_row(row) if row else None

    def all(self) -> list[Report]:
        return [self._from_row(r) for r in self._all("SELECT * FROM reports ORDER BY id")]

    @staticmethod
    def _from_row(row: sqlite3.Row) -> Report:
        return Report(
            id=row["id"],
            inspection_id=row["inspection_id"],
            status=ReportStatus(row["status"]),
            current_version=row["current_version"],
            risk_score=row["risk_score"],
            summary=row["summary"],
            created_at=_dt(row["created_at"]),
            finalised_at=_dt(row["finalised_at"]),
        )


class VersionRepository(_Repository):
    table = "report_versions"

    def add(self, version: ReportVersion) -> ReportVersion:
        cur = self.conn.execute(
            "INSERT INTO report_versions (report_id, number, content, created_by, created_at, note) VALUES (?,?,?,?,?,?)",
            (version.report_id, version.number, version.content, version.created_by, _iso(version.created_at), version.note),
        )
        self.conn.commit()
        version.id = cur.lastrowid
        return version

    def highest_number(self, report_id: int) -> int:
        row = self._one("SELECT MAX(number) FROM report_versions WHERE report_id = ?", (report_id,))
        return row[0] or 0

    def get(self, report_id: int, number: int) -> ReportVersion:
        row = self._one("SELECT * FROM report_versions WHERE report_id = ? AND number = ?", (report_id, number))
        return self._from_row(self._require(row, f"{report_id}/v{number}"))

    def for_report(self, report_id: int) -> list[ReportVersion]:
        rows = self._all("SELECT * FROM report_versions WHERE report_id = ? ORDER BY number", (report_id,))
        return [self._from_row(r) for r in rows]

    @staticmethod
    def _from_row(row: sqlite3.Row) -> ReportVersion:
        return ReportVersion(
            id=row["id"],
            report_id=row["report_id"],
            number=row["number"],
            content=row["content"],
            created_by=row["created_by"],
            created_at=_dt(row["created_at"]),
            note=row["note"],
        )


class QuoteRepository(_Repository):
    table = "quotes"

    def add(self, quote: Quote) -> Quote:
        cur = self.conn.execute(
            "INSERT INTO quotes (client_id, property_id, net, discount, vat, total, issued_at, valid_until, status, accepted_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                quote.client_id,
                quote.property_id,
                str(quote.net),
                str(quote.discount),
                str(quote.vat),
                str(quote.total),
                _iso(quote.issued_at),
                _iso(quote.valid_until),
                quote.status.value,
                _iso(quote.accepted_at),
            ),
        )
        self.conn.commit()
        quote.id = cur.lastrowid
        return quote

    def update(self, quote: Quote) -> None:
        self.conn.execute(
            "UPDATE quotes SET status=?, accepted_at=? WHERE id=?",
            (quote.status.value, _iso(quote.accepted_at), quote.id),
        )
        self.conn.commit()

    def get(self, quote_id: int) -> Quote:
        row = self._require(self._one("SELECT * FROM quotes WHERE id = ?", (quote_id,)), quote_id)
        return Quote(
            id=row["id"],
            client_id=row["client_id"],
            property_id=row["property_id"],
            net=Decimal(row["net"]),
            discount=Decimal(row["discount"]),
            vat=Decimal(row["vat"]),
            total=Decimal(row["total"]),
            issued_at=_dt(row["issued_at"]),
            valid_until=_dt(row["valid_until"]),
            status=QuoteStatus(row["status"]),
            accepted_at=_dt(row["accepted_at"]),
        )


class SessionRepository(_Repository):
    table = "sessions"

    def add(self, session: Session) -> Session:
        self.conn.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
            (session.token, session.user_id, _iso(session.created_at), _iso(session.expires_at)),
        )
        self.conn.commit()
        return session

    def get(self, token: str) -> Session | None:
        row = self._one("SELECT * FROM sessions WHERE token = ?", (token,))
        if row is None:
            return None
        return Session(row["token"], row["user_id"], _dt(row["created_at"]), _dt(row["expires_at"]))

    def delete(self, token: str) -> None:
        self.conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        self.conn.commit()

    def delete_for_user(self, user_id: int) -> int:
        cur = self.conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        self.conn.commit()
        return cur.rowcount


class AuditRepository(_Repository):
    table = "audit_log"

    def add(self, entry: AuditEntry) -> AuditEntry:
        cur = self.conn.execute(
            "INSERT INTO audit_log (entity, entity_id, action, user_id, at, detail) VALUES (?,?,?,?,?,?)",
            (entry.entity, entry.entity_id, entry.action, entry.user_id, _iso(entry.at), entry.detail),
        )
        self.conn.commit()
        entry.id = cur.lastrowid
        return entry

    def for_entity(self, entity: str, entity_id: int) -> list[AuditEntry]:
        rows = self._all("SELECT * FROM audit_log WHERE entity = ? AND entity_id = ? ORDER BY id", (entity, entity_id))
        return [AuditEntry(r["id"], r["entity"], r["entity_id"], r["action"], r["user_id"], _dt(r["at"]), r["detail"]) for r in rows]


class EmailRepository(_Repository):
    table = "emails"

    def add(self, email: Email) -> Email:
        cur = self.conn.execute(
            "INSERT INTO emails (recipient, subject, body, status, attempts, last_error, created_at, sent_at) VALUES (?,?,?,?,?,?,?,?)",
            (email.to, email.subject, email.body, email.status.value, email.attempts, email.last_error, _iso(email.created_at), _iso(email.sent_at)),
        )
        self.conn.commit()
        email.id = cur.lastrowid
        return email

    def update(self, email: Email) -> None:
        self.conn.execute(
            "UPDATE emails SET status=?, attempts=?, last_error=?, sent_at=? WHERE id=?",
            (email.status.value, email.attempts, email.last_error, _iso(email.sent_at), email.id),
        )
        self.conn.commit()

    def all(self) -> list[Email]:
        rows = self._all("SELECT * FROM emails ORDER BY id")
        return [
            Email(
                id=r["id"],
                to=r["recipient"],
                subject=r["subject"],
                body=r["body"],
                status=EmailStatus(r["status"]),
                attempts=r["attempts"],
                last_error=r["last_error"],
                created_at=_dt(r["created_at"]),
                sent_at=_dt(r["sent_at"]),
            )
            for r in rows
        ]

    def to(self, recipient: str) -> list[Email]:
        return [e for e in self.all() if e.to == recipient]
