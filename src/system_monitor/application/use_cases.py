"""Use cases: the choices for the property inspector's menus, and one reading of everything (the command line)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..domain.errors import MonitorError
from ..domain.samples import FAN
from .ports import Machine, SensorOptions


@dataclass(frozen=True)
class Choice:
    id: str
    name: str
    kind: str = ""  # sensors: "fan" or "temperature"


def instances(machine: Machine, action: str, sensors: SensorOptions) -> list[Choice]:
    """What an action can follow: GPUs, volumes, adapters ("" = all physical ones first) or sensors."""
    if action == "gpu":
        return [Choice(g.id, g.name) for g in machine.gpus.gpus()]
    if action == "disk":
        return [Choice(v.id, f"{v.name} (system)" if v.system else v.name) for v in machine.disks.volumes()]
    if action == "network":
        return [Choice("", "All adapters")] + [Choice(a.id, a.name) for a in machine.network.adapters()]
    if action == "sensors":
        snapshot = machine.sensors(sensors).read()
        return [Choice(s.id, f"{s.name} ({s.hardware})" if s.hardware else s.name, s.kind) for s in snapshot.ordered()]
    return []


SOURCES = ("cpu", "memory", "gpu", "disk", "network", "sensors")


@dataclass
class Snapshot:
    """One reading of every source: the sample, or the error that kept it from being read."""

    samples: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, MonitorError | Exception] = field(default_factory=dict)


def _read_once(machine: Machine, sensors: SensorOptions, volume: str, gpu: str, adapter: str) -> Snapshot:
    readers: dict[str, Callable[[], Any]] = {
        "cpu": machine.cpu.read,
        "memory": machine.memory.read,
        "gpu": lambda: machine.gpus.read(gpu),
        "disk": lambda: machine.disks.read(volume),
        "network": lambda: machine.network.read(adapter),
        "sensors": lambda: machine.sensors(sensors).read(),
    }
    snapshot = Snapshot()
    for name, read in readers.items():
        try:
            snapshot.samples[name] = read()
        except Exception as e:  # report it and carry on with the other sources
            snapshot.errors[name] = e
    return snapshot


def read_all(
    machine: Machine,
    sensors: SensorOptions,
    sleep: Callable[[float], None],
    interval: float = 1.0,
    volume: str = "",
    gpu: str = "",
    adapter: str = "",
) -> Snapshot:
    """Every source read twice, `interval` seconds apart, so usage and rates cover that interval."""
    _read_once(machine, sensors, volume, gpu, adapter)
    sleep(interval)
    return _read_once(machine, sensors, volume, gpu, adapter)


def fan_count(choices: list[Choice]) -> int:
    return sum(1 for c in choices if c.kind == FAN)
