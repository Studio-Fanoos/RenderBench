import json
import os
import stat
import sys
from pathlib import Path

import pytest

FAKE = Path(__file__).parent / "fakes" / "fake_blender.py"


@pytest.fixture
def fake_blender(tmp_path: Path) -> Path:
    """An executable that runs the fake Blender with this interpreter."""
    if os.name == "nt":
        wrapper = tmp_path / "fake-blender.bat"
        wrapper.write_text(f'@"{sys.executable}" "{FAKE}" %*\r\n', encoding="utf-8")
    else:
        wrapper = tmp_path / "fake-blender"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n', encoding="utf-8")
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    return wrapper


@pytest.fixture
def make_blend(tmp_path: Path):
    """Write a fake .blend whose behaviour is described by keyword arguments."""

    def _make(name: str = "product.blend", version: bytes = b"0503", **behaviour) -> Path:
        path = tmp_path / name
        path.write_bytes(b"BLENDER17-01v" + version + json.dumps(behaviour).encode())
        return path

    return _make


class _NoModal:
    """Default Modal gateway in tests: any attempt to reach Modal fails loudly."""

    def __init__(self, *args, **kwargs):
        raise AssertionError("a test tried to reach Modal; use tests/fakes/fake_modal.FakeGateway")

    @staticmethod
    def billing_rows(start, end):
        raise AssertionError("a test tried to read Modal billing")


@pytest.fixture(autouse=True)
def _never_reach_modal(monkeypatch):
    from renderbench.backends import modal_backend

    monkeypatch.setattr(modal_backend, "GATEWAY", _NoModal)
