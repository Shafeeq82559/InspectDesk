"""Background jobs run by the nightly scheduler.

Jobs are registered by name and run with an explicit `now`. Each job returns
a short result dict that is written to the job log.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from .app import InspectDesk
from .models import EmailStatus, QuoteStatus

JOB_LOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS job_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ok INTEGER NOT NULL,
    result TEXT NOT NULL DEFAULT ''
);
"""

JobFunc = Callable[[InspectDesk, datetime], dict]


@dataclass
class JobRegistry:
    jobs: dict[str, JobFunc] = field(default_factory=dict)

    def register(self, name: str):
        def decorator(func: JobFunc) -> JobFunc:
            if name in self.jobs:
                raise ValueError(f"Job '{name}' is already registered")
            self.jobs[name] = func
            return func

        return decorator

    def names(self) -> list[str]:
        return sorted(self.jobs)


registry = JobRegistry()


@registry.register("expire_quotes")
def expire_quotes(desk: InspectDesk, now: datetime) -> dict:
    """Mark open quotes past their validity date as expired."""
    rows = desk.db.conn.execute("SELECT id FROM quotes WHERE status = ?", (QuoteStatus.OPEN.value,)).fetchall()
    expired = 0
    for (quote_id,) in rows:
        quote = desk.db.quotes.get(quote_id)
        if quote.valid_until < now:
            quote.status = QuoteStatus.EXPIRED
            desk.db.quotes.update(quote)
            expired += 1
    return {"expired": expired}


@registry.register("purge_sessions")
def purge_sessions(desk: InspectDesk, now: datetime) -> dict:
    """Delete sessions that expired more than a day ago."""
    cutoff = (now - timedelta(days=1)).isoformat(timespec="minutes")
    cur = desk.db.conn.execute("DELETE FROM sessions WHERE expires_at < ?", (cutoff,))
    desk.db.conn.commit()
    return {"purged": cur.rowcount}


@registry.register("retry_failed_emails")
def retry_failed_emails(desk: InspectDesk, now: datetime) -> dict:
    """Try failed emails from the last three days once more."""
    cutoff = now - timedelta(days=3)
    retried = sent = 0
    for email in desk.db.emails.all():
        if email.status != EmailStatus.FAILED or (email.created_at and email.created_at < cutoff):
            continue
        retried += 1
        result = desk.notifier.send(email.to, email.subject, email.body, now)
        if result.status == EmailStatus.SENT:
            email.status = EmailStatus.SENT
            email.sent_at = now
            desk.db.emails.update(email)
            sent += 1
    return {"retried": retried, "sent": sent}


@registry.register("lint_templates")
def lint_templates(desk: InspectDesk, now: datetime) -> dict:
    from .template_engine import lint_template

    problems = []
    for name in desk.templates.names():
        try:
            template = desk.templates.load(name)
        except Exception as exc:  # report broken templates rather than stopping the job
            problems.append(f"{name}: {exc}")
            continue
        problems.extend(str(issue) for issue in lint_template(template) if issue.level == "error")
    return {"templates": len(desk.templates.names()), "errors": problems}


class JobRunner:
    def __init__(self, desk: InspectDesk, jobs: JobRegistry = registry):
        self.desk = desk
        self.jobs = jobs
        desk.db.conn.executescript(JOB_LOG_SCHEMA)

    def run(self, name: str, now: datetime) -> dict:
        if name not in self.jobs.jobs:
            raise KeyError(f"Unknown job '{name}'")
        try:
            result = self.jobs.jobs[name](self.desk, now)
            ok = True
        except Exception as exc:  # job failures are logged, not raised
            result = {"error": str(exc)}
            ok = False
        self.desk.db.conn.execute(
            "INSERT INTO job_runs (job, started_at, ok, result) VALUES (?,?,?,?)",
            (name, now.isoformat(timespec="minutes"), int(ok), repr(result)),
        )
        self.desk.db.conn.commit()
        return result

    def run_nightly(self, now: datetime) -> dict[str, dict]:
        return {name: self.run(name, now) for name in self.jobs.names()}

    def history(self, name: str) -> list[tuple[str, bool]]:
        rows = self.desk.db.conn.execute("SELECT started_at, ok FROM job_runs WHERE job = ? ORDER BY id", (name,)).fetchall()
        return [(r[0], bool(r[1])) for r in rows]
