"""The NVML gateway (adapters/nvidia/nvml.py) over a fake pynvml module."""

import builtins
import threading
import time

import pytest

from system_monitor.adapters.nvidia.nvml import NvmlGpus
from system_monitor.domain.errors import NotAvailable, NotFound, SourceOffline
from system_monitor.domain.samples import GpuInfo, GpuSample

UNINITIALIZED, NOT_SUPPORTED, DRIVER_NOT_LOADED, LIBRARY_NOT_FOUND, GPU_IS_LOST = 1, 3, 9, 12, 15
UUID = "GPU-1fa8a5d0-2483-bf54-8917-2e28221a0d7c"
RTX = GpuInfo("nvml:" + UUID, "NVIDIA GeForce RTX 4090")


class NVMLError(Exception):
    def __init__(self, value):
        super().__init__(f"NVML error {value}")
        self.value = value


class Utilization:
    def __init__(self, gpu, memory=0):
        self.gpu, self.memory = gpu, memory


class Memory:
    def __init__(self, used, total):
        self.used, self.total, self.free = used, total, total - used


class FakeGpu:
    def __init__(self, uuid=UUID, name="NVIDIA GeForce RTX 4090", raw=False):
        """The development PC's card at idle. `raw`: names and UUIDs as bytes (older nvidia-ml-py)."""
        self.uuid, self.name, self.raw = uuid, name, raw
        self.fields = {
            "utilization": Utilization(2),
            "memory": Memory(2716 << 20, 24564 << 20),
            "temperature": 37,
            "fan": 0,
            "power": 20900,
            "limit": 450000,
            "clock": 210,
        }
        self.errors: dict[str, int] = {}


class FakeNvml:
    """pynvml: the functions NvmlGpus calls, each checking that no other NVML call runs at the same time."""

    NVMLError = NVMLError
    NVML_TEMPERATURE_GPU = 0
    NVML_CLOCK_GRAPHICS = 0

    def __init__(self, gpus):
        self.gpus = list(gpus)
        self.init_error: int | None = None
        self.count_error: int | None = None
        self.shutdown_error: int | None = None
        self.inits = self.shutdowns = 0
        self.calls: list[str] = []
        self._busy = threading.Lock()
        self.delay = 0.0

    def _call(self, name, gpu=None, field=None):
        assert self._busy.acquire(blocking=False), "two NVML calls at once"
        try:
            time.sleep(self.delay)
            self.calls.append(name)
            if gpu is not None and field in gpu.errors:
                raise NVMLError(gpu.errors[field])
            return gpu.fields[field] if gpu is not None and field else None
        finally:
            self._busy.release()

    def nvmlInit(self):
        self._call("init")
        if self.init_error is not None:
            raise NVMLError(self.init_error)
        self.inits += 1

    def nvmlShutdown(self):
        self._call("shutdown")
        self.shutdowns += 1
        if self.shutdown_error is not None:
            raise NVMLError(self.shutdown_error)

    def nvmlDeviceGetCount(self):
        self._call("count")
        if self.count_error is not None:
            raise NVMLError(self.count_error)
        return len(self.gpus)

    def nvmlDeviceGetHandleByIndex(self, index):
        self._call("handle")
        return self.gpus[index]

    def nvmlDeviceGetUUID(self, gpu):
        self._call("uuid")
        return gpu.uuid.encode() if gpu.raw else gpu.uuid

    def nvmlDeviceGetName(self, gpu):
        self._call("name")
        return gpu.name.encode() if gpu.raw else gpu.name

    def nvmlDeviceGetUtilizationRates(self, gpu):
        return self._call("utilization", gpu, "utilization")

    def nvmlDeviceGetMemoryInfo(self, gpu):
        return self._call("memory", gpu, "memory")

    def nvmlDeviceGetTemperature(self, gpu, sensor):
        assert sensor == self.NVML_TEMPERATURE_GPU
        return self._call("temperature", gpu, "temperature")

    def nvmlDeviceGetFanSpeed(self, gpu):
        return self._call("fan", gpu, "fan")

    def nvmlDeviceGetPowerUsage(self, gpu):
        return self._call("power", gpu, "power")

    def nvmlDeviceGetEnforcedPowerLimit(self, gpu):
        return self._call("limit", gpu, "limit")

    def nvmlDeviceGetClockInfo(self, gpu, kind):
        assert kind == self.NVML_CLOCK_GRAPHICS
        return self._call("clock", gpu, "clock")


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_lists_and_reads_the_probed_card():
    nvml = FakeNvml([FakeGpu()])
    gpus = NvmlGpus(nvml)
    assert gpus.gpus() == [RTX]
    assert gpus.read("") == GpuSample(
        gpu=RTX,
        usage=2.0,
        memory_used=2716 << 20,
        memory_total=24564 << 20,
        temperature=37.0,
        fan_percent=0.0,
        power_w=20.9,
        power_limit_w=450.0,
        clock_mhz=210.0,
    )
    assert gpus.read(RTX.id).gpu == RTX
    assert nvml.inits == 1  # once


def test_several_gpus_and_byte_strings():
    nvml = FakeNvml([FakeGpu(), FakeGpu("GPU-2", "NVIDIA RTX A2000", raw=True)])
    gpus = NvmlGpus(nvml)
    assert gpus.gpus() == [RTX, GpuInfo("nvml:GPU-2", "NVIDIA RTX A2000")]
    assert gpus.read("nvml:GPU-2").gpu.name == "NVIDIA RTX A2000"
    with pytest.raises(NotFound):
        gpus.read("nvml:GPU-gone")


def test_an_unsupported_field_is_none_and_the_others_still_come_back():
    card = FakeGpu()
    card.errors = {"fan": NOT_SUPPORTED, "memory": NOT_SUPPORTED, "utilization": 999}
    sample = NvmlGpus(FakeNvml([card])).read("")
    assert sample.fan_percent is None and sample.memory_used is None and sample.memory_total is None
    assert sample.usage is None and sample.temperature == 37.0 and sample.power_w == 20.9


@pytest.mark.parametrize("code", [GPU_IS_LOST, UNINITIALIZED, DRIVER_NOT_LOADED])
def test_a_lost_device_is_offline_and_nvml_starts_again(code):
    card = FakeGpu()
    nvml = FakeNvml([card])
    gpus = NvmlGpus(nvml)
    gpus.read("")
    card.errors = {"temperature": code}
    with pytest.raises(SourceOffline):
        gpus.read("")
    assert nvml.shutdowns == 1
    card.errors = {}
    assert gpus.read("").temperature == 37.0
    assert nvml.inits == 2


def test_nvml_failing_to_start_again_is_offline_not_missing():
    card = FakeGpu()
    nvml = FakeNvml([card])
    clock = Clock()
    gpus = NvmlGpus(nvml, clock)
    gpus.read("")
    card.errors = {"utilization": GPU_IS_LOST}
    nvml.shutdown_error = UNINITIALIZED  # shutting down fails too: ignored
    with pytest.raises(SourceOffline):
        gpus.read("")
    nvml.init_error = DRIVER_NOT_LOADED
    with pytest.raises(SourceOffline):  # the driver is restarting
        gpus.read("")
    assert gpus.gpus() == []
    nvml.init_error = None
    card.errors = {}
    assert gpus.read("").usage == 2.0  # retried at once, no waiting


def test_no_nvml_is_not_available_and_retried_later():
    nvml = FakeNvml([FakeGpu()])
    nvml.init_error = LIBRARY_NOT_FOUND
    clock = Clock()
    gpus = NvmlGpus(nvml, clock)
    with pytest.raises(NotAvailable):
        gpus.read("")
    assert gpus.gpus() == []
    nvml.init_error = None
    clock.now += 10
    with pytest.raises(NotAvailable):
        gpus.read("")
    assert nvml.calls.count("init") == 1  # not tried again yet
    clock.now += NvmlGpus.retry_seconds
    assert gpus.read("").usage == 2.0


def test_no_gpu_is_not_available_and_nvml_is_shut_down():
    nvml = FakeNvml([])
    gpus = NvmlGpus(nvml, Clock())
    with pytest.raises(NotAvailable, match="no NVIDIA GPU"):
        gpus.read("")
    assert nvml.inits == nvml.shutdowns == 1


def test_a_failure_while_listing_shuts_nvml_down():
    nvml = FakeNvml([FakeGpu()])
    nvml.count_error = 999
    gpus = NvmlGpus(nvml, Clock())
    assert gpus.gpus() == []
    assert nvml.inits == nvml.shutdowns == 1


def test_one_nvml_call_at_a_time():
    nvml = FakeNvml([FakeGpu(), FakeGpu("GPU-2")])
    nvml.delay = 0.001
    gpus = NvmlGpus(nvml)
    errors = []

    def work(gpu_id):
        try:
            for _ in range(5):
                gpus.read(gpu_id)
        except Exception as e:  # pragma: no cover - shown by the assertion below
            errors.append(e)

    threads = [threading.Thread(target=work, args=(i,)) for i in ("", "nvml:GPU-2", "", "nvml:GPU-2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_pynvml_is_imported_lazily(monkeypatch):
    import sys
    import types

    fake = types.ModuleType("pynvml")
    nvml = FakeNvml([FakeGpu()])
    for name in dir(nvml):
        if not name.startswith("_"):
            setattr(fake, name, getattr(nvml, name))
    monkeypatch.setitem(sys.modules, "pynvml", fake)
    assert NvmlGpus().gpus() == [RTX]


def test_without_pynvml_there_is_no_nvidia_gpu(monkeypatch):
    real_import = builtins.__import__

    def no_pynvml(name, *args, **kwargs):
        if name == "pynvml":
            raise ImportError("No module named 'pynvml'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pynvml)
    gpus = NvmlGpus(clock=Clock())
    assert gpus.gpus() == []
    with pytest.raises(NotAvailable, match="not installed"):
        gpus.read("")
