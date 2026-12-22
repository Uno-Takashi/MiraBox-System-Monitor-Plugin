"""CPU usage through psutil (time-based: the share of time the CPUs were not idle since the last call)."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from ...domain.rates import MAX_GAP
from ...domain.samples import CpuSample


class PsutilCpu:
    """psutil.cpu_percent per logical CPU since the previous call.

    psutil's first call has nothing to compare with and returns 0.0; this gateway returns None for it instead, and
    also after a pause longer than MAX_GAP (psutil would give the average over the whole pause).
    `use_freq`: take the clock from psutil.cpu_freq() (Linux: the current clock); off where psutil reports only the
    base clock (Windows) or a fixed nominal one (Apple silicon).
    """

    def __init__(self, ps: Any = None, use_freq: bool = True, clock: Callable[[], float] = time.monotonic):
        if ps is None:
            import psutil as ps
        self._ps = ps
        self._use_freq = use_freq
        self._now = clock
        self._last: float | None = None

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
        now = self._now()
        first = self._last is None or now - self._last > MAX_GAP
        self._last = now
        if first or not per_cpu:
            return CpuSample(clock_mhz=self._clock(), cores=len(per_cpu) or None)
        return CpuSample(
            usage=sum(per_cpu) / len(per_cpu),
            core_max=max(per_cpu),
            clock_mhz=self._clock(),
            cores=len(per_cpu),
        )
