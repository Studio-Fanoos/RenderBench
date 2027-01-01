"""Redaction of secrets and personal paths from anything RenderBench writes or prints.

Every log line, event, manifest and report passes through a :class:`Redactor` before it is
persisted. The filter is deliberately broad: a false positive costs a few characters of log,
a false negative can leak a credential or a user name.
"""

from __future__ import annotations

import getpass
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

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
    """Remove secrets (not paths) from ``text``."""
    for pattern in _PATTERNS:
        text = pattern.sub(_sub, text)
    return text


def is_sensitive_name(name: str) -> bool:
    return bool(_SENSITIVE_NAME.search(name))


def redact_env(env: Mapping[str, str]) -> dict[str, str]:
    """Copy of ``env`` with values of sensitive-looking names replaced."""
    return {k: (REDACTED if is_sensitive_name(k) else redact_text(v)) for k, v in env.items()}


def safe_child_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for child processes (Blender): sensitive variables are dropped entirely."""
    return {k: v for k, v in (os.environ if env is None else env).items() if not is_sensitive_name(k)}


def _variants(path: str) -> list[str]:
    out = {path, path.replace("\\", "/"), path.replace("/", "\\")}
    return sorted((p for p in out if p), key=len, reverse=True)


class Redactor:
    """Removes secrets, work directories, the home directory and the user name."""

    def __init__(
        self, work_dirs: Iterable[str | Path] = (), home: str | None = None, user: str | None = None
    ):
        self._paths: list[tuple[str, str]] = []
        for d in work_dirs:
            for form in {str(d), str(Path(d).resolve())}:
                for v in _variants(form):
                    self._paths.append((v, "<work>"))
        home = str(Path.home()) if home is None else home
        if home and home not in ("/", "\\"):
            for v in _variants(home):
                self._paths.append((v, "~"))
        self._paths.sort(key=lambda pair: len(pair[0]), reverse=True)
        if user is None:
            try:
                user = getpass.getuser()
            except Exception:  # noqa: BLE001 - no user name available
                user = ""
        self._user = (
            re.compile(rf"(?<![A-Za-z0-9]){re.escape(user)}(?![A-Za-z0-9])") if len(user) >= 3 else None
        )

    def __call__(self, text: str) -> str:
        text = redact_text(text)
        for old, new in self._paths:
            text = text.replace(old, new)
        if self._user is not None:
            text = self._user.sub("<user>", text)
        return text


__all__ = ["REDACTED", "Redactor", "is_sensitive_name", "redact_env", "redact_text", "safe_child_env"]
