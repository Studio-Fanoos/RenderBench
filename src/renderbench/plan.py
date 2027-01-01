"""Turn bench options into configs, tasks and container groups (DESIGN.md sections 3 and 6.1)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field

from renderbench.config import PRESETS
from renderbench.frames import parse_frames, stratified_sample


class PlanError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    samples: int | None
    resolution: tuple[int, int] | None
    resolution_percentage: int | None
    device: str  # "CPU" or "GPU"
    gpu: str | None  # Modal GPU type, None locally
    denoiser: str = "scene"
    role: str = "candidate"  # or "reference"
    engine: str = "CYCLES"

    @property
    def config_id(self) -> str:
        data = asdict(self)
        data.pop("role")
        digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        return f"cfg-{digest[:6]}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["config_id"] = self.config_id
        d["resolution"] = list(self.resolution) if self.resolution else None
        return d


@dataclass(frozen=True)
class Task:
    task_id: int
    config_id: str
    frame: int
    repeat: int
    group: int


@dataclass
class Plan:
    frames: list[int]
    frame_selection: dict
    repeat: int
    configs: list[Config]
    tasks: list[Task]
    groups: list[list[int]] = field(default_factory=list)  # task ids per group

    def config(self, config_id: str) -> Config:
        return next(c for c in self.configs if c.config_id == config_id)

    def group_config(self, group: int) -> Config:
        return self.config(self.tasks[self.groups[group][0]].config_id)

    def to_dict(self) -> dict:
        return {
            "frames": self.frames,
            "frame_selection": self.frame_selection,
            "repeat": self.repeat,
            "configs": [c.to_dict() for c in self.configs],
            "container_groups": self.groups,
        }


def _parse_resolution(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    try:
        w, h = (int(v) for v in text.lower().split("x"))
    except ValueError as exc:
        raise PlanError(f"resolution must look like 1080x1920, got {text!r}") from exc
    if w < 1 or h < 1 or w > 16384 or h > 16384:
        raise PlanError("resolution out of range")
    return w, h


def _int_list(text: str | None, what: str) -> list[int]:
    if not text:
        return []
    try:
        values = [int(v) for v in text.split(",")]
    except ValueError as exc:
        raise PlanError(f"{what} must be a comma-separated list of integers") from exc
    if any(v < 1 for v in values):
        raise PlanError(f"{what} must be positive")
    return values


def build_plan(
    *,
    frames: str | None,
    sample_frames: int | None,
    seed: int,
    preset: str | None,
    samples: str | None,
    resolution: str | None,
    resolution_percentage: int | None,
    device: str,
    gpus: list[str | None],
    repeat: int,
    reference_samples: int | None,
    frames_per_container: int | None,
    default_frame: int = 1,
) -> Plan:
    if repeat < 1:
        raise PlanError("--repeat must be at least 1")
    base: dict = {}
    if preset:
        if preset not in PRESETS:
            raise PlanError(f"unknown preset {preset!r}; known: {', '.join(PRESETS)}")
        base = dict(PRESETS[preset])
    res = _parse_resolution(resolution) or base.get("resolution")
    pct = resolution_percentage or base.get("resolution_percentage")
    if pct is not None and not 1 <= pct <= 100:
        raise PlanError("--resolution-percentage must be 1..100")
    sample_list = _int_list(samples, "--samples") or ([base["samples"]] if "samples" in base else [None])

    all_frames = parse_frames(frames) if frames else [default_frame]
    if sample_frames:
        chosen = stratified_sample(all_frames, sample_frames, seed)
        selection = {"range": frames, "method": "stratified", "n": len(chosen), "seed": seed}
    else:
        chosen = all_frames
        selection = {"range": frames, "method": "all", "n": len(chosen), "seed": None}

    configs: list[Config] = []
    for gpu in gpus:
        for s in sample_list:
            configs.append(Config(s, res, pct, device, gpu))
        if reference_samples:
            configs.append(Config(reference_samples, res, pct, device, gpu, role="reference"))
    ids = [c.config_id for c in configs]
    if len(set(ids)) != len(ids):
        raise PlanError("two configs are identical (is the reference sample count also a candidate?)")

    tasks: list[Task] = []
    groups: list[list[int]] = []
    for cfg in configs:
        repeats = 1 if cfg.role == "reference" else repeat
        for r in range(1, repeats + 1):
            chunk = frames_per_container or len(chosen)
            for start in range(0, len(chosen), chunk):
                group = len(groups)
                ids_in_group = []
                for frame in chosen[start : start + chunk]:
                    task = Task(len(tasks), cfg.config_id, frame, r, group)
                    tasks.append(task)
                    ids_in_group.append(task.task_id)
                groups.append(ids_in_group)
    return Plan(chosen, selection, repeat, configs, tasks, groups)


__all__ = ["Config", "Plan", "PlanError", "Task", "build_plan"]
