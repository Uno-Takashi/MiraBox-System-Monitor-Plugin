"""The CPU on Windows: psutil's time-based usage plus Task Manager's utility and the real clock from PDH.

`% Processor Utility` is what Task Manager shows as usage: scaled by the clock, so it may exceed 100 in turbo
(read uncapped; the domain caps it for display). The clock is `% Processor Performance` x `Processor Frequency`
(the base clock): 147 % x 3200 MHz = 4.7 GHz on the development PC, where psutil only knows the base clock. When
PDH fails, psutil's values still come back, with no utility or clock.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ...application.ports import CpuGateway
from ...domain.samples import CpuSample
from ..system.cpu import PsutilCpu
from .pdh import Counter, CounterSet, load_pdh

_TOTAL = "\\Processor Information(_Total)\\"
CPU_COUNTERS = (
    Counter("utility", _TOTAL + "% Processor Utility", rate=True, nocap=True),
    Counter("performance", _TOTAL + "% Processor Performance", rate=True, nocap=True),
    Counter("frequency", _TOTAL + "Processor Frequency"),
)


class WindowsCpu:
    def __init__(
        self,
        base: CpuGateway | None = None,
        counters: CounterSet | None = None,
        ps: Any = None,
        pdh_loader: Callable[[], Any] = load_pdh,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._base = base if base is not None else PsutilCpu(ps, use_freq=False, clock=clock)
        self._counters = counters if counters is not None else CounterSet(CPU_COUNTERS, pdh_loader, clock)

    def read(self) -> CpuSample:
        sample = self._base.read()
        try:
            values = self._counters.read()
        except Exception:  # fail soft: PDH must never cost the psutil values
            return sample
        utility = values["utility"].get("")
        performance = values["performance"].get("")
        frequency = values["frequency"].get("")
        clock = performance / 100.0 * frequency if performance is not None and frequency else None
        return replace(sample, utility=utility, clock_mhz=clock or sample.clock_mhz)
