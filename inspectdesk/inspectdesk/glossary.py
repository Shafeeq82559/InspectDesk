"""Glossary of technical terms used in reports.

The report appendix lists only the terms that actually appear in the
findings, in alphabetical order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Finding

TERMS = {
    "rising damp": "Moisture drawn up through a wall from the ground because the damp-proof course is missing or has failed.",
    "penetrating damp": "Water entering a building through walls or roofs, usually from defects such as cracked render or blocked gutters.",
    "condensation": "Water forming on cold surfaces when warm, moist air cools; often a ventilation problem rather than a building defect.",
    "dpc": "Damp-proof course: a barrier near the base of a wall that stops moisture rising.",
    "subsidence": "Downward movement of the ground under a building, which can cause cracking.",
    "settlement": "Normal, usually historic, movement as a new building beds into the ground.",
    "lintel": "A beam over a door or window opening that carries the wall above.",
    "flashing": "A strip of metal or other material that seals joints between a roof and walls or chimneys.",
    "soffit": "The underside of the roof overhang at the eaves.",
    "fascia": "The board along the roof edge to which gutters are usually fixed.",
    "rcd": "Residual current device: a safety switch that cuts power when it detects a fault to earth.",
    "consumer unit": "The fuse board that distributes electricity to the circuits of a building.",
    "eicr": "Electrical Installation Condition Report: a periodic inspection of the fixed wiring.",
    "asbestos": "A fibrous mineral used in older building products; harmful if fibres are released and inhaled.",
    "acm": "Asbestos-containing material.",
    "efflorescence": "White salt deposits left on masonry as water evaporates.",
    "spalling": "Flaking or breaking away of the surface of brick, stone or concrete, often due to frost.",
    "wet rot": "Timber decay caused by fungi in persistently damp conditions.",
    "dry rot": "A serious form of timber decay that can spread through masonry to reach dry wood.",
    "cavity wall": "A wall made of two leaves of masonry with a gap between them.",
    "wall ties": "Metal ties connecting the two leaves of a cavity wall.",
    "fire door": "A door built and fitted to resist fire for a stated time, with self-closing hardware.",
    "compartmentation": "Division of a building into fire-resisting sections to slow the spread of fire.",
    "egress": "A route out of a building or room, especially in an emergency.",
    "gully": "A ground-level drain inlet that collects water from pipes or surfaces.",
    "trap": "A water-filled bend in a pipe that stops drain smells entering the building.",
}

_ALIASES = {
    "damp proof course": "dpc",
    "damp-proof course": "dpc",
    "residual current device": "rcd",
    "fuse board": "consumer unit",
    "fuseboard": "consumer unit",
    "asbestos-containing": "acm",
}


@dataclass
class GlossaryEntry:
    term: str
    definition: str


def _pattern(term: str) -> re.Pattern:
    return re.compile(r"\b" + re.escape(term) + r"\b", re.IGNORECASE)


def terms_in_text(text: str) -> set[str]:
    found = set()
    for term in TERMS:
        if _pattern(term).search(text):
            found.add(term)
    for alias, term in _ALIASES.items():
        if _pattern(alias).search(text):
            found.add(term)
    return found


def build_glossary(findings: list[Finding]) -> list[GlossaryEntry]:
    found: set[str] = set()
    for finding in findings:
        found |= terms_in_text(finding.description)
        found |= terms_in_text(finding.room)
    return [GlossaryEntry(_display(term), TERMS[term]) for term in sorted(found)]


def _display(term: str) -> str:
    return term.upper() if len(term) <= 4 and term.isalpha() and term not in {"trap"} else term[:1].upper() + term[1:]


def format_for_markdown(entries: list[GlossaryEntry]) -> str:
    if not entries:
        return ""
    return "\n".join(f"- **{e.term}**: {e.definition}" for e in entries)
