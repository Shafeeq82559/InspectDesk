"""Schema migrations for SQLite files created by older releases.

Each migration has a number and a list of SQL statements. The applied
numbers are recorded in schema_migrations. Migrations must be idempotent
because SQLite cannot roll back some ALTER TABLE statements.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Migration:
    number: int
    name: str
    statements: tuple[str, ...]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "add finding photo reference", ("ALTER TABLE findings ADD COLUMN photo_ref TEXT",)),
    Migration(2, "add report summary", ("ALTER TABLE reports ADD COLUMN summary TEXT NOT NULL DEFAULT ''",)),
    Migration(
        3,
        "add cancellation fields",
        (
            "ALTER TABLE inspections ADD COLUMN cancelled_at TEXT",
            "ALTER TABLE inspections ADD COLUMN cancellation_fee TEXT NOT NULL DEFAULT '0.00'",
        ),
    ),
    Migration(4, "add version notes", ("ALTER TABLE report_versions ADD COLUMN note TEXT NOT NULL DEFAULT ''",)),
    Migration(
        5,
        "index versions by report",
        ("CREATE INDEX IF NOT EXISTS idx_versions_report ON report_versions(report_id, number)",),
    ),
)


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (number INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )


def applied(conn: sqlite3.Connection) -> set[int]:
    _ensure_table(conn)
    return {row[0] for row in conn.execute("SELECT number FROM schema_migrations")}


def _column_exists_error(exc: sqlite3.OperationalError) -> bool:
    message = str(exc).lower()
    return "duplicate column" in message or "already exists" in message


def migrate(conn: sqlite3.Connection, now: datetime, migrations: tuple[Migration, ...] = MIGRATIONS) -> list[int]:
    """Apply pending migrations in order and return the numbers applied."""
    done = applied(conn)
    ran: list[int] = []
    for migration in sorted(migrations, key=lambda m: m.number):
        if migration.number in done:
            continue
        for statement in migration.statements:
            try:
                conn.execute(statement)
            except sqlite3.OperationalError as exc:
                if not _column_exists_error(exc):
                    raise
        conn.execute(
            "INSERT INTO schema_migrations (number, name, applied_at) VALUES (?,?,?)",
            (migration.number, migration.name, now.isoformat(timespec="minutes")),
        )
        conn.commit()
        ran.append(migration.number)
    return ran


def current_version(conn: sqlite3.Connection) -> int:
    numbers = applied(conn)
    return max(numbers) if numbers else 0
