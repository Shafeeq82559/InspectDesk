"""Wires the database, services and adapters together."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .audit import AuditLog
from .auth import AccessPolicy, AccountService, SessionService
from .config import Settings
from .database import Database
from .findings import FindingService
from .llm_client import OfflineSummaryModel, TextModel
from .notifications import MemoryTransport, Notifier, Transport
from .pricing import PricingService
from .report_builder import ReportService
from .scheduling import SchedulingService
from .storage_client import LocalStorage, PhotoStore
from .template_store import TemplateStore


@dataclass
class InspectDesk:
    settings: Settings
    db: Database
    audit: AuditLog
    accounts: AccountService
    sessions: SessionService
    access: AccessPolicy
    scheduling: SchedulingService
    findings: FindingService
    reports: ReportService
    pricing: PricingService
    notifier: Notifier
    templates: TemplateStore
    storage: LocalStorage
    photos: PhotoStore
    transport: Transport
    model: TextModel

    @classmethod
    def create(
        cls,
        settings: Settings | None = None,
        *,
        transport: Transport | None = None,
        model: TextModel | None = None,
        storage_root: Path | None = None,
        sleeper=None,
    ) -> "InspectDesk":
        settings = settings or Settings()
        db = Database(settings.database_path)
        audit = AuditLog(db)
        templates = TemplateStore(settings.template_dir)
        transport = transport or MemoryTransport()
        model = model or OfflineSummaryModel()
        notifier = Notifier(db, settings, templates, transport, **({"sleeper": sleeper} if sleeper else {}))
        storage = LocalStorage(storage_root or settings.storage_root, settings.max_upload_bytes)
        return cls(
            settings=settings,
            db=db,
            audit=audit,
            accounts=AccountService(db, settings),
            sessions=SessionService(db, settings),
            access=AccessPolicy(db),
            scheduling=SchedulingService(db, settings, audit),
            findings=FindingService(db, audit),
            reports=ReportService(db, settings, templates, model, audit, notifier),
            pricing=PricingService(db, settings),
            notifier=notifier,
            templates=templates,
            storage=storage,
            photos=PhotoStore(storage),
            transport=transport,
            model=model,
        )

    def close(self) -> None:
        self.db.close()
