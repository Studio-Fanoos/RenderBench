"""Schema names and versions for RenderBench documents.

Phase 1 fixes the names, versions and compatibility rule; the dataclasses for manifest,
result and estimate follow in phase 2 (DESIGN.md section 6).

Compatibility rule: minor versions only add optional fields. Readers accept any minor
version of a major they know and refuse unknown majors.
"""

from __future__ import annotations

import json
from importlib import resources

SCHEMAS: dict[str, str] = {
    "manifest": "renderbench/manifest",
    "result": "renderbench/result",
    "estimate": "renderbench/estimate",
}
SCHEMA_VERSION = "1.0"
SUPPORTED_MAJORS = {1}


class SchemaVersionError(ValueError):
    pass


def check_document(doc: dict, kind: str) -> None:
    """Raise SchemaVersionError unless ``doc`` is a supported document of ``kind``."""
    expected = SCHEMAS[kind]
    if doc.get("schema") != expected:
        raise SchemaVersionError(f"expected schema {expected!r}, got {doc.get('schema')!r}")
    version = doc.get("schema_version")
    if not isinstance(version, str) or version.count(".") != 1:
        raise SchemaVersionError(f"bad schema_version {version!r}")
    major_s, minor_s = version.split(".")
    if not (major_s.isdigit() and minor_s.isdigit()):
        raise SchemaVersionError(f"bad schema_version {version!r}")
    if int(major_s) not in SUPPORTED_MAJORS:
        raise SchemaVersionError(f"unsupported major version {major_s} of {expected}")


def json_schema(kind: str) -> dict:
    """The JSON Schema shipped for ``kind`` (manifest, result or estimate)."""
    if kind not in SCHEMAS:
        raise KeyError(kind)
    major = SCHEMA_VERSION.split(".")[0]
    text = (resources.files("renderbench") / "schemas" / f"{kind}-{major}.schema.json").read_text("utf-8")
    return json.loads(text)


__all__ = [
    "SCHEMAS",
    "SCHEMA_VERSION",
    "SUPPORTED_MAJORS",
    "SchemaVersionError",
    "check_document",
    "json_schema",
]
