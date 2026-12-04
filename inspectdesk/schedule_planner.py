"""Weekly rota view and workload balancing for the scheduling team."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from .config import Settings
from .database import Database
from .geo import estimate_travel
from .models import InspectionStatus, Role
from .utils.dates import WEEKDAY_NAMES, is_weekend


@dataclass
class DayPlan:
    day: date
    inspection_ids: list[int] = field(default_factory=list)
    postcodes: list[str] = field(default_factory=list)
    travel_minutes: int = 0

    @property
    def count(self) -> int:
        return len(self.inspection_ids)


@dataclass
class InspectorWeek:
    inspector_id: int
    name: str
    days: dict[date, DayPlan]

    @property
    def total(self) -> int:
        return sum(d.count for d in self.days.values())

    def utilisation(self, per_day: int) -> float:
        capacity = per_day * len(self.days)
        return round(self.total / capacity, 3) if capacity else 0.0


@dataclass
class Move:
    inspection_id: int
    from_inspector: int
    to_inspector: int
    day: date


def week_days(start: date) -> list[date]:
    monday = start - timedelta(days=start.weekday())
    return [monday + timedelta(days=i) for i in range(7) if not is_weekend(monday + timedelta(days=i))]


class SchedulePlanner:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings

    def week(self, start: date) -> list[InspectorWeek]:
        days = week_days(start)
        rota = []
        for inspector in self.db.users.with_role(Role.INSPECTOR):
            plans = {d: DayPlan(d) for d in days}
            for d in days:
                for inspection in self.db.inspections.for_inspector_on(inspector.id, d):
                    if inspection.status == InspectionStatus.CANCELLED:
                        continue
                    plan = plans[d]
                    plan.inspection_ids.append(inspection.id)
                    plan.postcodes.append(self.db.properties.get(inspection.property_id).postcode)
                plans[d].travel_minutes = self._travel(plans[d].postcodes)
            rota.append(InspectorWeek(inspector.id, inspector.name, plans))
        return rota

    @staticmethod
    def _travel(postcodes: list[str]) -> int:
        total = 0
        for here, there in zip(postcodes, postcodes[1:]):
            estimate = estimate_travel(here, there)
            total += estimate.minutes if estimate else 0
        return total

    def overloaded_days(self, start: date, travel_limit: int = 150) -> list[tuple[str, date, str]]:
        problems = []
        for week in self.week(start):
            for day, plan in week.days.items():
                if plan.count > self.settings.max_inspections_per_day:
                    problems.append((week.name, day, f"{plan.count} inspections booked"))
                if plan.travel_minutes > travel_limit:
                    problems.append((week.name, day, f"about {plan.travel_minutes} minutes of driving"))
        return problems

    def suggest_moves(self, start: date) -> list[Move]:
        """Suggest moving inspections from the busiest inspector to the quietest on the same day."""
        rota = self.week(start)
        moves: list[Move] = []
        by_day: dict[date, list[InspectorWeek]] = defaultdict(list)
        for week in rota:
            for day in week.days:
                by_day[day].append(week)
        for day, weeks in by_day.items():
            ordered = sorted(weeks, key=lambda w: w.days[day].count)
            if len(ordered) < 2:
                continue
            quiet, busy = ordered[0], ordered[-1]
            gap = busy.days[day].count - quiet.days[day].count
            if gap >= 2 and busy.days[day].inspection_ids:
                moves.append(Move(busy.days[day].inspection_ids[-1], busy.inspector_id, quiet.inspector_id, day))
        return moves

    def as_table(self, start: date) -> str:
        days = week_days(start)
        header = "Inspector".ljust(20) + "".join(WEEKDAY_NAMES[d.weekday()][:3].rjust(6) for d in days) + "  Total"
        lines = [header, "-" * len(header)]
        for week in self.week(start):
            row = week.name[:19].ljust(20) + "".join(str(week.days[d].count).rjust(6) for d in days)
            lines.append(row + str(week.total).rjust(7))
        return "\n".join(lines)
