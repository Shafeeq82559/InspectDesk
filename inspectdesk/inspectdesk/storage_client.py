"""File storage for photos and exported reports.

`LocalStorage` writes under a root folder and mimics the object-store API
used in production (put/get/delete/list by key). Keys use forward slashes.
"""

from __future__ import annotations

import json
import mimetypes
from datetime import datetime
from pathlib import Path

from .errors import NotFoundError, StorageError, ValidationError
from .models import StoredFile
from .utils.ids import storage_key

ALLOWED_PHOTO_TYPES = {"image/jpeg", "image/png", "image/heic", "image/webp"}
ALLOWED_DOCUMENT_TYPES = {"text/html", "text/markdown", "text/csv", "application/pdf", "text/plain"}


class LocalStorage:
    def __init__(self, root: Path, max_bytes: int):
        self.root = Path(root)
        self.max_bytes = max_bytes
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        if not key or key.startswith("/") or ".." in key.split("/"):
            raise ValidationError(f"Invalid storage key '{key}'")
        return self.root.joinpath(*key.split("/"))

    def _meta_path(self, key: str) -> Path:
        path = self._path(key)
        return path.with_name(path.name + ".meta.json")

    def put(self, key: str, content: bytes, content_type: str, now: datetime, metadata: dict | None = None) -> StoredFile:
        if len(content) > self.max_bytes:
            limit_mb = self.max_bytes // (1024 * 1024)
            raise ValidationError(f"File is larger than the {limit_mb} MB limit", size=len(content))
        if not content:
            raise ValidationError("File is empty")
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            stored = StoredFile(key, len(content), content_type, now, dict(metadata or {}))
            self._meta_path(key).write_text(
                json.dumps({"size": stored.size, "content_type": content_type, "uploaded_at": now.isoformat(), "metadata": stored.metadata}),
                encoding="utf-8",
            )
        except OSError as exc:
            raise StorageError(f"Could not store '{key}': {exc.strerror}")
        return stored

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise NotFoundError(f"file '{key}' not found")
        return path.read_bytes()

    def info(self, key: str) -> StoredFile:
        meta_path = self._meta_path(key)
        if not meta_path.is_file():
            raise NotFoundError(f"file '{key}' not found")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return StoredFile(key, meta["size"], meta["content_type"], datetime.fromisoformat(meta["uploaded_at"]), meta.get("metadata", {}))

    def delete(self, key: str) -> None:
        path = self._path(key)
        if not path.is_file():
            raise NotFoundError(f"file '{key}' not found")
        path.unlink()
        meta = self._meta_path(key)
        if meta.exists():
            meta.unlink()

    def list(self, prefix: str = "") -> list[str]:
        keys = []
        for path in self.root.rglob("*"):
            if path.is_file() and not path.name.endswith(".meta.json"):
                key = path.relative_to(self.root).as_posix()
                if key.startswith(prefix):
                    keys.append(key)
        return sorted(keys)


class PhotoStore:
    """Validates and stores inspection photos."""

    def __init__(self, storage: LocalStorage):
        self.storage = storage

    def upload(self, inspection_id: int, filename: str, content: bytes, now: datetime, content_type: str | None = None) -> StoredFile:
        content_type = content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        if content_type not in ALLOWED_PHOTO_TYPES:
            raise ValidationError(f"Photos must be JPEG, PNG, HEIC or WebP, not {content_type}")
        key = storage_key(f"inspections/{inspection_id}/photos", filename, content)
        return self.storage.put(key, content, content_type, now, {"inspection_id": inspection_id, "filename": filename})

    def exists(self, key: str) -> bool:
        try:
            self.storage.info(key)
        except NotFoundError:
            return False
        return True
