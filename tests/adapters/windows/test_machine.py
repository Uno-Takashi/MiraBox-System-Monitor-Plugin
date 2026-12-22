"""The Windows machine (adapters/windows/__init__.py): wiring only; nothing is read here."""

from system_monitor.adapters.nvidia import NvmlGpus
from system_monitor.adapters.system import PsutilDisks, PsutilMemory, PsutilNetwork
from system_monitor.adapters.windows import SOURCES, WindowsCpu, WindowsDriveStats, WindowsGpus, windows_machine
from system_monitor.application.ports import SensorOptions


def test_wiring():
    def sensors(options: SensorOptions):  # pragma: no cover - not called
        raise AssertionError

    machine = windows_machine(sensors)
    assert machine.platform == "windows" and machine.sensors is sensors
    assert isinstance(machine.cpu, WindowsCpu) and isinstance(machine.memory, PsutilMemory)
    assert isinstance(machine.disks, PsutilDisks) and machine.disks.platform == "windows"
    assert isinstance(machine.disks._stats, WindowsDriveStats)
    assert isinstance(machine.network, PsutilNetwork)
    assert isinstance(machine.gpus, WindowsGpus) and isinstance(machine.gpus._nvml, NvmlGpus)
    assert machine.sources == SOURCES and machine.sources is not SOURCES
    assert set(SOURCES) == {"cpu", "memory", "gpu", "disk", "network", "sensors"}
