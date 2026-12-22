"""The use cases on the in-memory fakes: the property inspector's choices and one reading of everything."""

import pytest

from system_monitor.application.ports import SensorOptions
from system_monitor.application.use_cases import SOURCES, Choice, Snapshot, fan_count, instances, read_all
from system_monitor.domain.errors import NoAccess, NotAvailable, NotFound
from system_monitor.domain.samples import (
    AdapterInfo,
    CpuSample,
    DiskSample,
    GpuInfo,
    GpuSample,
    NetworkSample,
    SensorInfo,
    SensorSnapshot,
    VolumeInfo,
)
from tests.application.fakes import (
    C_DRIVE,
    ETHERNET,
    FAN1,
    PACKAGE,
    RTX,
    SNAPSHOT,
    FakeCpu,
    FakeDisks,
    FakeGpus,
    FakeNetwork,
    FakeSensors,
    make_machine,
)

# --- instances ---


def test_the_gpus():
    second = GpuInfo("d3dkmt:2", "Intel UHD Graphics 770")
    machine = make_machine(gpus=FakeGpus(RTX, second))
    assert instances(machine, "gpu", SensorOptions()) == [Choice(RTX.id, RTX.name), Choice(second.id, second.name)]


def test_the_volumes_mark_the_system_one():
    data = VolumeInfo("/System/Volumes/Data", "Data")
    machine = make_machine(disks=FakeDisks(C_DRIVE, data))
    assert instances(machine, "disk", SensorOptions()) == [
        Choice("C:\\", "C: (system)"),
        Choice("/System/Volumes/Data", "Data"),
    ]


def test_the_adapters_start_with_all_of_them():
    wifi = AdapterInfo("wlan0", "Wi-Fi")
    machine = make_machine(network=FakeNetwork(ETHERNET, wifi))
    assert instances(machine, "network", SensorOptions()) == [
        Choice("", "All adapters"),
        Choice("eth0", "Ethernet"),
        Choice("wlan0", "Wi-Fi"),
    ]
    assert instances(make_machine(network=FakeNetwork()), "network", SensorOptions())[0] == Choice("", "All adapters")


def test_the_sensors_fans_first_with_their_hardware():
    bare = SensorInfo("smc:TC0P", "CPU Proximity", "temperature")
    sensors = FakeSensors(SensorSnapshot((PACKAGE, bare, FAN1)))
    machine = make_machine(sensors=sensors)
    options = SensorOptions(lhm=True, lhm_port=9000)
    assert instances(machine, "sensors", options) == [
        Choice(FAN1.id, "Fan #1 (Nuvoton NCT6798D)", "fan"),
        Choice(PACKAGE.id, "CPU Package (Intel Core i9-14900KF)", "temperature"),
        Choice("smc:TC0P", "CPU Proximity", "temperature"),
    ]
    assert sensors.built == [options]


@pytest.mark.parametrize("action", ["cpu", "memory", "bogus"])
def test_actions_without_instances(action):
    assert instances(make_machine(), action, SensorOptions()) == []


def test_a_failure_while_listing_goes_to_the_caller():
    machine = make_machine()
    machine.sensors.fail = NoAccess("no LibreHardwareMonitor")
    with pytest.raises(NoAccess):
        instances(machine, "sensors", SensorOptions())


def test_fan_count():
    choices = instances(make_machine(), "sensors", SensorOptions())
    assert fan_count(choices) == 1
    assert fan_count([]) == 0
    assert fan_count([Choice("a", "A", "fan"), Choice("b", "B", "fan"), Choice("c", "C")]) == 2


# --- reading everything ---


class Cpu(FakeCpu):
    """Usage needs two readings: the first gives none."""

    def read(self):
        self.reads += 1
        return CpuSample(usage=None if self.reads == 1 else 33.0)


def test_read_all_reads_twice_with_the_interval_between():
    cpu = Cpu()
    machine = make_machine(cpu=cpu)
    slept = []
    snapshot = read_all(machine, SensorOptions(), lambda s: slept.append((s, cpu.reads)), interval=2.0)
    assert slept == [(2.0, 1)]  # once, between the two readings
    assert cpu.reads == 2 and machine.memory.reads == 2 and machine.sensors.reads == 2
    assert snapshot.samples["cpu"] == CpuSample(usage=33.0)  # the second reading
    assert list(snapshot.samples) == list(SOURCES) and snapshot.errors == {}
    assert snapshot.samples["sensors"] == SNAPSHOT


def test_read_all_reads_the_instances_asked_for():
    machine = make_machine()
    slept = []
    snapshot = read_all(machine, SensorOptions(lhm=True), slept.append, volume="D:\\", gpu=RTX.id, adapter="eth0")
    assert slept == [1.0]  # the default interval
    assert machine.disks.reads == ["D:\\"] * 2 and machine.gpus.reads == [RTX.id] * 2
    assert machine.network.reads == ["eth0"] * 2 and machine.sensors.built == [SensorOptions(lhm=True)] * 2
    assert snapshot.samples["disk"] == DiskSample(VolumeInfo("D:\\", "D:"))
    assert snapshot.samples["gpu"] == GpuSample(RTX) and snapshot.samples["network"] == NetworkSample(ETHERNET)


def test_read_all_collects_the_errors_per_source():
    machine = make_machine(gpus=FakeGpus())
    machine.gpus.samples[""] = NotAvailable("no GPU")
    machine.sensors.fail = NoAccess("no LibreHardwareMonitor")
    machine.memory.sample = RuntimeError("psutil broke")
    snapshot = read_all(machine, SensorOptions(), lambda s: None, adapter="gone")
    assert set(snapshot.samples) == {"cpu", "disk"}
    assert {name: type(e) for name, e in snapshot.errors.items()} == {
        "memory": RuntimeError,
        "gpu": NotAvailable,
        "network": NotFound,
        "sensors": NoAccess,
    }
    assert str(snapshot.errors["sensors"]) == "no LibreHardwareMonitor"


def test_a_snapshot_starts_empty():
    a, b = Snapshot(), Snapshot()
    assert a.samples == {} and a.errors == {} and a.samples is not b.samples
    assert SOURCES == ("cpu", "memory", "gpu", "disk", "network", "sensors")
