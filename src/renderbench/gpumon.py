"""GPU utilisation sampling with nvidia-smi, where it exists.

macOS and machines without an NVIDIA driver report ``source: "unavailable"`` instead of a guess.
"""

from __future__ import annotations

import shutil
import subprocess
import threading

QUERY = ["--query-gpu=name,utilization.gpu,memory.used", "--format=csv,noheader,nounits", "-lms", "500"]


class GpuSampler:
    def __init__(self, exe: str | None = None):
        self.exe = exe or shutil.which("nvidia-smi")
        self.samples: list[tuple[str, float, float]] = []
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> GpuSampler:
        if self.exe:
            try:
                self._proc = subprocess.Popen(  # noqa: S603 - fixed argument list
                    [self.exe, *QUERY], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
                )
            except OSError:
                self._proc = None
            else:
                self._thread = threading.Thread(target=self._read, daemon=True)
                self._thread.start()
        return self

    def _read(self) -> None:
        if self._proc is None or self._proc.stdout is None:
            return
        for line in self._proc.stdout:
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3:
                try:
                    self.samples.append((parts[0], float(parts[1]) / 100.0, float(parts[2])))
                except ValueError:
                    continue

    def __exit__(self, *exc: object) -> None:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def summary(self) -> dict:
        if not self.samples:
            return {"source": "unavailable"}
        utils = [s[1] for s in self.samples]
        return {
            "source": "nvidia-smi",
            "name": self.samples[0][0],
            "samples": len(self.samples),
            "util_mean": round(sum(utils) / len(utils), 3),
            "util_max": round(max(utils), 3),
            "mem_max_mib": max(s[2] for s in self.samples),
        }
