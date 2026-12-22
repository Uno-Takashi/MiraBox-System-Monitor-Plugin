"""The real Windows sources (PDH, D3DKMT, DXGI, the storage query, NVML) through the adapters, reads only.

Runs on Windows only (CI's Windows runner and a developer's machine). Nothing is written to any device: these are
the same queries Task Manager makes. A runner without a GPU or without drive temperatures passes with None values.
"""

import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows APIs")


def plausible_temperature(value: float | None) -> bool:
    return value is None or 5.0 < value < 110.0


def test_cpu_utility_and_clock():
    from system_monitor.adapters.windows import WindowsCpu

    cpu = WindowsCpu()
    cpu.read()
    time.sleep(1.0)
    sample = cpu.read()
    assert sample.cores and sample.cores > 0
    assert sample.usage is not None and 0 <= sample.usage <= 100
    assert sample.utility is not None and 0 <= sample.utility <= 200
    assert sample.clock_mhz is not None and 100 < sample.clock_mhz < 10000


def test_system_volume_activity_and_temperature():
    from system_monitor.adapters.system import PsutilDisks
    from system_monitor.adapters.windows import WindowsDriveStats

    disks = PsutilDisks("windows", drive_stats=WindowsDriveStats())
    volumes = disks.volumes()
    assert volumes and volumes[0].system and volumes[0].id.upper() == "C:\\"
    disks.read("")
    time.sleep(1.0)
    sample = disks.read("")
    assert sample.total and sample.free is not None and 0 <= sample.used_percent <= 100
    assert sample.activity is not None and 0 <= sample.activity <= 100
    assert sample.read_rate is not None and sample.read_rate >= 0 and sample.write_rate >= 0
    assert plausible_temperature(sample.temperature)
    assert isinstance(sample.drive, str)


def test_storage_query_of_the_first_drive():
    from system_monitor.adapters.windows.storage import StorageQuery

    info = StorageQuery().read(0)
    assert isinstance(info.product, str) and plausible_temperature(info.temperature)


def test_dxgi_d3dkmt_and_pdh_agree_on_adapters():
    from system_monitor.adapters.windows.d3dkmt import D3dkmt
    from system_monitor.adapters.windows.dxgi import BASIC_RENDER_DRIVER, Dxgi

    adapters = Dxgi().adapters()
    assert all(a.name and a.name != BASIC_RENDER_DRIVER for a in adapters)
    perf = D3dkmt().read()
    for reading in perf.values():
        assert plausible_temperature(reading.temperature)
        assert reading.fan_rpm is None or 0 <= reading.fan_rpm < 10000
    luids = {a.luid for a in adapters}
    assert all(luid in luids for luid, p in perf.items() if p.temperature is not None)


def test_gpus():
    from system_monitor.adapters.windows import WindowsGpus
    from system_monitor.domain.errors import NotAvailable

    gpus = WindowsGpus()
    listed = gpus.gpus()
    if not listed:
        with pytest.raises(NotAvailable):
            gpus.read("")
        return
    gpus.read("")
    time.sleep(1.0)
    for info in listed:
        sample = gpus.read(info.id)
        assert sample.gpu == info
        assert sample.usage is None or 0 <= sample.usage <= 100
        assert sample.memory_total is None or sample.memory_total > 0
        assert plausible_temperature(sample.temperature)
        if info.id.startswith("nvml:"):  # NVML reads the temperature on every NVIDIA card
            assert sample.temperature is not None and sample.power_limit_w and sample.power_limit_w > 0


def test_the_vendor_neutral_path_reads_every_adapter():
    """What an AMD or Intel GPU gets: DXGI, PDH and D3DKMT, here also for an NVIDIA card (NVML left out)."""
    from system_monitor.adapters.windows import WindowsGpus

    class NoNvml:
        def gpus(self):
            return []

        def read(self, gpu_id):  # pragma: no cover - not called without NVIDIA GPUs
            raise AssertionError(gpu_id)

    gpus = WindowsGpus(nvml=NoNvml())
    listed = gpus.gpus()
    assert all(info.id.startswith("dxgi:") for info in listed)  # stable ids, not the LUID of this boot
    for info in listed:
        gpus.read(info.id)
    time.sleep(1.0)
    for info in listed:
        sample = gpus.read(info.id)
        assert sample.usage is not None and 0 <= sample.usage <= 100
        assert sample.memory_total and sample.memory_used is not None and 0 <= sample.memory_used <= sample.memory_total
        assert plausible_temperature(sample.temperature)


def test_one_reading_of_every_gateway():
    from system_monitor.adapters.windows import windows_machine
    from system_monitor.application.ports import no_sensors

    machine = windows_machine(no_sensors)
    machine.cpu.read()
    machine.network.read("")
    time.sleep(1.0)
    assert machine.cpu.read().utility is not None
    assert machine.memory.read().total > 0
    assert machine.network.read("").down_rate is not None
    assert machine.disks.read("").total


def test_windows_says_which_adapters_are_hardware():
    """GetIfTable2's HardwareInterface flag for psutil's adapter names: the Hyper-V and WSL switches and loopback are
    not hardware; at least one adapter that is up is."""
    import psutil

    from system_monitor.adapters.windows.ifaces import Interfaces

    interfaces = Interfaces()
    up = [name for name, stat in psutil.net_if_stats().items() if stat.isup]
    flags = {name: interfaces.hardware(name) for name in up}
    assert any(flags.values()), flags
    assert all(flag is False for name, flag in flags.items() if name.startswith(("vEthernet", "Loopback"))), flags


def test_every_dxgi_adapter_has_a_pci_address():
    """KMTQAITYPE_ADAPTERADDRESS on the real adapters: each hardware adapter DXGI lists has a bus, device, function."""
    from system_monitor.adapters.windows.d3dkmt import D3dkmt
    from system_monitor.adapters.windows.dxgi import Dxgi

    addresses = D3dkmt().addresses()  # adapters not on PCI (0xFFFFFFFF) are left out
    adapters = Dxgi().adapters()
    if not adapters:  # a hosted CI runner has no hardware GPU: nothing to check there
        pytest.skip("no hardware adapter listed by DXGI on this machine")
    assert all(a.luid in addresses for a in adapters), (adapters, addresses)
    assert all(0 <= bus < 256 and 0 <= dev < 32 and 0 <= fn < 8 for bus, dev, fn in addresses.values())
