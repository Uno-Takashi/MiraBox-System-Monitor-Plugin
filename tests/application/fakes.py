"""In-memory fakes of the application's ports: no psutil, PDH, NVML, SMC or LibreHardwareMonitor, no threads."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from system_monitor.application.ports import Machine, SensorOptions
from system_monitor.domain.errors import NotFound
from system_monitor.domain.samples import (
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

GIB = 1024**3

RTX = GpuInfo("nvml:GPU-1", "NVIDIA GeForce RTX 4090")
C_DRIVE = VolumeInfo("C:\\", "C:", system=True)
D_DRIVE = VolumeInfo("D:\\", "D:")
ETHERNET = AdapterInfo("eth0", "Ethernet")
FAN1 = SensorInfo("/lpc/nct6798d/0/fan/1", "Fan #1", "fan", "Nuvoton NCT6798D")
PACKAGE = SensorInfo(
    "/intelcpu/0/temperature/0", "CPU Package", "temperature", "Intel Core i9-14900KF", "cpu.temperature"
)
SNAPSHOT = SensorSnapshot((PACKAGE, FAN1), {FAN1.id: 1250.0, PACKAGE.id: 45.5}, "LibreHardwareMonitor 0.9.6")


def _give(result: Any) -> Any:
    if isinstance(result, BaseException):
        raise result
    return result


class Script:
    """A read that gives its results in turn (raising the exceptions), then keeps giving the last; counts calls."""

    def __init__(self, *results: Any):
        self.results = list(results)
        self.calls = 0

    def __call__(self) -> Any:
        self.calls += 1
        return _give(self.results.pop(0) if len(self.results) > 1 else self.results[0])


class FakeCpu:
    def __init__(self, sample: CpuSample | Exception | None = None):
        self.sample = sample if sample is not None else CpuSample(usage=10.0)
        self.reads = 0

    def read(self) -> CpuSample:
        self.reads += 1
        return _give(self.sample)


class FakeMemory:
    def __init__(self, sample: MemorySample | Exception | None = None):
        self.sample = sample if sample is not None else MemorySample(16 * GIB, 4 * GIB, 25.0)
        self.reads = 0

    def read(self) -> MemorySample:
        self.reads += 1
        return _give(self.sample)


class _Instances:
    """A gateway of several instances: the list, and each one's sample (or exception); NotFound for others."""

    def __init__(self, items: list, samples: dict[str, Any]):
        self.items = list(items)
        self.samples = dict(samples)
        self.fail: Exception | None = None  # raised by the list
        self.reads: list[str] = []

    def _list(self) -> list:
        return list(_give(self.fail) if self.fail else self.items)

    def read(self, instance: str) -> Any:
        self.reads.append(instance)
        if instance not in self.samples:
            raise NotFound(f"{instance} is not there")
        return _give(self.samples[instance])


class FakeDisks(_Instances):
    def __init__(self, *volumes: VolumeInfo):
        volumes = volumes or (C_DRIVE, D_DRIVE)
        super().__init__(list(volumes), {"": DiskSample(volumes[0])} | {v.id: DiskSample(v) for v in volumes})

    def volumes(self) -> list[VolumeInfo]:
        return self._list()


class FakeNetwork(_Instances):
    def __init__(self, *adapters: AdapterInfo):
        adapters = adapters or (ETHERNET,)
        everything = AdapterInfo("", "All adapters")
        super().__init__(list(adapters), {"": NetworkSample(everything)} | {a.id: NetworkSample(a) for a in adapters})

    def adapters(self) -> list[AdapterInfo]:
        return self._list()


class FakeGpus(_Instances):
    def __init__(self, *gpus: GpuInfo):
        gpus = gpus or (RTX,)
        super().__init__(list(gpus), {"": GpuSample(gpus[0])} | {g.id: GpuSample(g) for g in gpus})

    def gpus(self) -> list[GpuInfo]:
        return self._list()


class FakeSensors:
    """The SensorFactory port; the gateway it builds (itself) reads `snapshot`. Counts the builds and the reads."""

    def __init__(self, snapshot: SensorSnapshot | Exception = SNAPSHOT):
        self.snapshot = snapshot
        self.fail: Exception | None = None  # raised by the factory (no source: NoAccess, NotAvailable)
        self.built: list[SensorOptions] = []
        self.reads = 0

    def __call__(self, options: SensorOptions) -> FakeSensors:
        self.built.append(options)
        return _give(self.fail) if self.fail else self

    def read(self) -> SensorSnapshot:
        self.reads += 1
        return _give(self.snapshot)


def make_machine(**parts: Any) -> Machine:
    """A Machine over the fakes (any of them replaced by keyword)."""
    defaults: dict[str, Any] = {
        "cpu": FakeCpu(),
        "memory": FakeMemory(),
        "disks": FakeDisks(),
        "network": FakeNetwork(),
        "gpus": FakeGpus(),
        "sensors": FakeSensors(),
    }
    return Machine("simulator", **(defaults | parts))


class FakeScheduler:
    """The Scheduler port: the intervals set, and every call in order."""

    def __init__(self):
        self.intervals: dict[str, tuple[float, Callable[[], None]]] = {}
        self.calls: list[tuple] = []

    def set_interval(self, key: str, delay_ms: float, callback: Callable[[], None]) -> None:
        self.intervals[key] = (delay_ms, callback)
        self.calls.append(("set", key, delay_ms))

    def clear_interval(self, key: str) -> None:
        self.intervals.pop(key, None)
        self.calls.append(("clear", key))

    def tick(self, key: str) -> None:
        """What the timer does when an interval elapses."""
        self.intervals[key][1]()


class RecordingLog:
    def __init__(self):
        self.lines: list[tuple[str, str]] = []

    def info(self, message: str) -> None:
        self.lines.append(("info", message))

    def warning(self, message: str) -> None:
        self.lines.append(("warning", message))

    def error(self, message: str) -> None:
        self.lines.append(("error", message))


class BrokenLog(RecordingLog):
    def error(self, message: str) -> None:
        raise OSError("the log file is gone")


class Jobs:
    """A task runner that keeps the jobs until `run()`, so the tests decide when background work happens."""

    def __init__(self):
        self.queue: list[Callable[[], None]] = []

    def __call__(self, job: Callable[[], None]) -> None:
        self.queue.append(job)

    def run(self) -> None:
        while self.queue:
            self.queue.pop(0)()

    def run_one(self) -> None:
        self.queue.pop(0)()
