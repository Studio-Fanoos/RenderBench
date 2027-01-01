"""Read the header of a .blend file without starting Blender.

Two layouts exist (documented in Blender's source, ``BLO_core_blend_header.hh``):

* format 0, 12 bytes: ``BLENDER`` + pointer size char (``_`` = 4 bytes, ``-`` = 8 bytes)
  + endianness char (``v`` little, ``V`` big) + 3 ASCII digits, e.g. ``405`` for Blender 4.5.
* format 1, 17 bytes: ``BLENDER`` + ``17`` (header size) + ``-`` + ``01`` (format version)
  + ``v`` + 4 ASCII digits, e.g. ``0405``. Always 8-byte pointers, little endian.

Blender can also write zstd-compressed files (older versions used gzip). The header is then
inside the compressed stream. We decompress only the first bytes, and only with a decompressor
from the standard library (gzip always, zstd from Python 3.14). Otherwise the version is left
unknown and the in-Blender probe reports it.

This module only reads bytes. It never executes anything from the file.
"""

from __future__ import annotations

import gzip
import io
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO

MAGIC = b"BLENDER"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
GZIP_MAGIC = b"\x1f\x8b"
_READ_BYTES = 64


class NotABlendFile(ValueError):
    """The bytes do not start with a Blender header, even after decompression."""


@dataclass(frozen=True)
class BlendHeader:
    file_version: int | None  # e.g. 405 for 4.5, 503 for 5.3; None if unknown
    format_version: int | None  # 0 or 1; None if unknown
    pointer_size: int | None  # 4 or 8
    endian: str | None  # "little" or "big"
    compression: str  # "none", "gzip", "zstd"

    @property
    def blender_version(self) -> str | None:
        """Major.minor string, e.g. ``"4.5"``, or None if unknown."""
        if self.file_version is None:
            return None
        return f"{self.file_version // 100}.{self.file_version % 100}"

    def to_dict(self) -> dict:
        return asdict(self)


def parse_header_bytes(data: bytes, compression: str = "none") -> BlendHeader:
    """Parse an uncompressed header from the first bytes of a .blend file."""
    if not data.startswith(MAGIC):
        raise NotABlendFile("missing BLENDER magic")
    rest = data[len(MAGIC) :]

    # Format 1: "17-01v" followed by 4 digits.
    if len(rest) >= 10 and rest[0:2].isdigit():
        size = int(rest[0:2])
        if size != 17 or rest[2:3] != b"-" or not rest[3:5].isdigit() or rest[5:6] != b"v":
            raise NotABlendFile("unrecognised extended header")
        digits = rest[6:10]
        if not digits.isdigit():
            raise NotABlendFile("bad version digits in extended header")
        return BlendHeader(
            file_version=int(digits),
            format_version=int(rest[3:5]),
            pointer_size=8,
            endian="little",
            compression=compression,
        )

    # Format 0: pointer char, endian char, 3 digits.
    if len(rest) < 5:
        raise NotABlendFile("header too short")
    pointer_char, endian_char, digits = rest[0:1], rest[1:2], rest[2:5]
    if pointer_char not in (b"_", b"-") or endian_char not in (b"v", b"V") or not digits.isdigit():
        raise NotABlendFile("unrecognised header")
    return BlendHeader(
        file_version=int(digits),
        format_version=0,
        pointer_size=4 if pointer_char == b"_" else 8,
        endian="little" if endian_char == b"v" else "big",
        compression=compression,
    )


def _decompress_prefix_zstd(data: bytes) -> bytes | None:
    try:
        from compression import zstd  # type: ignore[import-not-found]  # Python 3.14+
    except ImportError:
        return None
    try:
        return zstd.ZstdDecompressor().decompress(data, max_length=_READ_BYTES)
    except Exception:  # noqa: BLE001 - treat any decoder failure as "unknown"
        return None


def read_header_from_file(fh: BinaryIO, name: str = "<stream>") -> BlendHeader:
    """Read the header from a seekable binary file object."""
    head = fh.read(_READ_BYTES)
    if head.startswith(MAGIC):
        return parse_header_bytes(head)
    if head.startswith(GZIP_MAGIC):
        fh.seek(0)
        with gzip.GzipFile(fileobj=fh) as gz:
            return parse_header_bytes(gz.read(_READ_BYTES), compression="gzip")
    if head.startswith(ZSTD_MAGIC):
        fh.seek(0)
        prefix = _decompress_prefix_zstd(fh.read(1 << 16))
        if prefix is None:
            return BlendHeader(None, None, None, None, compression="zstd")
        return parse_header_bytes(prefix, compression="zstd")
    raise NotABlendFile(f"{name}: not a .blend file")


def read_header(path: str | Path) -> BlendHeader:
    """Read the header of the file at ``path``. Raises NotABlendFile if it is not a .blend."""
    path = Path(path)
    with path.open("rb") as fh:
        return read_header_from_file(fh, path.name)


def read_header_from_bytes(blob: bytes) -> BlendHeader:
    """Same as :func:`read_header` for in-memory data."""
    return read_header_from_file(io.BytesIO(blob))


__all__ = [
    "BlendHeader",
    "NotABlendFile",
    "parse_header_bytes",
    "read_header",
    "read_header_from_bytes",
    "read_header_from_file",
]
