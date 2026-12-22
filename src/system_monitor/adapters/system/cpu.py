"""CPU usage through psutil (time-based: the share of time the CPUs were not idle since the last reading)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from ...domain.rates import MAX_GAP, MIN_GAP
from ...domain.samples import CpuSample

_IDLE = ("idle", "iowait")  # time a CPU waited: not busy (as psutil counts it)
_NOT_TOTAL = ("guest", "guest_nice")  # Linux counts these inside user and nice already


def _deltas(before: Any, after: Any) -> tuple[float, float]:
    """(busy, total) seconds of one CPU between two psutil.cpu_times() readings: psutil's arithmetic (busy = total -
    idle - iowait; guest times are part of user and nice on Linux)."""
    old, new = before._asdict(), after._asdict()
    delta = {k: max(0.0, float(new[k]) - float(old.get(k, 0.0))) for k in new}
    total = sum(v for k, v in delta.items() if k not in _NOT_TOTAL)
    return total - sum(delta.get(k, 0.0) for k in _IDLE), total


def busy_percent(before: Any, after: Any) -> float:
    """The share of time one CPU was busy between two psutil.cpu_times() readings, 0..100."""
    busy, total = _deltas(before, after)
    if total <= 0:
        return 0.0
    return max(0.0, min(100.0, 100.0 * busy / total))


class PsutilCpu:
    """Usage per logical CPU since the previous reading, from psutil.cpu_times(percpu=True).

    The previous times are kept here, under a lock, not in psutil: psutil.cpu_percent(interval=None) keeps them per
    calling thread, and the samplers read on a new thread every time, which on Windows gave about 0 % every time.
    The first reading has nothing to compare with and gives None, and so does the first after a pause longer than
    MAX_GAP (the average over the whole pause would be shown as the current usage).
    `use_freq`: take the clock from psutil.cpu_freq() (Linux: the current clock); off where psutil reports only the
    base clock (Windows) or a fixed nominal one (Apple silicon).
    """

    def __init__(self, ps: Any = None, use_freq: bool = True, clock: Callable[[], float] = time.monotonic):
        if ps is None:
            import psutil as ps
        self._ps = ps
        self._use_freq = use_freq
        self._now = clock
        self._lock = threading.Lock()
        self._previous: tuple[float, list[Any]] | None = None

    def _clock(self) -> float | None:
        if not self._use_freq:
            return None
        try:
            freq = self._ps.cpu_freq()
        except Exception:  # not supported on this system
            return None
        return float(freq.current) if freq and freq.current else None

    def _per_cpu(self) -> tuple[list[float] | None, int]:
        """Busy % per CPU since the previous reading (None when there is none to compare with), and the CPU count.

        A reading less than MIN_GAP after the previous one, or one where no CPU time passed at all, gives None and
        keeps the previous times as the base: a few milliseconds give 0 % or a few quantised values (the sampler
        reads again at once after a dropped read)."""
        with self._lock:
            times = list(self._ps.cpu_times(percpu=True))
            now = self._now()
            previous = self._previous
            if previous is not None and len(previous[1]) == len(times):
                elapsed = now - previous[0]
                no_time = all(_deltas(a, b)[1] <= 0 for a, b in zip(previous[1], times, strict=True))
                if 0 <= elapsed < MIN_GAP or (times and no_time and elapsed <= MAX_GAP):
                    return None, len(times)
            self._previous = (now, times)
        if previous is None or now - previous[0] > MAX_GAP or len(previous[1]) != len(times):
            return None, len(times)
        return [busy_percent(a, b) for a, b in zip(previous[1], times, strict=True)], len(times)

    def read(self) -> CpuSample:
        per_cpu, cores = self._per_cpu()
        if not per_cpu:
            return CpuSample(clock_mhz=self._clock(), cores=cores or None)
        return CpuSample(
            usage=sum(per_cpu) / len(per_cpu),
            core_max=max(per_cpu),
            clock_mhz=self._clock(),
            cores=cores,
        )
