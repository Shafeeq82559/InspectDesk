"""Search across findings and reports for the back office.

The search is a simple in-process index rebuilt on demand; data volumes are
small (a few thousand findings a year).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from .database import Database
from .models import Finding, Severity

_TOKEN = re.compile(r"[a-z0-9]+")
STOP_WORDS = {"the", "a", "an", "of", "in", "on", "and", "or", "to", "is", "at", "with", "for", "by", "from"}


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in STOP_WORDS]


@dataclass
class SearchHit:
    finding: Finding
    score: float
    matched: list[str]


@dataclass
class SearchFilters:
    severities: set[Severity] = field(default_factory=set)
    categories: set[str] = field(default_factory=set)
    from_day: date | None = None
    to_day: date | None = None
    inspector_id: int | None = None


class FindingIndex:
    def __init__(self, db: Database):
        self.db = db
        self.postings: dict[str, dict[int, int]] = defaultdict(dict)
        self.findings: dict[int, Finding] = {}
        self.inspection_day: dict[int, date] = {}
        self.inspection_inspector: dict[int, int | None] = {}

    def rebuild(self) -> int:
        self.postings.clear()
        self.findings.clear()
        for inspection in self.db.inspections.all():
            self.inspection_day[inspection.id] = inspection.starts_at.date()
            self.inspection_inspector[inspection.id] = inspection.inspector_id
            for finding in self.db.findings.for_inspection(inspection.id):
                self.add(finding)
        return len(self.findings)

    def add(self, finding: Finding) -> None:
        self.findings[finding.id] = finding
        for token in tokens(f"{finding.room} {finding.category} {finding.description}"):
            self.postings[token][finding.id] = self.postings[token].get(finding.id, 0) + 1

    def _passes(self, finding: Finding, filters: SearchFilters) -> bool:
        if filters.severities and finding.severity not in filters.severities:
            return False
        if filters.categories and finding.category not in filters.categories:
            return False
        day = self.inspection_day.get(finding.inspection_id)
        if filters.from_day and (day is None or day < filters.from_day):
            return False
        if filters.to_day and (day is None or day > filters.to_day):
            return False
        if filters.inspector_id is not None and self.inspection_inspector.get(finding.inspection_id) != filters.inspector_id:
            return False
        return True

    def search(self, query: str, filters: SearchFilters | None = None, limit: int = 50) -> list[SearchHit]:
        filters = filters or SearchFilters()
        terms = tokens(query)
        scores: dict[int, float] = defaultdict(float)
        matched: dict[int, list[str]] = defaultdict(list)
        if not terms:
            candidates = {fid: 0.0 for fid in self.findings}
        else:
            for term in terms:
                postings = self._postings_for(term)
                for fid, count in postings.items():
                    scores[fid] += count / (1 + len(postings) / max(1, len(self.findings)))
                    if term not in matched[fid]:
                        matched[fid].append(term)
            candidates = {fid: score for fid, score in scores.items() if len(matched[fid]) == len(terms)}
        hits = [
            SearchHit(self.findings[fid], round(score + self.findings[fid].severity.rank * 0.01, 4), matched.get(fid, []))
            for fid, score in candidates.items()
            if self._passes(self.findings[fid], filters)
        ]
        hits.sort(key=lambda h: (-h.score, -h.finding.severity.rank, h.finding.id))
        return hits[:limit]

    def _postings_for(self, term: str) -> dict[int, int]:
        if term in self.postings:
            return self.postings[term]
        # Prefix match so "electr" finds "electrical".
        merged: dict[int, int] = {}
        for token, postings in self.postings.items():
            if token.startswith(term):
                for fid, count in postings.items():
                    merged[fid] = merged.get(fid, 0) + count
        return merged

    def suggest(self, prefix: str, limit: int = 8) -> list[str]:
        prefix = prefix.lower()
        ranked = sorted(
            ((token, sum(p.values())) for token, p in self.postings.items() if token.startswith(prefix)),
            key=lambda item: (-item[1], item[0]),
        )
        return [token for token, _ in ranked[:limit]]
