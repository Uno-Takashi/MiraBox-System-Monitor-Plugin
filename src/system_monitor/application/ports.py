"""The ports: what the application needs from the outside, as protocols the adapters implement.

Every gateway only reads. A read raises a `domain.errors.MonitorError` for an expected failure (no such GPU, no
access, source offline); anything else counts as the source failing.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..domain.safety import LHM_DEFAULT_PORT
from ..domain.samples import (
    AdapterInfo,
    CpuSample,
    DiskSample,
    GpuInfo,
    GpuSample,
    MemorySample,
    NetworkSample,
    SensorSnapshot,
    VolumeInfo,
)


class CpuGateway(Protocol):
    def read(self) -> CpuSample:
        """Usage since the last call (the first call after start-up may give None for the usage)."""


class MemoryGateway(Protocol):
    def read(self) -> MemorySample: ...


class DiskGateway(Protocol):
    def volumes(self) -> list[VolumeInfo]:
        """The local volumes, the system volume first."""

    def read(self, volume_id: str) -> DiskSample:
        """Space, activity, rates and temperature of a volume ("" = the system volume). NotFound when it is gone."""


class NetworkGateway(Protocol):
    def adapters(self) -> list[AdapterInfo]:
        """The physical adapters that are up (not loopback or virtual switches)."""

    def read(self, adapter_id: str) -> NetworkSample:
        """Rates since the last call ("" = every physical adapter together). NotFound when it is gone."""


class GpuGateway(Protocol):
    def gpus(self) -> list[GpuInfo]: ...

    def read(self, gpu_id: str) -> GpuSample:
        """One GPU ("" = the first). NotAvailable when there is none, NotFound when that one is gone."""


class SensorGateway(Protocol):
    def read(self) -> SensorSnapshot:
        """Every fan and temperature the source reports. SourceOffline when it does not answer."""


@dataclass(frozen=True)
class SensorOptions:
    """Which sensor source an action may use. On Windows the only one is LibreHardwareMonitor, and only when the
    user turned it on (`lhm`); macOS (SMC) and Linux (psutil) need no option."""

    lhm: bool = False
    lhm_port: int = LHM_DEFAULT_PORT


SensorFactory = Callable[[SensorOptions], SensorGateway]  # raises NoAccess (or NotAvailable) when there is none


def no_sensors(options: SensorOptions) -> SensorGateway:  # pragma: no cover - replaced in every machine
    from ..domain.errors import NotAvailable

    raise NotAvailable("no sensor source on this system")


@dataclass
class Machine:
    """Everything the application reads, wired for one platform (or the simulator)."""

    platform: str  # "windows", "macos", "linux" or "simulator"
    cpu: CpuGateway
    memory: MemoryGateway
    disks: DiskGateway
    network: NetworkGateway
    gpus: GpuGateway
    sensors: SensorFactory = no_sensors
    sources: dict[str, str] = field(default_factory=dict)  # metric family -> where it comes from (for people)


class Scheduler(Protocol):
    """Repeating callbacks (the plugin's timer)."""

    def set_interval(self, key: str, delay_ms: float, callback: Callable[[], None]) -> None: ...

    def clear_interval(self, key: str) -> None: ...


class Log(Protocol):
    def info(self, message: str) -> None: ...

    def warning(self, message: str) -> None: ...

    def error(self, message: str) -> None: ...


class NullLog:
    """A Log that drops everything."""

    def info(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        pass

    def error(self, message: str) -> None:
        pass


TaskRunner = Callable[[Callable[[], None]], None]  # runs a job off the caller's thread (or right away, in tests)
