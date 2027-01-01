"""Redaction of secrets from anything RenderBench writes to disk or prints.

Every log line, event, manifest and report passes through :func:`redact_text` or
:func:`redact_env` before it is persisted. The filter is deliberately broad: a false positive
costs a few characters of log, a false negative can leak a credential.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

REDACTED = "[REDACTED]"

_SENSITIVE_NAME = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|PRIVATE_?KEY|AUTH|CREDENTIAL)", re.I)

_PATTERNS = [
    # Modal token ids and secrets (ak-..., as-...)
    re.compile(r"\b(?:ak|as)-[A-Za-z0-9]{12,}\b"),
    # NAME=value or NAME: value where NAME looks sensitive
    re.compile(
        r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|PRIVATE_?KEY|CREDENTIAL)[A-Z0-9_]*)"
        r"(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|\S+)"
    ),
    # Authorization headers
    re.compile(r"(?i)\b(authorization\s*:\s*)(bearer|basic)\s+\S+"),
    # Common provider key shapes
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
]


def _sub(match: re.Match[str]) -> str:
    groups = match.groups()
    if len(groups) == 3:  # NAME, separator, value
        return f"{groups[0]}{groups[1]}{REDACTED}"
    if len(groups) == 2:  # authorization header
        return f"{groups[0]}{groups[1]} {REDACTED}"
    return REDACTED


def redact_text(text: str) -> str:
    for pattern in _PATTERNS:
        text = pattern.sub(_sub, text)
    return text


def is_sensitive_name(name: str) -> bool:
    return bool(_SENSITIVE_NAME.search(name))


def redact_env(env: Mapping[str, str]) -> dict[str, str]:
    """Copy of ``env`` with values of sensitive-looking names replaced."""
    return {k: (REDACTED if is_sensitive_name(k) else redact_text(v)) for k, v in env.items()}


__all__ = ["REDACTED", "is_sensitive_name", "redact_env", "redact_text"]
