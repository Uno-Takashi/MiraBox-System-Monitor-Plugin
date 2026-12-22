"""The Windows GPU gateway (adapters/windows/gpu.py): NVML for NVIDIA, DXGI + PDH + D3DKMT for the others."""

from dataclasses import replace

import pytest

from system_monitor.adapters.nvidia.nvml import NvmlGpus
from system_monitor.adapters.windows.d3dkmt import AdapterPerf, D3dkmt
from system_monitor.adapters.windows.dxgi import VENDOR_NVIDIA, Dxgi, DxgiAdapter
from system_monitor.adapters.windows.gpu import GPU_COUNTERS, WindowsGpus, dedicated_usage, engine_usage
from system_monitor.adapters.windows.pdh import CounterSet
from system_monitor.domain.errors import NotAvailable, NotFound, SourceOffline
from system_monitor.domain.samples import GpuInfo, GpuSample

from .fakes import Clock, FakeDxgi, FakeFactory, FakeGdi32, FakePdh

GIB = 1 << 30
RTX_LUID = (0, 0x15F14)
AMD_LUID = (0, 0x2A000)
IGPU_LUID = (0, 0x16A00)
RTX = DxgiAdapter("NVIDIA GeForce RTX 4090", RTX_LUID, VENDOR_NVIDIA, 0x2684, 24 * GIB)
AMD = DxgiAdapter("AMD Radeon RX 7900 XTX", AMD_LUID, 0x1002, 0x744C, 24 * GIB + 1)
IGPU = DxgiAdapter("Intel(R) UHD Graphics 770", IGPU_LUID, 0x8086, 0xA780, 128 << 20)
NV_INFO = GpuInfo("nvml:GPU-1fa8a5d0-2483-bf54-8917-2e28221a0d7c", "NVIDIA GeForce RTX 4090")
ENGINE = "\\GPU Engine(*)\\Utilization Percentage"
DEDICATED = "\\GPU Adapter Memory(*)\\Dedicated Usage"


def engine(pid: int, luid: tuple[int, int], eng: int, kind: str) -> str:
    return f"pid_{pid}_luid_0x{luid[0]:08X}_0x{luid[1]:08X}_phys_0_eng_{eng}_engtype_{kind}"


class StubNvml:
    def __init__(self, infos=(NV_INFO,), sample: GpuSample | None = None, error: Exception | None = None):
        self.infos = list(infos)
        self.sample = sample or GpuSample(NV_INFO, 2.0, 2716 << 20, 24564 << 20, 37.0, None, 0.0, 20.9, 450.0, 210.0)
        self.error = error
        self.reads: list[str] = []

    def gpus(self):
        if self.error is not None:
            raise self.error
        return self.infos

    def read(self, gpu_id):
        self.reads.append(gpu_id)
        if not self.infos:
            raise NotAvailable("no NVIDIA GPU")
        return self.sample


class StubDxgi:
    def __init__(self, adapters):
        self.list = list(adapters)
        self.calls = 0

    def adapters(self):
        self.calls += 1
        if isinstance(self.list, Exception):
            raise self.list
        return self.list


class StubD3dkmt:
    def __init__(self, perf=None, error=None):
        self.perf = perf if perf is not None else {RTX_LUID: AdapterPerf(RTX_LUID, 36.4, 0.0, 4.6)}
        self.error = error
        self.reads = 0

    def read(self):
        self.reads += 1
        if self.error is not None:
            raise self.error
        return self.perf


class StubCounters:
    def __init__(self, values=None, error=None):
        self.values, self.error = values, error

    def read(self):
        if self.error is not None:
            raise self.error
        return self.values


def counters(engines=None, dedicated=None) -> StubCounters:
    return StubCounters({"engine": engines or {}, "dedicated": dedicated or {}})


def make(nvml=None, adapters=(RTX,), d3dkmt=None, values=None, clock=None) -> WindowsGpus:
    return WindowsGpus(
        nvml=nvml if nvml is not None else StubNvml(),
        dxgi=StubDxgi(adapters),
        counters=values if values is not None else counters(),
        d3dkmt=d3dkmt if d3dkmt is not None else StubD3dkmt(),
        clock=clock or Clock(),
    )


def test_engine_usage_like_task_manager():
    instances = {
        engine(10716, RTX_LUID, 0, "3D"): 20.0,
        engine(4321, RTX_LUID, 0, "3D"): 8.4,
        engine(10716, RTX_LUID, 10, "Copy"): 3.0,
        engine(10716, RTX_LUID, 4, "VideoDecode"): 30.0,
        engine(500, AMD_LUID, 0, "3D"): 70.0,
        engine(501, AMD_LUID, 0, "3D"): 45.0,
        "_Total": 99.0,
    }
    usage = engine_usage(instances)
    assert usage[RTX_LUID] == 30.0  # the busiest engine type (3D 28.4, VideoDecode 30)
    assert usage[AMD_LUID] == 100.0  # capped
    assert engine_usage({}) == {}


def test_dedicated_usage_sums_the_physical_parts():
    used = dedicated_usage(
        {
            "luid_0x00000000_0x00015F14_phys_0": 2424504320.0,
            "luid_0x00000000_0x00015F14_phys_1": 1000.0,
            "luid_0x00000000_0x00018DA9_phys_0": 0.0,
            "odd": 5.0,
        }
    )
    assert used == {RTX_LUID: 2424505320, (0, 0x18DA9): 0}


def test_lists_nvidia_first_then_the_others_by_memory():
    gpus = make(adapters=(IGPU, RTX, AMD))
    assert gpus.gpus() == [NV_INFO, GpuInfo("dxgi:1002:744C:00000000:00", AMD.name), GpuInfo(IGPU.id, IGPU.name)]


def test_without_nvml_the_nvidia_adapter_is_listed_through_dxgi():
    gpus = make(nvml=StubNvml(infos=()), adapters=(IGPU, RTX))
    assert gpus.gpus() == [GpuInfo(RTX.id, RTX.name), GpuInfo(IGPU.id, IGPU.name)]
    assert make(nvml=StubNvml(error=RuntimeError("nvml")), adapters=(RTX,)).gpus() == [GpuInfo(RTX.id, RTX.name)]


def test_nvidia_reads_add_the_fan_rpm_from_d3dkmt():
    nvml = StubNvml()
    sample = make(nvml=nvml).read("")
    assert sample.fan_rpm == 0.0 and sample.fan_percent == 0.0 and sample.temperature == 37.0
    assert sample.power_w == 20.9 and nvml.reads == [""]
    assert make().read(NV_INFO.id).fan_rpm == 0.0


def test_nvidia_reads_take_the_d3dkmt_temperature_when_nvml_has_none():
    nvml = StubNvml(sample=GpuSample(NV_INFO, usage=5.0))
    sample = make(nvml=nvml).read(NV_INFO.id)
    assert sample.temperature == 36.4 and sample.fan_rpm == 0.0 and sample.usage == 5.0


def test_nvidia_reads_without_a_match_stay_as_they_are():
    base = StubNvml().sample
    two = StubNvml(infos=(NV_INFO, GpuInfo("nvml:GPU-2", "NVIDIA RTX A2000")))
    assert make(nvml=two).read("") == base  # which adapter is which is not known
    assert make(adapters=(RTX, RTX)).read("") == base
    assert make(adapters=(AMD,)).read("") == base
    assert make(d3dkmt=StubD3dkmt({})).read("") == base
    assert make(d3dkmt=StubD3dkmt(error=OSError("gdi32"))).read("") == base
    full = GpuSample(NV_INFO, temperature=40.0, fan_rpm=1200.0)
    d3dkmt = StubD3dkmt()
    assert make(nvml=StubNvml(sample=full), d3dkmt=d3dkmt).read("") == full
    assert d3dkmt.reads == 0  # nothing to add


def test_other_adapters_through_pdh_and_d3dkmt():
    amd_perf = {AMD_LUID: AdapterPerf(AMD_LUID, 51.5, 1100.0, 30.0)}
    values = counters(
        {engine(1, AMD_LUID, 0, "3D"): 28.4, engine(2, AMD_LUID, 1, "Compute"): 3.0, engine(3, RTX_LUID, 0, "3D"): 9},
        {"luid_0x00000000_0x0002A000_phys_0": 2.41e9},
    )
    gpus = make(nvml=StubNvml(infos=()), adapters=(IGPU, AMD), d3dkmt=StubD3dkmt(amd_perf), values=values)
    assert gpus.read("") == GpuSample(
        GpuInfo(AMD.id, AMD.name),
        usage=28.4,
        memory_used=2410000000,
        memory_total=AMD.dedicated_memory,
        temperature=51.5,
        fan_rpm=1100.0,
    )
    idle = gpus.read(IGPU.id)  # engines are ready, none for this adapter: 0 %
    assert idle.usage == 0.0 and idle.memory_used is None and idle.temperature is None and idle.fan_rpm is None


def test_other_adapters_before_the_counters_are_ready_or_when_parts_fail():
    gpus = make(nvml=StubNvml(infos=()), adapters=(AMD,), values=counters())
    sample = gpus.read(AMD.id)
    assert sample.usage is None and sample.memory_used is None and sample.memory_total == AMD.dedicated_memory
    broken = make(nvml=StubNvml(infos=()), adapters=(AMD,), values=StubCounters(error=ValueError("bug")))
    assert broken.read("").usage is None
    no_memory = DxgiAdapter("Virtual", (0, 1), 0x1234, 1, 0)
    assert make(nvml=StubNvml(infos=()), adapters=(no_memory,)).read("").memory_total is None


def test_unknown_ids_and_no_gpu():
    gpus = make(adapters=(AMD,))
    with pytest.raises(NotFound):
        gpus.read("pci:0000:01:00.0")
    with pytest.raises(NotFound):
        gpus.read("luid:00000000_00000001")
    with pytest.raises(NotAvailable):
        make(nvml=StubNvml(infos=()), adapters=()).read("")
    with pytest.raises(NotAvailable):  # an NVIDIA id while NVML is gone
        make(nvml=StubNvml(infos=()), adapters=()).read(NV_INFO.id)


def test_the_adapter_list_is_cached_and_read_again_for_an_unknown_id():
    clock = Clock()
    dxgi = StubDxgi([IGPU])
    gpus = WindowsGpus(StubNvml(infos=()), dxgi, counters(), StubD3dkmt(), clock)
    gpus.gpus()
    gpus.read("")
    assert dxgi.calls == 1
    dxgi.list = [IGPU, AMD]  # plugged in
    assert gpus.read(AMD.id).gpu.name == AMD.name
    assert dxgi.calls == 2
    clock.advance(WindowsGpus.cache_seconds)
    gpus.gpus()
    assert dxgi.calls == 3
    dxgi.list = RuntimeError("dxgi")
    clock.advance(WindowsGpus.cache_seconds)
    assert gpus.gpus() == []


def test_nvml_errors_reach_the_caller():
    class Offline(StubNvml):
        def read(self, gpu_id):
            raise SourceOffline("driver restarting")

    with pytest.raises(SourceOffline):
        make(nvml=Offline()).read("")


def test_default_parts_use_the_given_loaders():
    fake_pdh = FakePdh({ENGINE: {}, DEDICATED: {"luid_0x00000000_0x0002A000_phys_0": 1.0}})
    gpus = WindowsGpus(
        clock=Clock(),
        pdh_loader=lambda: fake_pdh,
        dxgi_loader=lambda: FakeDxgi(FakeFactory([])),
        gdi32_loader=lambda: FakeGdi32([]),
    )
    assert isinstance(gpus._nvml, NvmlGpus) and isinstance(gpus._dxgi, Dxgi)
    assert isinstance(gpus._counters, CounterSet) and gpus._counters.counters == GPU_COUNTERS
    assert isinstance(gpus._d3dkmt, D3dkmt)
    assert gpus._counters.read()["dedicated"] == {"luid_0x00000000_0x0002A000_phys_0": 1.0}
    assert gpus._dxgi.adapters() == [] and gpus._d3dkmt.read() == {}


def test_a_saved_gpu_is_found_again_after_windows_restarted():
    """The LUID changes at every start of Windows: the saved dxgi: id finds the card under its new LUID, and an old
    luid: id still works while the LUID is the same."""
    before = make(adapters=(AMD,), values=counters())
    saved = before.gpus()[-1].id
    assert saved.startswith("dxgi:") and before.read(saved).gpu.id == saved
    assert before.read(AMD.luid_id).gpu.name == AMD.name  # an id stored by an earlier build
    rebooted = replace(AMD, luid=(0, 0x7777))
    after = make(adapters=(rebooted,), values=counters())
    assert after.read(saved).gpu == GpuInfo(saved, AMD.name)
    with pytest.raises(NotFound):
        after.read(AMD.luid_id)  # the old LUID is gone
