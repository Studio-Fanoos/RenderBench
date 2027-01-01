"""Frame ranges and stratified frame sampling.

A frame spec is a comma-separated list of frames and inclusive ranges: ``"1,120,240"``,
``"1-450"`` or ``"1-10,50,90-100"``. Stratified sampling splits the sorted frames into
``n`` equal strata and picks one frame per stratum with a seeded generator, so a sample
covers the whole timeline and is reproducible from the seed recorded in the manifest.
"""

from __future__ import annotations

import random

MAX_FRAMES = 1_000_000


class FrameSpecError(ValueError):
    pass


def parse_frames(spec: str) -> list[int]:
    """Parse a frame spec into a sorted list of unique frame numbers."""
    if not spec or not spec.strip():
        raise FrameSpecError("empty frame spec")
    frames: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            raise FrameSpecError(f"empty element in {spec!r}")
        if "-" in part[1:]:  # allow a leading minus sign on the first number
            idx = part.index("-", 1)
            start_s, end_s = part[:idx], part[idx + 1 :]
            try:
                start, end = int(start_s), int(end_s)
            except ValueError as exc:
                raise FrameSpecError(f"bad range {part!r}") from exc
            if end < start:
                raise FrameSpecError(f"range end before start in {part!r}")
            if end - start + 1 + len(frames) > MAX_FRAMES:
                raise FrameSpecError("too many frames")
            frames.update(range(start, end + 1))
        else:
            try:
                frames.add(int(part))
            except ValueError as exc:
                raise FrameSpecError(f"bad frame {part!r}") from exc
    return sorted(frames)


def stratified_sample(frames: list[int], n: int, seed: int) -> list[int]:
    """Pick ``n`` frames, one per equal stratum of the sorted input, reproducibly."""
    if n < 1:
        raise FrameSpecError("sample size must be at least 1")
    ordered = sorted(set(frames))
    if n >= len(ordered):
        return ordered
    rng = random.Random(seed)  # noqa: S311 - reproducible sampling, not cryptography
    picked = []
    total = len(ordered)
    for i in range(n):
        lo = (i * total) // n
        hi = ((i + 1) * total) // n  # exclusive, always > lo because n < total
        picked.append(ordered[rng.randrange(lo, hi)])
    return picked


__all__ = ["FrameSpecError", "parse_frames", "stratified_sample"]
