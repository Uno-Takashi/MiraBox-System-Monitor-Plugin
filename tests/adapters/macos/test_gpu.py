"""The macOS GPU gateway (adapters/macos/gpu.py) on a fake IORegistry and SMC."""

import pytest

from system_monitor.adapters.macos.gpu import MacGpus
from system_monitor.adapters.macos.iokit import IOKit
from system_monitor.adapters.macos.smc import Smc
from system_monitor.domain.errors import NotAvailable, NotFound
from system_monitor.domain.samples import GpuInfo, GpuSample

from . import APPLE_GPU, IO_ERROR, Entry, apple_smc, rig

M2 = GpuInfo("apple", "Apple M2 Pro")


def agx(utilization=37):
    stats = {"Device Utilization %": utilization, "Renderer Utilization %": 30, "In use system memory": 1 << 30}
    properties = {"model": "Apple M2 Pro", "IOClass": "AGXAcceleratorG14X", "PerformanceStatistics": stats}
    return Entry("AGXAcceleratorG14X", properties)


def apple(*accelerators):
    smc_fake, smc_entries = apple_smc()
    io, fake, cf = rig({"IOAccelerator": list(accelerators), "AppleSMC": smc_entries})
    smc = Smc(io, apple_silicon=True)
    return MacGpus(io, smc), fake, cf, smc


def test_apple_silicon():
    gpus, fake, cf, _ = apple(agx())
    assert gpus.gpus() == [M2]
    sample = gpus.read("")
    assert sample == GpuSample(M2, usage=37.0, temperature=pytest.approx(APPLE_GPU))
    assert sample.memory_used is None and sample.fan_rpm is None and sample.power_w is None
    assert gpus.read("apple").usage == 37.0
    assert fake.property_reads.count(("AGXAcceleratorG14X", "model")) == 1  # named once
    assert cf.owned == set() and set(fake.objects) == set()


def test_the_busiest_accelerator_counts():
    idle = agx(0)
    no_stats = Entry("AGXFirmware", {"model": "firmware"})
    gpus, *_ = apple(no_stats, idle, agx(64))
    assert gpus.read("").usage == 64.0
    gpus, *_ = apple(agx(150))
    assert gpus.read("").usage == 100.0  # capped


def test_another_gpu_is_not_found():
    gpus, *_ = apple(agx())
    with pytest.raises(NotFound):
        gpus.read("nvidia:0")


def test_no_accelerator():
    gpus, *_ = apple(Entry("AGXFirmware"))
    assert gpus.gpus() == []
    with pytest.raises(NotAvailable):
        gpus.read("")


def test_without_iokit():
    def loader(path):
        raise OSError("not a Mac")

    gpus = MacGpus(IOKit(loader=loader))
    assert gpus.gpus() == []
    with pytest.raises(NotAvailable):
        gpus.read("")


def intel_mac(entry):
    io, fake, _ = rig({"IOAccelerator": [entry]})
    return MacGpus(io)  # no SMC reader


def test_intel_and_amd_drivers():
    amd = Entry(
        "AMDRadeonX6000_AMDNavi14GraphicsAccelerator",
        {
            "IOClass": "AMDRadeonX6000_AMDNavi14GraphicsAccelerator",
            "model": b"AMD Radeon Pro 5500M\x00",
            "PerformanceStatistics": {"GPU Activity(%)": 12, "Temperature(C)": 51},
        },
    )
    assert intel_mac(amd).read("") == GpuSample(GpuInfo("apple", "AMD Radeon Pro 5500M"), usage=12.0, temperature=51.0)


@pytest.mark.parametrize(
    ("io_class", "name"),
    [
        ("AMDRadeonX5000_AMDBaffinGraphicsAccelerator", "AMD GPU"),
        ("IntelAccelerator", "Intel GPU"),
        ("nvAccelerator", "NVIDIA GPU"),
        ("AGXAcceleratorG13G", "Apple GPU"),
        (None, "Apple GPU"),
    ],
)
def test_names_without_a_model(io_class, name):
    properties = {"PerformanceStatistics": {"GPU Activity(%)": 1}}
    if io_class:
        properties["IOClass"] = io_class
    assert intel_mac(Entry("accelerator", properties)).gpus() == [GpuInfo("apple", name)]


def test_name_from_the_statistics():
    entry = Entry("accelerator", {"PerformanceStatistics": {"model": "Apple M1", "Device Utilization %": 5}})
    assert intel_mac(entry).gpus() == [GpuInfo("apple", "Apple M1")]


def test_values_that_are_not_usable():
    stats = {"Device Utilization %": True, "GPU Activity(%)": "busy", "Temperature(C)": 0}
    gpus = intel_mac(Entry("accelerator", {"PerformanceStatistics": stats}))
    sample = gpus.read("")
    assert sample.usage is None and sample.temperature is None


def test_temperature_from_the_driver_when_the_smc_fails():
    stats = {"Device Utilization %": 20, "Temperature(C)": 48.5}
    gpus, fake, _, smc = apple(Entry("accelerator", {"PerformanceStatistics": stats}))
    fake.open_status = IO_ERROR
    assert gpus.read("").temperature == 48.5
