"""The macOS composition (adapters/macos/__init__.py)."""

import pytest

from system_monitor.adapters.macos import SOURCES, MacGpus, macos_machine
from system_monitor.adapters.system import PsutilCpu, PsutilDisks, PsutilMemory, PsutilNetwork
from system_monitor.application.ports import SensorOptions
from system_monitor.application.use_cases import SOURCES as FAMILIES

from . import APPLE_GPU, Entry, apple_smc, rig


def test_the_machine_is_wired():
    machine = macos_machine()  # loads nothing yet: works on any system
    assert machine.platform == "macos"
    assert isinstance(machine.cpu, PsutilCpu) and isinstance(machine.memory, PsutilMemory)
    assert isinstance(machine.disks, PsutilDisks) and machine.disks.platform == "macos"
    assert isinstance(machine.network, PsutilNetwork) and isinstance(machine.gpus, MacGpus)
    assert machine.cpu.read().clock_mhz is None  # no clock from psutil on a Mac
    assert set(machine.sources) == set(FAMILIES) and machine.sources == SOURCES
    assert machine.sources is not SOURCES


def test_one_smc_for_sensors_and_gpu(monkeypatch):
    _, smc_entries = apple_smc()
    agx = Entry("AGXAcceleratorG14X", {"model": "Apple M2 Pro", "PerformanceStatistics": {"Device Utilization %": 9}})
    io, fake, _ = rig({"AppleSMC": smc_entries, "IOAccelerator": [agx]})
    monkeypatch.setattr("platform.machine", lambda: "arm64")
    machine = macos_machine(io)
    sensors = machine.sensors(SensorOptions())
    assert machine.sensors(SensorOptions(lhm=True, lhm_port=9000)) is sensors  # options do not matter
    assert sensors.read().values["smc:gpu"] == pytest.approx(APPLE_GPU)
    assert machine.gpus.read("").temperature == pytest.approx(APPLE_GPU)
    assert fake.opened == ["AppleSMCKeysEndpoint"]  # one connection, shared
