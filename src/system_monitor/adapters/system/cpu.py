"""CPU usage through psutil (time-based: the share of time the CPUs were not idle since the last call)."""

from __future__ import annotations

from typing import Any

from ...domain.samples import CpuSample


class PsutilCpu:
    """psutil.cpu_percent per logical CPU since the previous call.

    psutil's first call has nothing to compare with and returns 0.0; this gateway returns None for it instead.
    `use_freq`: take the clock from psutil.cpu_freq() (Linux: the current clock); off where psutil reports only the
    base clock (Windows) or a fixed nominal one (Apple silicon).
    """

    def __init__(self, ps: Any = None, use_freq: bool = True):
        if ps is None:
            import psutil as ps
        self._ps = ps
        self._use_freq = use_freq
        self._primed = False

    def _clock(self) -> float | None:
        if not self._use_freq:
            return None
        try:
            freq = self._ps.cpu_freq()
        except Exception:  # not supported on this system
            return None
        return float(freq.current) if freq and freq.current else None

    def read(self) -> CpuSample:
        per_cpu = list(self._ps.cpu_percent(interval=None, percpu=True))
        first, self._primed = not self._primed, True
        if first or not per_cpu:
            return CpuSample(clock_mhz=self._clock(), cores=len(per_cpu) or None)
        return CpuSample(
            usage=sum(per_cpu) / len(per_cpu),
            core_max=max(per_cpu),
            clock_mhz=self._clock(),
            cores=len(per_cpu),
        )
