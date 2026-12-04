"""Text helpers used by templates, exporters and the summariser."""

from __future__ import annotations

import re
import unicodedata

_WORD = re.compile(r"\S+")
_SLUG_STRIP = re.compile(r"[^a-z0-9]+")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def normalise_space(text: str) -> str:
    return " ".join(text.split())


def word_count(text: str) -> int:
    return len(_WORD.findall(text))


def truncate_words(text: str, limit: int, ellipsis: str = "...") -> str:
    words = _WORD.findall(text)
    if len(words) <= limit:
        return text.strip()
    return " ".join(words[:limit]).rstrip(",;:") + ellipsis


def truncate_chars(text: str, limit: int, ellipsis: str = "...") -> str:
    if len(text) <= limit:
        return text
    cut = text[: max(0, limit - len(ellipsis))]
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    return cut + ellipsis


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return _SLUG_STRIP.sub("-", ascii_text.lower()).strip("-")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text.strip()) if s.strip()]


def title_case(text: str) -> str:
    small = {"a", "an", "and", "of", "the", "in", "on", "to", "for", "with"}
    words = text.split()
    out = []
    for i, word in enumerate(words):
        lower = word.lower()
        out.append(lower if i and lower in small else lower[:1].upper() + lower[1:])
    return " ".join(out)


def pluralise(count: int, singular: str, plural: str | None = None) -> str:
    word = singular if count == 1 else (plural or singular + "s")
    return f"{count} {word}"


def html_escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )


def markdown_escape(text: str) -> str:
    return re.sub(r"([\\`*_{}\[\]()#+\-!|])", r"\\\1", str(text))


def indent(text: str, spaces: int = 2) -> str:
    pad = " " * spaces
    return "\n".join(pad + line if line else line for line in text.splitlines())


def join_human(items: list[str], conjunction: str = "and") -> str:
    items = [str(i) for i in items if str(i)]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + f" {conjunction} " + items[-1]


def mask_email(email: str) -> str:
    if "@" not in email:
        return email
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        return "*" * len(local) + "@" + domain
    return local[0] + "*" * (len(local) - 2) + local[-1] + "@" + domain
