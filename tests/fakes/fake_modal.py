"""Offline stand-ins for Modal.

``FakeGateway`` replaces ``ModalGateway`` as a whole: it runs each group with the fake Blender
on this machine, as a container would, and checks that only plain data crosses the boundary.

``fake_sdk()`` is a minimal fake ``modal`` package, so the real ``ModalGateway`` can be tested
for how it maps a run onto Modal (function options, image, app name and tags) without network.
"""

from __future__ import annotations

import datetime as dt
import inspect
import types

from renderbench.execute import build_scene, execute_group

PLAIN = (type(None), bool, int, float, str, bytes)


def assert_plain(value, where="payload"):
    """What allow_pickle=False permits: None, bool, int, float, str, bytes, lists, str-keyed dicts."""
    if isinstance(value, PLAIN):
        return
    if isinstance(value, list):
        for i, v in enumerate(value):
            assert_plain(v, f"{where}[{i}]")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            assert isinstance(k, str), f"{where}: non-string key {k!r}"
            assert_plain(v, f"{where}.{k}")
        return
    raise AssertionError(f"{where}: {type(value).__name__} would need pickle")


class FunctionTimeoutError(Exception):
    pass


class FakeGateway:
    """Drop-in for ModalGateway; configure with ``FakeGateway.configure(...)`` in a test."""

    blender_cmd: list[str] = []
    fail: dict[int, Exception] = {}  # samples -> exception raised for groups of that config
    rows: list[dict] = []
    last: FakeGateway | None = None

    def __init__(self, run_id, blender_version, timeouts, max_containers, scene_build=False):
        self.run_id = run_id
        self.blender_version = blender_version
        self.timeouts = timeouts
        self.max_containers = max_containers
        self.scene_build = scene_build
        self.calls: list[tuple] = []
        self.entered = self.exited = False
        FakeGateway.last = self

    @classmethod
    def configure(cls, blender_cmd, fail=None, rows=None):
        cls.blender_cmd = blender_cmd
        cls.fail = fail or {}
        cls.rows = rows or []
        cls.last = None

    def __enter__(self):
        self.entered = True
        return self

    def __exit__(self, *exc):
        self.exited = True

    def call(self, gpu, payload):
        assert self.entered and not self.exited
        assert_plain(payload)
        assert "path" not in payload["input"], "a local path must never be sent"
        assert gpu in self.timeouts
        self.calls.append((gpu, self.timeouts[gpu], payload))
        samples = payload["spec"]["config"]["samples"]
        if samples in self.fail:
            raise self.fail[samples]
        from renderbench.backends.modal_backend import OUTPUT_LIMIT_BYTES, limit_output

        out = limit_output(execute_group(payload, self.blender_cmd))  # as the render function does
        assert_plain(out, "outcome")
        assert sum(len(b) for b in out["files"].values()) <= OUTPUT_LIMIT_BYTES
        return out

    def build_scene(self, name):
        assert self.scene_build
        out = build_scene(name, self.blender_cmd)
        assert_plain(out, "outcome")
        return out

    @staticmethod
    def billing_rows(start, end):
        return [r for r in FakeGateway.rows if start <= r["interval_start"] < end]


def billing_row(run_id, hour: dt.datetime, cost: str) -> dict:
    return {"interval_start": hour, "cost": cost, "tags": {"renderbench_run": run_id}}


def fake_sdk():
    """A fake ``modal`` module recording what ModalGateway asks for."""
    record = {"functions": [], "image_steps": [], "apps": [], "runs": []}

    class Image:
        def __init__(self, steps):
            self.steps = steps

        @staticmethod
        def debian_slim(python_version=None):
            img = Image([("debian_slim", python_version)])
            record["image_steps"] = img.steps
            return img

        def __getattr__(self, name):
            def step(*args, **kwargs):
                self.steps.append((name, args, kwargs))
                return self

            return step

    class _Fn:
        def __init__(self, fn, kwargs):
            self.fn, self.kwargs = fn, kwargs

        def remote(self, arg):
            return self.fn(arg)

    class App:
        def __init__(self, name=None, *, tags=None, include_source=True):
            record["apps"].append({"name": name, "tags": tags, "include_source": include_source})

        def function(self, **kwargs):
            def deco(fn):
                if inspect.isgeneratorfunction(fn) and kwargs.get("allow_pickle") is False:  # as SDK 1.7
                    raise ValueError("Generator functions don't support allow_pickle=False.")
                record["functions"].append(
                    {
                        **kwargs,
                        "code_names": fn.__code__.co_names,
                        "generator": inspect.isgeneratorfunction(fn),
                    }
                )
                return _Fn(fn, kwargs)

            return deco

        def run(self, name=None):
            record["runs"].append(name)

            class Ctx:
                def __enter__(self_inner):
                    return self

                def __exit__(self_inner, *exc):
                    record["runs"].append("stopped")

            return Ctx()

    mod = types.ModuleType("modal")
    mod.App = App
    mod.Image = Image
    mod.record = record
    return mod
