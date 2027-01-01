"""Run one container group: prepare the input, start Blender with the runner, collect results.

Used as-is by the local backend and, inside the container, by the Modal backend. Input and
output are plain data (dicts, lists, str, bytes, numbers) so that the Modal function can run
with ``allow_pickle=False``. Everything textual is redacted before it leaves this module.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from importlib import resources
from pathlib import Path

from renderbench.backends.base import BLENDER_SAFE_ARGS, RUNNER_EVENT_PREFIX
from renderbench.gpumon import GpuSampler
from renderbench.redact import Redactor, safe_child_env

SCENE_BUILD_TIMEOUT_S = 60.0


def runner_path() -> Path:
    return Path(str(resources.files("renderbench") / "blender_side" / "runner.py"))


def scene_script_path(name: str) -> Path:
    """The generator script for built-in scenes (one script builds every scene)."""
    from renderbench.scenes import SCENES

    if name not in SCENES:
        raise ValueError(f"unknown built-in scene {name!r}")
    return Path(str(resources.files("renderbench") / "scenes" / "build.py"))


def _rss_mib(pid: int) -> float:
    """Resident memory of ``pid`` on Linux; 0 where /proc is not available."""
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="ascii", errors="replace")
    except OSError:
        return 0.0
    for line in status.splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    return 0.0


def run_process(
    cmd: list[str], cwd: Path, timeout_s: float, memory_limit_mib: float | None = None
) -> tuple[int | None, bool, list[str], float | None]:
    """Run ``cmd``; return (exit code, timed out, output lines, seconds until the first RB event).

    With ``memory_limit_mib`` (Linux), the process is stopped before it reaches the container's
    memory limit and a ``memory_limit`` error event is added: Modal retries an input whose
    container was killed for memory, even with ``retries=0`` (DESIGN.md section 18).
    """
    popen_kw: dict = {}
    if os.name == "posix":
        popen_kw["start_new_session"] = True
    else:
        popen_kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    t0 = time.monotonic()
    proc = subprocess.Popen(  # noqa: S603 - argument list built by RenderBench
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=safe_child_env(),
        **popen_kw,
    )
    lines: list[str] = []
    first_event: list[float | None] = [None]

    def reader() -> None:
        if proc.stdout is None:
            return
        for line in proc.stdout:
            if line.startswith(RUNNER_EVENT_PREFIX) and first_event[0] is None:
                first_event[0] = time.monotonic() - t0
            lines.append(line.rstrip("\n"))

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    timed_out = over_memory = False
    while True:
        try:
            proc.wait(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            pass
        timed_out = time.monotonic() - t0 >= timeout_s
        over_memory = bool(memory_limit_mib) and _rss_mib(proc.pid) > memory_limit_mib
        if timed_out or over_memory:
            kill_tree(proc)
            proc.wait()
            break
    thread.join(timeout=10)
    if over_memory:
        message = f"Blender used more than {memory_limit_mib:.0f} MiB and was stopped"
        lines.append(
            RUNNER_EVENT_PREFIX + json.dumps({"event": "error", "code": "memory_limit", "message": message})
        )
    return proc.returncode, timed_out, lines, first_event[0]


def kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:  # pragma: no cover - exercised on Windows CI
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)  # noqa: S603,S607


def _prepare_input(payload: dict, blender_cmd: list[str], work: Path) -> dict:
    target = work / "input.blend"
    src = payload["input"]
    if "path" in src:
        shutil.copyfile(src["path"], target)
        return {}
    if "bytes" in src:
        target.write_bytes(src["bytes"])
        return {}
    script = scene_script_path(src["builtin_scene"])
    name = src["builtin_scene"]
    cmd = [
        *blender_cmd,
        *BLENDER_SAFE_ARGS,
        "--python",
        str(script),
        "--",
        "--scene",
        name,
        "--out",
        str(target),
    ]
    t = time.monotonic()
    code, timed_out, lines, _ = run_process(cmd, work, SCENE_BUILD_TIMEOUT_S)
    if code != 0 or timed_out or not target.exists():
        return {"scene_build_error": {"exit_code": code, "timed_out": timed_out, "log": lines[-50:]}}
    return {"scene_build_s": round(time.monotonic() - t, 4), "log": lines}


def parse_events(lines: list[str]) -> list[dict]:
    events = []
    for line in lines:
        if line.startswith(RUNNER_EVENT_PREFIX):
            try:
                events.append(json.loads(line[len(RUNNER_EVENT_PREFIX) :]))
            except json.JSONDecodeError:
                continue
    return events


def build_scene(name: str, blender_cmd: list[str]) -> dict:
    """Generate a built-in scene. Returns plain data: the .blend bytes, events and redacted log."""
    script = scene_script_path(name)
    work = Path(tempfile.mkdtemp(prefix="rb-"))
    redact = Redactor(work_dirs=[work])
    try:
        payload = {"input": {"builtin_scene": name}}
        prep = _prepare_input(payload, blender_cmd, work)
        err = prep.get("scene_build_error")
        lines = [redact(x) for x in (err["log"] if err else prep.pop("log", []))]
        target = work / "input.blend"
        return {
            "ok": err is None,
            "blend": target.read_bytes() if err is None else None,
            "events": parse_events(lines),
            "log": "\n".join(lines),
            "script_sha256": hashlib.sha256(script.read_bytes()).hexdigest(),
            "scene_build_s": prep.get("scene_build_s"),
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def execute_group(
    payload: dict, blender_cmd: list[str], workdir: Path | None = None, memory_limit_mib: float | None = None
) -> dict:
    """Execute one group. ``payload`` keys: input, spec, timeout_s. Returns plain data."""
    body_t0 = time.monotonic()
    work = Path(tempfile.mkdtemp(prefix="rb-")) if workdir is None else workdir
    redact = Redactor(work_dirs=[work])
    try:
        (work / "out").mkdir(exist_ok=True)
        prep = _prepare_input(payload, blender_cmd, work)
        prep.pop("log", None)
        if "scene_build_error" in prep:
            err = prep["scene_build_error"]
            err["log"] = [redact(x) for x in err["log"]]
            return _outcome(
                body_t0,
                None,
                False,
                [],
                [redact(x) for x in err["log"]],
                {},
                {"source": "unavailable"},
                None,
                extra={"error": "scene_build_failed"},
            )
        spec = dict(payload["spec"])
        spec["blend"] = str(work / "input.blend")
        spec["tasks"] = [
            dict(t, output=str(work / "out" / f"t{t['task_id']:05d}.png")) for t in spec.get("tasks", [])
        ]
        (work / "tasks.json").write_text(json.dumps(spec), encoding="utf-8")
        cmd = [
            *blender_cmd,
            *BLENDER_SAFE_ARGS,
            "--python",
            str(runner_path()),
            "--",
            "--task-file",
            "tasks.json",
        ]
        with GpuSampler() as gpu:
            code, timed_out, lines, first_event_s = run_process(
                cmd, work, float(payload["timeout_s"]), memory_limit_mib
            )
        lines = [redact(x) for x in lines]
        events = parse_events(lines)
        files = {}
        for task in spec["tasks"]:
            path = Path(task["output"])
            if path.is_file():
                files[str(task["task_id"])] = path.read_bytes()
        return _outcome(
            body_t0, code, timed_out, events, lines, files, gpu.summary(), first_event_s, extra=prep
        )
    finally:
        if workdir is None:
            shutil.rmtree(work, ignore_errors=True)


def _outcome(body_t0, code, timed_out, events, lines, files, gpu, first_event_s, extra=None) -> dict:
    out = {
        "exit_code": code,
        "timed_out": timed_out,
        "events": events,
        "log": "\n".join(lines),
        "files": files,
        "gpu": gpu,
        "blender_start_s": None if first_event_s is None else round(first_event_s, 4),
        "container_body_s": round(time.monotonic() - body_t0, 4),
        "python": sys.version.split()[0],
    }
    out.update(extra or {})
    return out
