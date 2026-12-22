"""The GPU on macOS: usage from the IORegistry, temperature from the SMC.

Not tested on a Mac. The accelerator services (class `IOAccelerator`; on Apple silicon `AGXAccelerator...`) carry a
`PerformanceStatistics` dictionary whose "Device Utilization %" is the GPU's usage, "GPU Activity(%)" on Intel and
AMD drivers (the keys the Stats app reads, Modules/GPU/reader.swift; undocumented). Several accelerator entries may
match, and idle ones report 0, so the busiest is taken (as actop does). The name is the entry's `model` property
("Apple M2 Pro") when there is one. Memory is unified on Apple silicon, so there is no VRAM, and fan, power and
clock are not read: those fields stay None.
"""

from __future__ import annotations

from typing import Any

from ...domain.errors import NotAvailable, NotFound
from ...domain.samples import GpuInfo, GpuSample
from .iokit import IOKit
from .smc import TEMPERATURE_RANGE, Smc, gpu_temperature

ACCELERATOR = "IOAccelerator"
STATISTICS = "PerformanceStatistics"
GPU_ID = "apple"
USAGE_KEYS = ("Device Utilization %", "GPU Activity(%)")
TEMPERATURE_KEY = "Temperature(C)"  # filled by some AMD drivers (Stats reads it too)
_CLASS_NAMES = (("amd", "AMD GPU"), ("intel", "Intel GPU"), ("nvidia", "NVIDIA GPU"), ("nvaccelerator", "NVIDIA GPU"))
DEFAULT_NAME = "Apple GPU"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _text(value: Any) -> str:
    if isinstance(value, bytes):  # CFData on some drivers
        value = value.decode("ascii", "ignore")
    return value.strip("\x00 ").strip() if isinstance(value, str) else ""


class MacGpus:
    """One GPU, id "apple", whatever the accelerator entries behind it."""

    def __init__(self, iokit: IOKit | None = None, smc: Smc | None = None):
        self._io = iokit or IOKit()
        self._smc = smc
        self._info: GpuInfo | None = None

    def _name(self, entry: int, stats: dict[str, Any]) -> str:
        model = _text(self._io.read_property(entry, "model")) or _text(stats.get("model"))
        if model:
            return model
        io_class = _text(self._io.read_property(entry, "IOClass")).lower()
        return next((name for marker, name in _CLASS_NAMES if marker in io_class), DEFAULT_NAME)

    def _statistics(self) -> list[dict[str, Any]]:
        """The PerformanceStatistics of every accelerator that has them (naming the GPU the first time)."""
        found = []
        with self._io.matching(ACCELERATOR) as entries:
            for entry in entries:
                stats = self._io.read_property(entry, STATISTICS)
                if not isinstance(stats, dict):
                    continue
                if self._info is None:
                    self._info = GpuInfo(GPU_ID, self._name(entry, stats))
                found.append(stats)
        return found

    def gpus(self) -> list[GpuInfo]:
        try:
            found = self._statistics()
        except NotAvailable:  # no IOKit
            return []
        return [self._info] if found and self._info else []

    def read(self, gpu_id: str) -> GpuSample:
        found = self._statistics()
        if not found or self._info is None:
            raise NotAvailable("no GPU with performance statistics in the IORegistry")
        if gpu_id not in ("", GPU_ID):
            raise NotFound(f"GPU {gpu_id} is not there")
        usages = [u for stats in found if (u := _usage(stats)) is not None]
        temperature = gpu_temperature(self._smc)
        if temperature is None:
            temperature = next((t for stats in found if (t := _driver_temperature(stats)) is not None), None)
        return GpuSample(self._info, usage=max(usages) if usages else None, temperature=temperature)


def _usage(stats: dict[str, Any]) -> float | None:
    for key in USAGE_KEYS:
        value = _number(stats.get(key))
        if value is not None:
            return max(0.0, min(100.0, value))
    return None


def _driver_temperature(stats: dict[str, Any]) -> float | None:
    value = _number(stats.get(TEMPERATURE_KEY))
    low, high = TEMPERATURE_RANGE
    return value if value is not None and low < value < high else None
