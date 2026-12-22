"""The samples: plain values, and how a sensor is found in a snapshot."""

import dataclasses

import pytest

from system_monitor.domain.samples import (
    CPU_TEMPERATURE,
    FAN,
    GPU_TEMPERATURE,
    SENSOR_KINDS,
    TEMPERATURE,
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

PACKAGE = SensorInfo("/intelcpu/0/temperature/0", "CPU Package", TEMPERATURE, "Intel Core i9-14900KF", CPU_TEMPERATURE)
GPU_CORE = SensorInfo("/gpu/0/temperature/0", "GPU Core", TEMPERATURE, "NVIDIA GeForce RTX 4090", GPU_TEMPERATURE)
FAN1 = SensorInfo("/lpc/nct6798d/0/fan/1", "Fan #1", FAN, "Nuvoton NCT6798D")
FAN2 = SensorInfo("/lpc/nct6798d/0/fan/2", "Fan #2", FAN, "Nuvoton NCT6798D")
BOARD = SensorInfo("/lpc/nct6798d/0/temperature/0", "Motherboard", TEMPERATURE, "Nuvoton NCT6798D")
SNAPSHOT = SensorSnapshot((PACKAGE, FAN1, BOARD, FAN2, GPU_CORE), {FAN1.id: 1250.0, PACKAGE.id: 45.5}, "LHM 0.9.6")


def test_the_kinds_and_roles():
    assert SENSOR_KINDS == (FAN, TEMPERATURE) == ("fan", "temperature")
    assert (CPU_TEMPERATURE, GPU_TEMPERATURE) == ("cpu.temperature", "gpu.temperature")


def test_finding_a_sensor_by_id():
    assert SNAPSHOT.find(FAN2.id) is FAN2
    assert SNAPSHOT.find(sensor_id=BOARD.id) is BOARD
    assert SNAPSHOT.find("/lpc/nct6798d/0/fan/9") is None  # gone: not another one
    assert SNAPSHOT.find("/lpc/nct6798d/0/fan/9", role=CPU_TEMPERATURE) is None  # an id given wins over a role


def test_finding_a_sensor_by_role():
    assert SNAPSHOT.find(role=CPU_TEMPERATURE) is PACKAGE
    assert SNAPSHOT.find(role=GPU_TEMPERATURE) is GPU_CORE
    assert SensorSnapshot((FAN1, BOARD)).find(role=CPU_TEMPERATURE) is None  # no such role: not another sensor


def test_finding_the_default_sensor():
    assert SNAPSHOT.find() is FAN1  # the first fan, though a temperature comes first
    assert SensorSnapshot((BOARD, PACKAGE)).find() is BOARD  # no fan: the first sensor
    assert SensorSnapshot().find() is None
    assert SensorSnapshot().find(FAN1.id) is None and SensorSnapshot().find(role=CPU_TEMPERATURE) is None


def test_a_sensors_value():
    assert SNAPSHOT.value(FAN1) == 1250.0 and SNAPSHOT.value(PACKAGE) == 45.5
    assert SNAPSHOT.value(FAN2) is None  # no reading


def test_ordered_puts_the_fans_first():
    assert SNAPSHOT.ordered() == (FAN1, FAN2, PACKAGE, BOARD, GPU_CORE)
    assert SensorSnapshot().ordered() == ()


def test_the_defaults():
    assert CpuSample() == CpuSample(None, None, None, None, None)
    assert MemorySample(16, 4, 25.0).swap_percent is None
    volume = VolumeInfo("C:\\", "C:")
    assert not volume.system
    disk = DiskSample(volume)
    assert (disk.total, disk.free, disk.used_percent, disk.activity, disk.drive) == (None, None, None, None, "")
    assert (disk.read_rate, disk.write_rate, disk.temperature) == (None, None, None)
    net = NetworkSample(AdapterInfo("", "All adapters"))
    assert (net.down_rate, net.up_rate, net.link_mbps) == (None, None, None)
    gpu = GpuSample(GpuInfo("nvml:1", "RTX"))
    assert all(getattr(gpu, f.name) is None for f in dataclasses.fields(gpu) if f.name != "gpu")
    assert (FAN1.role, SensorInfo("x", "X", FAN).hardware) == ("", "")
    empty = SensorSnapshot()
    assert (empty.sensors, empty.values, empty.source) == ((), {}, "")
    assert SensorSnapshot().values is not empty.values  # not shared between snapshots


def test_samples_are_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        CpuSample().usage = 5.0  # type: ignore[misc]
