"""A simulated computer for tests, the dev container and the smoke tests of the binaries: every gateway of a
`Machine`, with values that move with each read (deterministic, no clock), in a few scenarios.

- "1": a PC like the developer's (i9, RTX 4090, an NVMe SSD and an HDD, Ethernet, LibreHardwareMonitor-like fans
  and temperatures), at light load;
- "busy": the same PC working hard: high CPU and GPU load, a hot GPU, C: almost full;
- "minimal": no GPU and no sensor source, one volume, no CPU clock (like a small Mac or a virtual machine).

`SimulatedSensors.offline` makes the sensor source stop answering (LibreHardwareMonitor closed).
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field

from ...application.ports import Machine, SensorOptions
from ...domain.errors import NotAvailable, NotFound, SourceOffline
from ...domain.samples import (
    CPU_TEMPERATURE,
    FAN,
    GPU_TEMPERATURE,
    TEMPERATURE,
    AdapterInfo,
    CpuSample,
    DiskSample,
    GpuInfo,
    GpuSample,
    MemorySample,
    NetworkSample,
    SensorInfo,
    SensorSnapshot,
    VolumeInfo,
)

SCENARIOS = ("1", "busy", "minimal")
GB = 1024**3


class _Ticker:
    """Each read advances a counter; values are smooth waves over it."""

    def __init__(self) -> None:
        self._n = 0
        self._lock = threading.Lock()

    def tick(self) -> int:
        with self._lock:
            self._n += 1
            return self._n


def wave(n: int, low: float, high: float, period: float = 17.0, phase: float = 0.0) -> float:
    """Between `low` and `high`, a sum of two sines (so it does not look perfectly regular)."""
    x = 0.5 + 0.35 * math.sin(2 * math.pi * (n / period + phase)) + 0.15 * math.sin(2 * math.pi * n / 5.3)
    return low + (high - low) * max(0.0, min(1.0, x))


@dataclass
class Profile:
    cpu: tuple[float, float]
    utility_factor: float | None  # None: no Task Manager utility (not Windows)
    clock: float | None
    memory_total: int
    memory: tuple[float, float]
    gpu: tuple[float, float] | None  # None: no GPU
    gpu_temp: tuple[float, float]
    gpu_fan: tuple[float, float]
    volumes: list[tuple[VolumeInfo, int, float, float | None, str]]  # info, total, used %, temperature, drive
    disk_activity: tuple[float, float]
    net_down: tuple[float, float]
    net_up: tuple[float, float]
    sensors: bool
    cpu_temp: tuple[float, float]
    adapters: list[str] = field(default_factory=lambda: ["Ethernet"])


def profile(scenario: str) -> Profile:
    volumes = [
        (VolumeInfo("C:\\", "C:", True), 2047 * 10**9, 61.4, 37.0, "Micron_3500_MTFDKBA2T0TGD (simulated)"),
        (VolumeInfo("D:\\", "D:"), 7000 * 10**9, 1.9, 42.0, "WDC WD101EFBX (simulated)"),
        (VolumeInfo("E:\\", "E:"), 3000 * 10**9, 33.8, 42.0, "WDC WD101EFBX (simulated)"),
    ]
    if scenario == "busy":
        volumes[0] = (volumes[0][0], volumes[0][1], 96.2, 58.0, volumes[0][4])
        return Profile(
            (84, 99), 1.6, 5600, 128 * GB, (80, 92), (88, 99), (81, 88), (1900, 2600), volumes, (70, 100),
            (8e6, 60e6), (1e6, 9e6), True, (88, 99),
        )  # fmt: skip
    if scenario == "minimal":
        return Profile(
            (5, 25), None, None, 16 * GB, (40, 55), None, (0, 0), (0, 0), volumes[:1], (0, 10), (1e3, 3e4),
            (5e2, 8e3), False, (0, 0),
        )  # fmt: skip
    return Profile(
        (18, 45), 1.5, 4700, 128 * GB, (40, 44), (1, 30), (35, 41), (0, 0), volumes, (0, 12), (2e3, 2e5),
        (1e3, 5e4), True, (38, 52),
    )  # fmt: skip


class SimulatedCpu:
    def __init__(self, p: Profile, ticker: _Ticker):
        self._p, self._t = p, ticker

    def read(self) -> CpuSample:
        n = self._t.tick()
        usage = wave(n, *self._p.cpu)
        utility = usage * self._p.utility_factor if self._p.utility_factor else None
        clock = wave(n, self._p.clock * 0.9, self._p.clock, 11) if self._p.clock else None
        return CpuSample(usage, utility, min(100.0, usage * 1.8), clock, 32)


class SimulatedMemory:
    def __init__(self, p: Profile, ticker: _Ticker):
        self._p, self._t = p, ticker

    def read(self) -> MemorySample:
        pct = wave(self._t.tick(), *self._p.memory, period=40)
        total = self._p.memory_total
        return MemorySample(total, int(total * pct / 100), pct, 3.6)


class SimulatedDisks:
    def __init__(self, p: Profile, ticker: _Ticker):
        self._p, self._t = p, ticker

    def volumes(self) -> list[VolumeInfo]:
        return [v[0] for v in self._p.volumes]

    def read(self, volume_id: str) -> DiskSample:
        n = self._t.tick()
        for info, total, used, temp, drive in self._p.volumes:
            if info.id == volume_id or (not volume_id and info.system):
                activity = wave(n, *self._p.disk_activity, period=9)
                free = int(total * (100 - used) / 100)
                rate = activity * 1.2e6
                return DiskSample(info, total, free, used, activity, rate, rate * 0.3, temp, drive)
        raise NotFound(f"volume {volume_id} is not there")


class SimulatedNetwork:
    def __init__(self, p: Profile, ticker: _Ticker):
        self._p, self._t = p, ticker

    def adapters(self) -> list[AdapterInfo]:
        return [AdapterInfo(a, a) for a in self._p.adapters]

    def read(self, adapter_id: str) -> NetworkSample:
        if adapter_id and adapter_id not in self._p.adapters:
            raise NotFound(f"network adapter {adapter_id} is not there")
        n = self._t.tick()
        name = adapter_id or "All adapters"
        down = wave(n, *self._p.net_down, period=13)
        up = wave(n, *self._p.net_up, period=7)
        return NetworkSample(AdapterInfo(adapter_id, name), down, up, 1000.0)


GPU = GpuInfo("nvml:GPU-simulated-4090", "NVIDIA GeForce RTX 4090 (simulated)")


class SimulatedGpus:
    def __init__(self, p: Profile, ticker: _Ticker):
        self._p, self._t = p, ticker

    def gpus(self) -> list[GpuInfo]:
        return [GPU] if self._p.gpu else []

    def read(self, gpu_id: str) -> GpuSample:
        if not self._p.gpu:
            raise NotAvailable("no GPU")
        if gpu_id and gpu_id != GPU.id:
            raise NotFound(f"GPU {gpu_id} is not there")
        n = self._t.tick()
        usage = wave(n, *self._p.gpu, period=23)
        temp = wave(n, *self._p.gpu_temp, period=31)
        fan = wave(n, *self._p.gpu_fan, period=29)
        return GpuSample(
            GPU, usage, int(24 * GB * (0.11 + usage / 130)), 24 * GB, temp, fan, fan / 30, 20 + usage * 4.3, 450.0,
            210 + usage * 25,
        )  # fmt: skip


CHIP, CPU, CARD = "Nuvoton NCT6798D", "Intel Core i9-14900KF", "NVIDIA GeForce RTX 4090"
SENSORS = (
    SensorInfo("/lpc/nct6798d/0/fan/1", "Fan #1", FAN, CHIP),
    SensorInfo("/lpc/nct6798d/0/fan/2", "Fan #2", FAN, CHIP),
    SensorInfo("/intelcpu/0/temperature/0", "CPU Package", TEMPERATURE, CPU, CPU_TEMPERATURE),
    SensorInfo("/lpc/nct6798d/0/temperature/0", "Motherboard", TEMPERATURE, CHIP),
    SensorInfo("/gpu-nvidia/0/temperature/0", "GPU Core", TEMPERATURE, CARD, GPU_TEMPERATURE),
)


@dataclass
class SimulatedSensors:
    """LibreHardwareMonitor-like fans and temperatures; `offline` makes it stop answering."""

    p: Profile
    ticker: _Ticker
    offline: bool = False

    def read(self) -> SensorSnapshot:
        if self.offline:
            raise SourceOffline("the simulated sensor source does not answer")
        n = self.ticker.tick()
        sensors = SENSORS
        cpu_temp = wave(n, *self.p.cpu_temp, period=19)
        values = {
            sensors[0].id: 900 + cpu_temp * 6,
            sensors[1].id: 700 + cpu_temp * 5,
            sensors[2].id: cpu_temp,
            sensors[3].id: 30 + cpu_temp / 10,
            sensors[4].id: wave(n, *self.p.gpu_temp, period=31),
        }
        return SensorSnapshot(sensors, values, "simulated LibreHardwareMonitor")


def simulated_machine(scenario: str = "1") -> Machine:
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown simulator scenario {scenario!r}; use one of {', '.join(SCENARIOS)}")
    p = profile(scenario)
    ticker = _Ticker()
    sensors = SimulatedSensors(p, _Ticker())

    def sensor_source(options: SensorOptions) -> SimulatedSensors:
        if not p.sensors:
            raise NotAvailable("no sensor source in this simulation")
        return sensors

    return Machine(
        platform="simulator",
        cpu=SimulatedCpu(p, ticker),
        memory=SimulatedMemory(p, ticker),
        disks=SimulatedDisks(p, ticker),
        network=SimulatedNetwork(p, ticker),
        gpus=SimulatedGpus(p, ticker),
        sensors=sensor_source,
        sources={
            family: f"simulator ({scenario})" for family in ("cpu", "memory", "gpu", "disk", "network", "sensors")
        },
    )
