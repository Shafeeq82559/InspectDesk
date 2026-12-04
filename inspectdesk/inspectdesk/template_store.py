"""Find, load and cache report templates on disk.

Templates live in the template directory. A template is addressed by its
name without extension, e.g. "residential_report" or "partials/footer".
Several files can share a name prefix (for example an older revision kept
next to the current one); the loader picks the most recently modified match.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .errors import TemplateError
from .models import PropertyType
from .template_engine import Template

TEMPLATE_EXTENSIONS = (".md", ".html", ".txt")

REPORT_TEMPLATES = {
    PropertyType.RESIDENTIAL: "residential_report",
    PropertyType.COMMERCIAL: "commercial_report",
}

EMAIL_TEMPLATES = {
    "report_final": "emails/report_final",
    "urgent_finding": "emails/urgent_finding",
    "inspection_reminder": "emails/inspection_reminder",
    "quote": "emails/quote",
}


@dataclass
class _CacheEntry:
    path: Path
    mtime: float
    template: Template


class TemplateStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._cache: dict[str, _CacheEntry] = {}

    # -- discovery ------------------------------------------------------------
    def candidates(self, name: str) -> list[Path]:
        """All files whose name starts with the template name."""
        target = self.root / name
        folder = target.parent
        if not folder.is_dir():
            return []
        stem = target.name
        return sorted(
            p
            for p in folder.iterdir()
            if p.is_file() and p.name.startswith(stem) and p.suffix in TEMPLATE_EXTENSIONS
        )

    def find(self, name: str) -> Path:
        matches = self.candidates(name)
        if not matches:
            raise TemplateError(f"Template '{name}' not found under {self.root.name}/")
        # Newest file wins; files saved in the same second fall back to name order.
        return max(matches, key=lambda p: (int(p.stat().st_mtime), p.name))

    def names(self) -> list[str]:
        found = set()
        for path in self.root.rglob("*"):
            if path.is_file() and path.suffix in TEMPLATE_EXTENSIONS:
                rel = path.relative_to(self.root).as_posix()
                found.add(rel.split(".", 1)[0])
        return sorted(found)

    # -- loading --------------------------------------------------------------
    def load(self, name: str) -> Template:
        path = self.find(name)
        mtime = path.stat().st_mtime
        cached = self._cache.get(name)
        if cached and cached.path == path and cached.mtime == mtime:
            return cached.template
        source = path.read_text(encoding="utf-8")
        template = Template(source, name=name, loader=self)
        self._cache[name] = _CacheEntry(path, mtime, template)
        return template

    def clear_cache(self) -> None:
        self._cache.clear()

    def report_template(self, property_type: PropertyType) -> Template:
        try:
            name = REPORT_TEMPLATES[property_type]
        except KeyError:
            raise TemplateError(f"No report template for property type {property_type}")
        return self.load(name)

    def email_template(self, key: str) -> Template:
        if key not in EMAIL_TEMPLATES:
            raise TemplateError(f"Unknown email template '{key}'")
        return self.load(EMAIL_TEMPLATES[key])
