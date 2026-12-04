"""Standard inspection checklists.

Inspectors work through a checklist on site. Each item is ticked as
checked, not applicable, or needing a finding. The checklist is guidance:
it does not create findings by itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .errors import NotFoundError, ValidationError
from .models import PropertyType


class ItemState(str, Enum):
    OPEN = "open"
    CHECKED = "checked"
    NOT_APPLICABLE = "not_applicable"
    FINDING = "finding"


@dataclass(frozen=True)
class ChecklistItem:
    code: str
    area: str
    text: str
    category: str


COMMON_ITEMS = (
    ChecklistItem("EXT-01", "Exterior", "Roof covering, ridge and verges from ground level", "roof"),
    ChecklistItem("EXT-02", "Exterior", "Gutters and downpipes: fixings, leaks, blockages", "roof"),
    ChecklistItem("EXT-03", "Exterior", "Walls: cracking, pointing, render, damp-proof course", "structural"),
    ChecklistItem("EXT-04", "Exterior", "Windows and external doors: frames, glazing, seals", "windows"),
    ChecklistItem("EXT-05", "Exterior", "Drainage gullies and inspection chambers", "drainage"),
    ChecklistItem("INT-01", "Interior", "Ceilings and walls: cracks, staining, mould", "finishes"),
    ChecklistItem("INT-02", "Interior", "Floors: level, movement, signs of rot", "structural"),
    ChecklistItem("INT-03", "Interior", "Damp readings at the base of external walls", "damp"),
    ChecklistItem("SRV-01", "Services", "Consumer unit and RCD protection", "electrical"),
    ChecklistItem("SRV-02", "Services", "Visible wiring, sockets and switches", "electrical"),
    ChecklistItem("SRV-03", "Services", "Boiler, flue and heating controls", "heating"),
    ChecklistItem("SRV-04", "Services", "Water supply, stopcock and visible pipework", "plumbing"),
    ChecklistItem("SAF-01", "Safety", "Smoke and carbon monoxide alarms present and working", "fire_safety"),
)

RESIDENTIAL_ITEMS = (
    ChecklistItem("RES-01", "Interior", "Loft: insulation, ventilation, roof timbers", "roof"),
    ChecklistItem("RES-02", "Interior", "Stairs: balustrade height and gaps", "access"),
    ChecklistItem("RES-03", "Interior", "Kitchen and bathroom extract ventilation", "heating"),
)

COMMERCIAL_ITEMS = (
    ChecklistItem("COM-01", "Safety", "Fire doors: self-closers, gaps, signage", "fire_safety"),
    ChecklistItem("COM-02", "Safety", "Escape routes clear and emergency lighting present", "access"),
    ChecklistItem("COM-03", "Safety", "Asbestos register available and up to date", "asbestos"),
    ChecklistItem("COM-04", "Services", "Periodic electrical inspection (EICR) date", "electrical"),
    ChecklistItem("COM-05", "Exterior", "Loading areas, ramps and external stairs", "access"),
)


def items_for(property_type: PropertyType) -> tuple[ChecklistItem, ...]:
    extra = RESIDENTIAL_ITEMS if property_type == PropertyType.RESIDENTIAL else COMMERCIAL_ITEMS
    return COMMON_ITEMS + extra


@dataclass
class Checklist:
    inspection_id: int
    property_type: PropertyType
    states: dict[str, ItemState] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        for item in items_for(self.property_type):
            self.states.setdefault(item.code, ItemState.OPEN)

    def item(self, code: str) -> ChecklistItem:
        for item in items_for(self.property_type):
            if item.code == code:
                return item
        raise NotFoundError(f"checklist item {code} not found")

    def mark(self, code: str, state: ItemState | str, note: str = "") -> None:
        self.item(code)
        state = ItemState(state)
        if state == ItemState.NOT_APPLICABLE and not note.strip():
            raise ValidationError("Say why the item does not apply", field="note")
        self.states[code] = state
        if note.strip():
            self.notes[code] = note.strip()

    def progress(self) -> tuple[int, int]:
        done = sum(1 for s in self.states.values() if s != ItemState.OPEN)
        return done, len(self.states)

    def open_items(self) -> list[ChecklistItem]:
        return [self.item(code) for code, state in self.states.items() if state == ItemState.OPEN]

    def needing_findings(self) -> list[ChecklistItem]:
        return [self.item(code) for code, state in self.states.items() if state == ItemState.FINDING]

    def by_area(self) -> dict[str, list[tuple[ChecklistItem, ItemState]]]:
        grouped: dict[str, list[tuple[ChecklistItem, ItemState]]] = {}
        for item in items_for(self.property_type):
            grouped.setdefault(item.area, []).append((item, self.states[item.code]))
        return grouped

    def is_complete(self) -> bool:
        done, total = self.progress()
        return done == total


class ChecklistStore:
    """In-memory store keyed by inspection; checklists are session data on the tablet app."""

    def __init__(self):
        self._lists: dict[int, Checklist] = {}

    def open(self, inspection_id: int, property_type: PropertyType) -> Checklist:
        if inspection_id not in self._lists:
            self._lists[inspection_id] = Checklist(inspection_id, property_type)
        return self._lists[inspection_id]

    def get(self, inspection_id: int) -> Checklist:
        if inspection_id not in self._lists:
            raise NotFoundError(f"no checklist for inspection {inspection_id}")
        return self._lists[inspection_id]
