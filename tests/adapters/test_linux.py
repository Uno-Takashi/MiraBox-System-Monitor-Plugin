"""The Linux machine (adapters/linux.py): hwmon fans and temperatures through psutil, with a fake psutil, and the
wiring (NVML replaced, so nothing native is loaded)."""

import sys
import types
from collections import namedtuple

import psutil
import pytest

import system_monitor.adapters.nvidia  # the real package, imported before a test swaps its nvml module
from system_monitor.adapters import linux
from system_monitor.adapters.linux import SOURCES, PsutilSensors, linux_machine
from system_monitor.adapters.system import PsutilCpu, PsutilDisks, PsutilDriveStats, PsutilMemory, PsutilNetwork
from system_monitor.application.ports import SensorOptions
from system_monitor.application.use_cases import SOURCES as FAMILIES
from system_monitor.domain.errors import NotAvailable
from system_monitor.domain.samples import CPU_TEMPERATURE, FAN, GPU_TEMPERATURE, TEMPERATURE, SensorInfo

shwtemp = namedtuple("shwtemp", "label current high critical")  # psutil's sensors_temperatures() entries
sfan = namedtuple("sfan", "label current")


def t(label: str, current: float) -> shwtemp:
    return shwtemp(label, current, None, None)


class FakePsutil:
    def __init__(self, temps: object = None, fans: object = None):
        self.temps, self.fans = temps, fans

    def sensors_temperatures(self) -> object:
        return self.temps

    def sensors_fans(self) -> object:
        return self.fans


INTEL_DESKTOP = FakePsutil(
    temps={
        "acpitz": [t("", 27.8)],
        "coretemp": [t("Core 0", 38.0), t("Package id 0", 45.0), t("Core 4", 41.0)],
        "nvme": [t("Composite", 37.85), t("Sensor 1", 37.85), t("Sensor 2", 45.85)],
    },
    fans={"nct6798": [sfan("", 1180), sfan("", 845), sfan("CPU Fan", 0)]},
)


def test_fans_then_temperatures_with_their_chips():
    snapshot = PsutilSensors(INTEL_DESKTOP).read()
    assert snapshot.sensors == (
        SensorInfo("nct6798/fan1", "Fan 1", FAN, "nct6798"),
        SensorInfo("nct6798/fan2", "Fan 2", FAN, "nct6798"),
        SensorInfo("nct6798/fan3", "CPU Fan", FAN, "nct6798"),
        SensorInfo("acpitz/temp1", "acpitz", TEMPERATURE, "acpitz"),  # no label: the chip's name
        SensorInfo("coretemp/temp1", "Core 0", TEMPERATURE, "coretemp"),
        SensorInfo("coretemp/temp2", "Package id 0", TEMPERATURE, "coretemp", CPU_TEMPERATURE),
        SensorInfo("coretemp/temp3", "Core 4", TEMPERATURE, "coretemp"),
        SensorInfo("nvme/temp1", "Composite", TEMPERATURE, "nvme"),
        SensorInfo("nvme/temp2", "Sensor 1", TEMPERATURE, "nvme"),
        SensorInfo("nvme/temp3", "Sensor 2", TEMPERATURE, "nvme"),
    )
    assert snapshot.values["nct6798/fan1"] == 1180.0 and type(snapshot.values["nct6798/fan1"]) is float
    assert snapshot.values["coretemp/temp2"] == 45.0
    assert snapshot.source == "psutil (hwmon)"
    assert snapshot.find(role=CPU_TEMPERATURE).id == "coretemp/temp2"
    assert snapshot.find(role=GPU_TEMPERATURE) is None


@pytest.mark.parametrize(
    ("temps", "cpu", "gpu"),
    [
        # AMD Zen 2 and later: Tctl only
        ({"k10temp": [t("Tctl", 61.0), t("Tccd1", 55.0)], "amdgpu": [t("edge", 48.0), t("junction", 52.0)]},
         "k10temp/temp1", "amdgpu/temp1"),
        # Zen and Zen+ X models: Tctl carries an offset, Tdie is the real temperature
        ({"k10temp": [t("Tctl", 71.0), t("Tdie", 51.0), t("Tccd1", 49.0)]}, "k10temp/temp2", None),
        ({"zenpower": [t("Tdie", 50.0), t("Tctl", 60.0)]}, "zenpower/temp1", None),
        # the GPU's first sensor where the driver gives no useful label
        ({"coretemp": [t("Package id 0", 40.0)], "nouveau": [t("", 39.0)]}, "coretemp/temp1", "nouveau/temp1"),
        ({"i915": [t("", 44.0)]}, None, "i915/temp1"),
        ({"amdgpu": [t("junction", 52.0), t("edge", 48.0)]}, None, "amdgpu/temp2"),
        # a chip without the label it is known by gives no role
        ({"coretemp": [t("Core 0", 40.0)], "amdgpu": [t("junction", 52.0)]}, None, None),
        ({"cpu_thermal": [t("", 51.1)]}, None, None),
        # labels compared without case; a missing label is no match
        ({"coretemp": [shwtemp(None, 40.0, None, None), t("PACKAGE ID 0", 42.0)]}, "coretemp/temp2", None),
    ],
)  # fmt: skip
def test_roles(temps, cpu, gpu):
    snapshot = PsutilSensors(FakePsutil(temps, {})).read()
    assert [s.id for s in snapshot.sensors if s.role == CPU_TEMPERATURE] == ([cpu] if cpu else [])
    assert [s.id for s in snapshot.sensors if s.role == GPU_TEMPERATURE] == ([gpu] if gpu else [])


def test_a_label_missing_entirely():
    snapshot = PsutilSensors(
        FakePsutil({"it8792": [shwtemp(None, 30.0, None, None)]}, {"it8792": [sfan(None, 900)]})
    ).read()
    assert [s.name for s in snapshot.sensors] == ["Fan 1", "it8792"]


@pytest.mark.parametrize(("temps", "fans"), [({}, {}), (None, None), ({"coretemp": []}, {"nct6798": []})])
def test_no_sensors(temps, fans):
    with pytest.raises(NotAvailable, match="hwmon"):
        PsutilSensors(FakePsutil(temps, fans)).read()


def test_psutil_without_sensor_functions():
    """psutil has no sensors_temperatures or sensors_fans on some systems (macOS, Windows, BSDs)."""
    with pytest.raises(NotAvailable):
        PsutilSensors(types.SimpleNamespace()).read()
    only_fans = types.SimpleNamespace(sensors_fans=lambda: {"applesmc": [sfan("Exhaust", 1200)]})
    assert PsutilSensors(only_fans).read().values == {"applesmc/fan1": 1200.0}


def test_the_real_psutil_by_default():
    assert PsutilSensors()._ps is psutil


# --- the machine ---
class FakeNvmlGpus:
    made = 0

    def __init__(self) -> None:
        FakeNvmlGpus.made += 1


@pytest.fixture
def no_nvml(monkeypatch):
    fake = types.ModuleType("system_monitor.adapters.nvidia.nvml")
    fake.NvmlGpus = FakeNvmlGpus
    monkeypatch.setitem(sys.modules, "system_monitor.adapters.nvidia.nvml", fake)
    FakeNvmlGpus.made = 0
    return fake


def test_the_machine_is_wired(no_nvml):
    machine = linux_machine()
    assert machine.platform == "linux"
    assert isinstance(machine.cpu, PsutilCpu) and machine.cpu._use_freq  # psutil gives Linux's current clock
    assert isinstance(machine.memory, PsutilMemory)
    assert isinstance(machine.disks, PsutilDisks) and machine.disks.platform == "linux"
    assert isinstance(machine.disks._stats, PsutilDriveStats)
    assert isinstance(machine.network, PsutilNetwork)
    assert isinstance(machine.gpus, FakeNvmlGpus) and FakeNvmlGpus.made == 1
    assert machine.sources == SOURCES and machine.sources is not SOURCES and set(SOURCES) == set(FAMILIES)


def test_one_sensor_source_whatever_the_options(no_nvml):
    machine = linux_machine()
    sensors = machine.sensors(SensorOptions())
    assert isinstance(sensors, PsutilSensors)
    assert machine.sensors(SensorOptions(lhm=True, lhm_port=9000)) is sensors


def test_nvml_is_not_loaded_by_the_wiring():
    gpus = linux._gpus()
    assert isinstance(gpus, system_monitor.adapters.nvidia.NvmlGpus) and gpus._nvml is None
