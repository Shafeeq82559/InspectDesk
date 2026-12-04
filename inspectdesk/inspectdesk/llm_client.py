"""Text-generation client used for report summaries.

Production deployments point this at a hosted model. For tests and offline
use, `OfflineSummaryModel` produces a deterministic summary from the prompt's
structured data without any network access.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Completion:
    text: str
    prompt_tokens: int
    completion_tokens: int
    model: str


class TextModel(Protocol):
    name: str

    def complete(self, prompt: str, max_tokens: int = 400) -> Completion: ...


def _rough_tokens(text: str) -> int:
    return max(1, len(text) // 4)


_DATA_BLOCK = re.compile(r"<data>\s*(\{.*?\})\s*</data>", re.DOTALL)


@dataclass
class OfflineSummaryModel:
    """Deterministic stand-in for a hosted model.

    It reads the JSON block between <data> tags that PromptBuilder puts in
    every summary prompt and writes a plain-English summary from it. The
    output length is not limited; callers are responsible for any word limit.
    """

    name: str = "offline-summary-1"
    calls: list[str] = field(default_factory=list)

    def complete(self, prompt: str, max_tokens: int = 400) -> Completion:
        self.calls.append(prompt)
        match = _DATA_BLOCK.search(prompt)
        data = json.loads(match.group(1)) if match else {}
        text = self._summarise(data)
        return Completion(text, _rough_tokens(prompt), _rough_tokens(text), self.name)

    def _summarise(self, data: dict) -> str:
        address = data.get("address", "the property")
        kind = data.get("property_type", "property")
        findings = data.get("findings", [])
        if not findings:
            return f"The inspection of the {kind} property at {address} found no defects. No action is needed at this time."
        parts = [f"The inspection of the {kind} property at {address} recorded {len(findings)} findings."]
        by_sev: dict[str, list[dict]] = {}
        for f in findings:
            by_sev.setdefault(f.get("severity", "minor"), []).append(f)
        for severity in ("critical", "major", "moderate", "minor"):
            items = by_sev.get(severity, [])
            if not items:
                continue
            rooms = sorted({i.get("room", "unknown room") for i in items})
            parts.append(
                f"There {'is' if len(items) == 1 else 'are'} {len(items)} {severity} "
                f"{'issue' if len(items) == 1 else 'issues'} affecting {', '.join(rooms)}."
            )
            for item in items:
                parts.append(f"In the {item.get('room', 'property')}, {item.get('description', '').rstrip('.')}.")
        if by_sev.get("critical"):
            parts.append("Critical issues should be made safe immediately and before the property is occupied or used.")
        elif by_sev.get("major"):
            parts.append("Major issues should be repaired by a qualified contractor within the next three months.")
        else:
            parts.append("The remaining items are routine maintenance and can be planned over the next year.")
        return " ".join(parts)


@dataclass
class FailingModel:
    """A model that always raises; used to test fallbacks."""

    name: str = "failing"
    error: str = "model unavailable"

    def complete(self, prompt: str, max_tokens: int = 400) -> Completion:
        raise RuntimeError(self.error)
