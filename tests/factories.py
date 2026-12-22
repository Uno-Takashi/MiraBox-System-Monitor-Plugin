"""Small builders for samples and sampler views, shared by the tests of the Stream Dock layer and the command line."""

from __future__ import annotations

from typing import Any

from system_monitor.application.monitor import OFFLINE, OK, SourceView
from system_monitor.domain.samples import CPU_TEMPERATURE, FAN, TEMPERATURE, SensorInfo, SensorSnapshot

CHIP = "Nuvoton NCT6798D"
FAN_1 = SensorInfo("/lpc/0/fan/1", "Fan #1", FAN, CHIP)
FAN_2 = SensorInfo("/lpc/0/fan/2", "Fan #2", FAN, CHIP)
CPU_PACKAGE = SensorInfo("/intelcpu/0/temperature/0", "CPU Package", TEMPERATURE, "Intel Core i9", CPU_TEMPERATURE)
BOARD = SensorInfo("/lpc/0/temperature/0", "Motherboard", TEMPERATURE, CHIP)


def sensors(values: dict[SensorInfo, float | None], source: str = "test") -> SensorSnapshot:
    """A snapshot of these sensors (in this order) with these values."""
    return SensorSnapshot(tuple(values), {s.id: value for s, value in values.items()}, source)


def ok(*samples: Any) -> SourceView:
    """What a sampler reports after reading `samples` (oldest first)."""
    return SourceView(OK, samples[-1], tuple(samples))


def offline(*samples: Any, reason: str = "OFFLINE") -> SourceView:
    """The source stopped answering after reading `samples` (none: before its first answer)."""
    return SourceView(OFFLINE, samples[-1] if samples else None, tuple(samples), reason, "does not answer")
