"""Read basic facts from uploaded photos without third-party libraries.

Only the file header is parsed: format, width and height. Used to reject
corrupt uploads and very small images that are useless as evidence.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .errors import ValidationError

MIN_EDGE_PX = 320
MAX_EDGE_PX = 12_000


@dataclass
class ImageInfo:
    format: str
    width: int
    height: int

    @property
    def megapixels(self) -> float:
        return round(self.width * self.height / 1_000_000, 2)

    @property
    def orientation(self) -> str:
        if self.width == self.height:
            return "square"
        return "landscape" if self.width > self.height else "portrait"


def _png(data: bytes) -> ImageInfo | None:
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) < 24:
        return None
    if data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return ImageInfo("png", width, height)


_SOF_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _jpeg(data: bytes) -> ImageInfo | None:
    if not data.startswith(b"\xff\xd8"):
        return None
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if pos + 4 > len(data):
            break
        length = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        if marker in _SOF_MARKERS:
            if pos + 9 > len(data):
                return None
            height, width = struct.unpack(">HH", data[pos + 5 : pos + 9])
            return ImageInfo("jpeg", width, height)
        if length < 2:
            return None
        pos += 2 + length
    return None


def _webp(data: bytes) -> ImageInfo | None:
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    chunk = data[12:16]
    if chunk == b"VP8X":
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return ImageInfo("webp", width, height)
    if chunk == b"VP8 ":
        width, height = struct.unpack("<HH", data[26:30])
        return ImageInfo("webp", width & 0x3FFF, height & 0x3FFF)
    if chunk == b"VP8L":
        bits = int.from_bytes(data[21:25], "little")
        return ImageInfo("webp", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
    return None


def inspect_image(data: bytes) -> ImageInfo | None:
    for reader in (_png, _jpeg, _webp):
        info = reader(data)
        if info is not None:
            return info
    return None


def check_evidence_photo(data: bytes) -> ImageInfo:
    info = inspect_image(data)
    if info is None:
        raise ValidationError("The file is not a readable JPEG, PNG or WebP image")
    shortest = min(info.width, info.height)
    longest = max(info.width, info.height)
    if shortest < MIN_EDGE_PX:
        raise ValidationError(f"Photos must be at least {MIN_EDGE_PX} pixels on each side", width=info.width, height=info.height)
    if longest > MAX_EDGE_PX:
        raise ValidationError("Photo dimensions are too large", width=info.width, height=info.height)
    return info


def png_header(width: int, height: int) -> bytes:
    """Smallest byte string that `inspect_image` reads as a PNG. Used by tests and fixtures."""
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"


def jpeg_header(width: int, height: int) -> bytes:
    """Minimal JPEG header with an SOF0 segment."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"
