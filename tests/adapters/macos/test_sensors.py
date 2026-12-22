"""The macOS sensor gateway (adapters/macos/sensors.py) on a fake SMC."""

import pytest

from system_monitor.adapters.macos.sensors import SmcSensors, fan_sensor
from system_monitor.adapters.macos.smc import Smc
from system_monitor.domain.errors import NotAvailable, SourceOffline
from system_monitor.domain.samples import CPU_TEMPERATURE, FAN, GPU_TEMPERATURE, TEMPERATURE, SensorInfo

from . import APPLE_CPU, APPLE_GPU, INTEL_KEYS, IO_ERROR, Entry, FakeSmc, apple_smc, flt, rig


def sensors_on(entries, apple_silicon=True):
    io, fake, _ = rig({"AppleSMC": entries})
    return SmcSensors(Smc(io, apple_silicon=apple_silicon)), fake


def test_apple_silicon():
    _, entries = apple_smc()
    sensors, _ = sensors_on(entries)
    snapshot = sensors.read()
    assert snapshot.source == "SMC"
    assert snapshot.sensors == (
        SensorInfo("smc:cpu", "CPU", TEMPERATURE, "Apple SMC", CPU_TEMPERATURE),
        SensorInfo("smc:gpu", "GPU", TEMPERATURE, "Apple SMC", GPU_TEMPERATURE),
        SensorInfo("smc:F0Ac", "Fan 1", FAN, "Apple SMC"),
        SensorInfo("smc:F1Ac", "Fan 2", FAN, "Apple SMC"),
    )
    assert snapshot.values == {
        "smc:cpu": pytest.approx(APPLE_CPU),
        "smc:gpu": pytest.approx(APPLE_GPU),
        "smc:F0Ac": 1250.0,
        "smc:F1Ac": 0.0,
    }
    assert snapshot.find(role=CPU_TEMPERATURE).id == "smc:cpu"
    assert snapshot.find().id == "smc:F0Ac"  # the first fan
    assert [s.name for s in snapshot.ordered()] == ["Fan 1", "Fan 2", "CPU", "GPU"]


def test_intel():
    sensors, _ = sensors_on([Entry("AppleSMC", smc=FakeSmc(INTEL_KEYS))], apple_silicon=False)
    snapshot = sensors.read()
    assert [s.id for s in snapshot.sensors] == ["smc:cpu", "smc:gpu", "smc:F0Ac"]
    assert snapshot.values["smc:F0Ac"] == 1799.75 and snapshot.values["smc:gpu"] == 45.25


def test_a_macbook_air_has_no_fans():
    _, entries = apple_smc({"Tp01": ("flt ", flt(44.0)), "Te05": ("flt ", flt(40.0))})
    sensors, _ = sensors_on(entries)
    snapshot = sensors.read()
    assert [s.id for s in snapshot.sensors] == ["smc:cpu"]
    assert snapshot.values == {"smc:cpu": 42.0}


def test_a_sensor_without_a_valid_value_stays_listed():
    _, entries = apple_smc({"Tp01": ("flt ", flt(0.0)), "FNum": ("ui8 ", b"\x01"), "F0Ac": ("flt ", flt(-5.0))})
    sensors, _ = sensors_on(entries)
    assert sensors.read().values == {"smc:cpu": None, "smc:F0Ac": None}


def test_no_known_key():
    _, entries = apple_smc({"Ts0P": ("flt ", flt(30.0))})
    sensors, _ = sensors_on(entries)
    with pytest.raises(NotAvailable, match="no temperature or fan key"):
        sensors.read()


def test_errors_pass_through():
    sensors, _ = sensors_on([])
    with pytest.raises(NotAvailable):
        sensors.read()
    _, entries = apple_smc()
    sensors, fake = sensors_on(entries)
    sensors.read()
    fake.call_status = IO_ERROR
    with pytest.raises(SourceOffline):
        sensors.read()


def test_fan_names():
    assert fan_sensor("F0Ac").name == "Fan 1"
    assert fan_sensor("F10Ac") == SensorInfo("smc:F10Ac", "Fan 11", FAN, "Apple SMC")


def test_default_reader_is_lazy():
    SmcSensors()  # nothing is loaded until the first read
