"""One reading of each source, as plain values. `None` means "this source cannot tell" (a metric shown as N/A).

Sizes are bytes, rates bytes per second, temperatures degrees Celsius, clocks MHz, power watts.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CpuSample:
    usage: float | None = None  # time-based usage, % (psutil; Windows "% Processor Time")
    utility: float | None = None  # Task Manager's "% Processor Utility" (Windows only; may exceed 100 in turbo)
    core_max: float | None = None  # the busiest logical CPU, %
    clock_mhz: float | None = None  # the current average clock
    cores: int | None = None  # logical CPUs


@dataclass(frozen=True)
class MemorySample:
    total: int
    used: int
    percent: float
    swap_percent: float | None = None


@dataclass(frozen=True)
class VolumeInfo:
    id: str  # what the setting stores: a mount point ("C:\\", "/", "/System/Volumes/Data")
    name: str  # what the control shows ("C:", "Data", "/")
    system: bool = False  # the volume the operating system runs from (the default)


@dataclass(frozen=True)
class DiskSample:
    volume: VolumeInfo
    total: int | None = None
    free: int | None = None
    used_percent: float | None = None
    activity: float | None = None  # % of time the drive under the volume was busy
    read_rate: float | None = None  # bytes per second (None until a second reading)
    write_rate: float | None = None
    temperature: float | None = None  # of the drive under the volume
    drive: str = ""  # that drive's name, when known ("Micron_3500_MTFDKBA2T0TGD")


@dataclass(frozen=True)
class AdapterInfo:
    id: str  # what the setting stores ("" = every physical adapter)
    name: str


@dataclass(frozen=True)
class NetworkSample:
    adapter: AdapterInfo
    down_rate: float | None = None  # bytes per second received (None until a second reading)
    up_rate: float | None = None  # bytes per second sent
    link_mbps: float | None = None  # the link speed, when known


@dataclass(frozen=True)
class GpuInfo:
    id: str  # what the setting stores
    name: str


@dataclass(frozen=True)
class GpuSample:
    gpu: GpuInfo
    usage: float | None = None  # %
    memory_used: int | None = None  # bytes of dedicated memory in use
    memory_total: int | None = None
    temperature: float | None = None
    fan_rpm: float | None = None
    fan_percent: float | None = None  # of the fan's maximum (NVML; may exceed 100)
    power_w: float | None = None
    power_limit_w: float | None = None
    clock_mhz: float | None = None


FAN = "fan"
TEMPERATURE = "temperature"
SENSOR_KINDS = (FAN, TEMPERATURE)

# A role says what a sensor stands for, so other actions can find it (the CPU action's temperature).
CPU_TEMPERATURE = "cpu.temperature"
GPU_TEMPERATURE = "gpu.temperature"


@dataclass(frozen=True)
class SensorInfo:
    id: str  # stable within its source ("/lpc/nct6798d/0/fan/1", "smc:F0Ac")
    name: str  # "Fan #1", "CPU Package"
    kind: str  # FAN or TEMPERATURE
    hardware: str = ""  # the chip or device it belongs to ("Nuvoton NCT6798D")
    role: str = ""  # CPU_TEMPERATURE, GPU_TEMPERATURE or ""


@dataclass(frozen=True)
class SensorSnapshot:
    sensors: tuple[SensorInfo, ...] = ()
    values: dict[str, float | None] = field(default_factory=dict)  # sensor id -> value (rpm or degrees)
    source: str = ""  # "LibreHardwareMonitor 0.9.6", "SMC"

    def find(self, sensor_id: str = "", role: str = "") -> SensorInfo | None:
        """The sensor with this id, else the first with this role, else (no id or role given) the first fan, else
        the first sensor."""
        if sensor_id:
            return next((s for s in self.sensors if s.id == sensor_id), None)
        if role:
            return next((s for s in self.sensors if s.role == role), None)
        return next((s for s in self.sensors if s.kind == FAN), self.sensors[0] if self.sensors else None)

    def value(self, sensor: SensorInfo) -> float | None:
        return self.values.get(sensor.id)

    def ordered(self) -> tuple[SensorInfo, ...]:
        """Fans first, then temperatures, each in the source's order (the order a knob steps through)."""
        return tuple(s for s in self.sensors if s.kind == FAN) + tuple(s for s in self.sensors if s.kind != FAN)
