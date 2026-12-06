"""Inspection requests, inspector assignment and the inspection lifecycle.

Lifecycle: requested -> scheduled -> in_progress -> completed
           requested/scheduled -> cancelled
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .audit import AuditLog
from .config import Settings
from .database import Database
from .errors import ConflictError, NotFoundError, SchedulingError, ValidationError
from .models import Inspection, InspectionStatus, Role, User
from .pricing import late_cancellation_fee
from .utils import dates

ALLOWED_TRANSITIONS = {
    InspectionStatus.REQUESTED: {InspectionStatus.SCHEDULED, InspectionStatus.CANCELLED},
    InspectionStatus.SCHEDULED: {InspectionStatus.IN_PROGRESS, InspectionStatus.CANCELLED},
    InspectionStatus.IN_PROGRESS: {InspectionStatus.COMPLETED},
    InspectionStatus.COMPLETED: set(),
    InspectionStatus.CANCELLED: set(),
}


@dataclass
class Slot:
    starts_at: datetime
    ends_at: datetime
    inspector_id: int
    inspector_name: str


class SchedulingService:
    def __init__(self, db: Database, settings: Settings, audit: AuditLog):
        self.db = db
        self.settings = settings
        self.audit = audit

    # -- requests ---------------------------------------------------------------
    def request_inspection(
        self,
        client: User,
        property_id: int,
        starts_at: datetime,
        now: datetime,
        notes: str = "",
        duration_minutes: int | None = None,
    ) -> Inspection:
        prop = self.db.properties.get(property_id)
        if client.role != Role.CLIENT and client.role != Role.ADMIN:
            raise ValidationError("Only clients or admins can request inspections")
        if client.role == Role.CLIENT and prop.client_id != client.id:
            raise NotFoundError(f"property {property_id} not found")
        starts_at = dates.parse_datetime(starts_at)
        minutes = duration_minutes or self.settings.default_inspection_minutes
        ends_at = starts_at + timedelta(minutes=minutes)
        self._check_slot_rules(starts_at, ends_at, now)
        inspection = Inspection(
            id=None,
            property_id=prop.id,
            client_id=prop.client_id,
            inspector_id=None,
            starts_at=starts_at,
            ends_at=ends_at,
            status=InspectionStatus.REQUESTED,
            notes=notes.strip(),
            created_at=now,
        )
        self.db.inspections.add(inspection)
        self.audit.record("inspection", inspection.id, "requested", client.id, now)
        return inspection

    def _check_slot_rules(self, starts_at: datetime, ends_at: datetime, now: datetime) -> None:
        if starts_at <= now:
            raise SchedulingError("Inspections must be booked in the future")
        if dates.is_weekend(starts_at.date()):
            raise SchedulingError("Inspections cannot be booked at weekends")
        if starts_at.hour < self.settings.working_day_start_hour:
            raise SchedulingError("Inspections start from %02d:00" % self.settings.working_day_start_hour)
        day_end = datetime.combine(starts_at.date(), datetime.min.time()) + timedelta(hours=self.settings.working_day_end_hour)
        if ends_at > day_end:
            raise SchedulingError("Inspections must finish by %02d:00" % self.settings.working_day_end_hour)

    # -- assignment -------------------------------------------------------------
    def inspectors(self) -> list[User]:
        return self.db.users.with_role(Role.INSPECTOR)

    def load_on(self, inspector_id: int, day: date) -> int:
        """Number of inspections booked for an inspector on a day."""
        return len(self.db.inspections.for_inspector_on(inspector_id, day))

    def is_free(self, inspector_id: int, starts_at: datetime, ends_at: datetime, ignore_id: int | None = None) -> bool:
        for other in self.db.inspections.for_inspector_on(inspector_id, starts_at.date()):
            if other.id == ignore_id or other.status == InspectionStatus.CANCELLED:
                continue
            if dates.overlaps(starts_at, ends_at, other.starts_at, other.ends_at):
                return False
        return True

    def choose_inspector(self, inspection: Inspection) -> User:
        """Pick the free inspector with the fewest inspections that day; ties go to the name first alphabetically."""
        candidates = []
        for inspector in self.inspectors():
            load = self.load_on(inspector.id, inspection.day)
            if load >= self.settings.max_inspections_per_day:
                continue
            if not self.is_free(inspector.id, inspection.starts_at, inspection.ends_at, ignore_id=inspection.id):
                continue
            candidates.append((load, inspector.name.lower(), inspector))
        if not candidates:
            raise SchedulingError("No inspector is available for this slot")
        candidates.sort(key=lambda c: (c[0], c[1]))
        return candidates[0][2]

    def assign(self, inspection_id: int, actor: User, now: datetime, inspector_id: int | None = None) -> Inspection:
        inspection = self.db.inspections.get(inspection_id)
        self._require_transition(inspection, InspectionStatus.SCHEDULED)
        if inspector_id is None:
            inspector = self.choose_inspector(inspection)
        else:
            inspector = self.db.users.get(inspector_id)
            if inspector.role != Role.INSPECTOR:
                raise ValidationError(f"User {inspector_id} is not an inspector")
            if self.load_on(inspector.id, inspection.day) >= self.settings.max_inspections_per_day:
                raise SchedulingError(f"{inspector.name} already has {self.settings.max_inspections_per_day} inspections that day")
            if not self.is_free(inspector.id, inspection.starts_at, inspection.ends_at, ignore_id=inspection.id):
                raise SchedulingError(f"{inspector.name} is busy at that time")
        inspection.inspector_id = inspector.id
        inspection.status = InspectionStatus.SCHEDULED
        self.db.inspections.update(inspection)
        self.audit.record("inspection", inspection.id, "scheduled", actor.id, now, f"inspector={inspector.id}")
        return inspection

    # -- lifecycle --------------------------------------------------------------
    def _require_transition(self, inspection: Inspection, target: InspectionStatus) -> None:
        if target not in ALLOWED_TRANSITIONS[inspection.status]:
            raise ConflictError(f"Cannot move inspection from {inspection.status.value} to {target.value}")

    def start(self, inspection_id: int, actor: User, now: datetime) -> Inspection:
        inspection = self.db.inspections.get(inspection_id)
        self._require_transition(inspection, InspectionStatus.IN_PROGRESS)
        if actor.role == Role.INSPECTOR and inspection.inspector_id != actor.id:
            raise ConflictError("Only the assigned inspector can start this inspection")
        inspection.status = InspectionStatus.IN_PROGRESS
        self.db.inspections.update(inspection)
        self.audit.record("inspection", inspection.id, "started", actor.id, now)
        return inspection

    def complete(self, inspection_id: int, actor: User, now: datetime) -> Inspection:
        inspection = self.db.inspections.get(inspection_id)
        self._require_transition(inspection, InspectionStatus.COMPLETED)
        inspection.status = InspectionStatus.COMPLETED
        self.db.inspections.update(inspection)
        self.audit.record("inspection", inspection.id, "completed", actor.id, now)
        return inspection

    def cancel(self, inspection_id: int, actor: User, now: datetime, reason: str = "") -> Inspection:
        inspection = self.db.inspections.get(inspection_id)
        if actor.role == Role.CLIENT and inspection.client_id != actor.id:
            raise NotFoundError(f"inspection {inspection_id} not found")
        self._require_transition(inspection, InspectionStatus.CANCELLED)
        inspection.status = InspectionStatus.CANCELLED
        inspection.cancelled_at = now
        if (inspection.starts_at - now) < timedelta(hours=24):
            inspection.cancellation_fee = late_cancellation_fee(self.settings)
        self.db.inspections.update(inspection)
        self.audit.record("inspection", inspection.id, "cancelled", actor.id, now, reason)
        return inspection

    def reschedule(self, inspection_id: int, actor: User, new_start: datetime, now: datetime) -> Inspection:
        inspection = self.db.inspections.get(inspection_id)
        if not inspection.is_active() or inspection.status == InspectionStatus.IN_PROGRESS:
            raise ConflictError("Only requested or scheduled inspections can be moved")
        new_start = dates.parse_datetime(new_start)
        duration = inspection.ends_at - inspection.starts_at
        new_end = new_start + duration
        self._check_slot_rules(new_start, new_end, now)
        if inspection.inspector_id is not None:
            moved_day = new_start.date() != inspection.day
            if moved_day and self.load_on(inspection.inspector_id, new_start.date()) >= self.settings.max_inspections_per_day:
                raise SchedulingError("The inspector is fully booked on the new day")
            if not self.is_free(inspection.inspector_id, new_start, new_end, ignore_id=inspection.id):
                raise SchedulingError("The inspector is busy at the new time")
        old = inspection.starts_at
        inspection.starts_at = new_start
        inspection.ends_at = new_end
        self.db.inspections.update(inspection)
        self.audit.record("inspection", inspection.id, "rescheduled", actor.id, now, f"from={old.isoformat()}")
        return inspection

    # -- views ------------------------------------------------------------------
    def free_slots(self, day: date) -> list[Slot]:
        slots: list[Slot] = []
        if dates.is_weekend(day):
            return slots
        grid = dates.working_slots(
            day,
            self.settings.working_day_start_hour,
            self.settings.working_day_end_hour,
            self.settings.default_inspection_minutes,
        )
        for inspector in self.inspectors():
            if self.load_on(inspector.id, day) >= self.settings.max_inspections_per_day:
                continue
            for start, end in grid:
                if self.is_free(inspector.id, start, end):
                    slots.append(Slot(start, end, inspector.id, inspector.name))
        return slots

    def day_sheet(self, inspector_id: int, day: date) -> list[Inspection]:
        return [i for i in self.db.inspections.for_inspector_on(inspector_id, day) if i.status != InspectionStatus.CANCELLED]
