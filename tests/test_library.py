"""The library facade (library.py): the simulator setting, the platform, open_machine and snapshot. The platform
builders are replaced, so no Windows or macOS binding is loaded and nothing real is read."""

import sys
import types

import pytest

from system_monitor import library
from system_monitor.adapters import simulator
from system_monitor.adapters.lhm import LhmFactory
from system_monitor.application.ports import Machine, SensorOptions
from system_monitor.application.use_cases import SOURCES as FAMILIES
from system_monitor.domain.errors import NotAvailable
from system_monitor.library import (
    REAL,
    SCENARIOS,
    SIMULATOR_ENV,
    SimulatorSetting,
    open_machine,
    platform_name,
    scenario,
    snapshot,
    system_machine,
)


# --- the simulator setting ---
@pytest.mark.parametrize("value", ["", "0", "false", "no", "off", " OFF ", "False", "\tno\n"])
def test_off_values_mean_this_computer(value):
    assert scenario({SIMULATOR_ENV: value}) == ""


def test_unset_means_this_computer():
    assert scenario({}) == ""


@pytest.mark.parametrize(
    ("value", "expected"), [("1", "1"), ("busy", "busy"), (" BUSY ", "busy"), ("Minimal", "minimal")]
)
def test_scenarios(value, expected):
    assert scenario({SIMULATOR_ENV: value}) == expected


@pytest.mark.parametrize("value", ["2", "yes", "true", "on", "simulator", "bussy", "1 busy"])
def test_anything_else_is_refused(value):
    with pytest.raises(SimulatorSetting, match=SIMULATOR_ENV) as caught:
        scenario({SIMULATOR_ENV: value})
    assert isinstance(caught.value, ValueError)
    assert "busy" in str(caught.value) and "off" in str(caught.value)


def test_the_process_environment_by_default(monkeypatch):
    monkeypatch.setenv(SIMULATOR_ENV, "minimal")
    assert scenario() == "minimal"
    monkeypatch.delenv(SIMULATOR_ENV)
    assert scenario() == ""


def test_the_scenarios_are_the_simulators():
    assert SCENARIOS == simulator.SCENARIOS
    assert not set(SCENARIOS) & set(REAL)


# --- the platform ---
@pytest.mark.parametrize(
    ("platform", "name"), [("win32", "windows"), ("darwin", "macos"), ("linux", "linux"), ("freebsd14", "linux")]
)
def test_platform_name(platform, name):
    assert platform_name(platform) == name


@pytest.mark.parametrize(("platform", "name"), [("win32", "windows"), ("darwin", "macos"), ("linux", "linux")])
def test_platform_name_of_this_system(monkeypatch, platform, name):
    monkeypatch.setattr(sys, "platform", platform)
    assert platform_name() == name and platform_name("") == name


class Builders:
    """Stand-ins for the platform packages: each records its call and returns a marker machine."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch):
        self.calls: list[tuple[str, tuple]] = []
        for package, function in (
            ("windows", "windows_machine"),
            ("macos", "macos_machine"),
            ("linux", "linux_machine"),
        ):
            module = types.ModuleType(f"system_monitor.adapters.{package}")
            setattr(module, function, self._builder(package))
            monkeypatch.setitem(sys.modules, f"system_monitor.adapters.{package}", module)

    def _builder(self, platform: str):
        def build(*args: object) -> Machine:
            self.calls.append((platform, args))
            return Machine(platform, None, None, None, None, None)  # type: ignore[arg-type]

        return build


@pytest.fixture
def builders(monkeypatch) -> Builders:
    return Builders(monkeypatch)


def test_windows_gets_librehardwaremonitor_with_the_given_environment(builders):
    environ = {"SYSTEM_MONITOR_LHM_USER": "admin"}
    machine = system_machine("win32", environ)
    assert machine.platform == "windows"
    [(platform, (sensors,))] = builders.calls
    assert platform == "windows" and isinstance(sensors, LhmFactory) and sensors._environ is environ


def test_macos(builders):
    assert system_machine("darwin").platform == "macos"
    assert builders.calls == [("macos", ())]


@pytest.mark.parametrize("platform", ["linux", "freebsd14"])
def test_linux_and_the_rest(builders, platform):
    assert system_machine(platform).platform == "linux"
    assert builders.calls == [("linux", ())]


def test_this_system_by_default(builders, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert system_machine().platform == "macos"


# --- open_machine ---
@pytest.mark.parametrize("name", SCENARIOS)
def test_open_a_scenario(builders, name):
    machine = open_machine(name, environ={SIMULATOR_ENV: "off"})  # the argument wins over the environment
    assert machine.platform == "simulator" and machine.sources["cpu"] == f"simulator ({name})"
    assert builders.calls == []


@pytest.mark.parametrize("name", ["2", "off", "BUSY", " busy"])
def test_open_an_unknown_scenario(builders, name):
    with pytest.raises(SimulatorSetting, match="unknown simulator scenario"):
        open_machine(name)
    assert builders.calls == []


def test_the_environment_picks_the_scenario(builders):
    machine = open_machine(environ={SIMULATOR_ENV: " Minimal "})
    assert machine.platform == "simulator" and machine.sources["gpu"] == "simulator (minimal)"


def test_a_refused_environment(builders):
    with pytest.raises(SimulatorSetting):
        open_machine(environ={SIMULATOR_ENV: "yes"})
    assert builders.calls == []


def test_this_computer(builders):
    environ = {SIMULATOR_ENV: "0"}
    assert open_machine(environ=environ, platform="win32").platform == "windows"
    assert builders.calls[0][1][0]._environ is environ  # the same environment for the credentials
    assert open_machine(environ={}, platform="linux").platform == "linux"


def test_an_empty_scenario_argument_means_this_computer(builders):
    assert open_machine("", environ={SIMULATOR_ENV: "busy"}, platform="darwin").platform == "macos"


def test_open_machine_reads_the_process_environment_by_default(builders, monkeypatch):
    monkeypatch.setenv(SIMULATOR_ENV, "busy")
    assert open_machine().sources["disk"] == "simulator (busy)"
    monkeypatch.setenv(SIMULATOR_ENV, "off")
    monkeypatch.setattr(sys, "platform", "linux")
    assert open_machine().platform == "linux"


# --- snapshot ---
@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr(library.time, "sleep", slept.append)
    return slept


class Counter:
    """A gateway whose sample is how often it was read."""

    def __init__(self) -> None:
        self.reads = 0

    def read(self, *instance: str) -> int:
        self.reads += 1
        return self.reads


def test_snapshot_returns_the_second_reading(sleeps):
    sensors: list[SensorOptions] = []

    def sensor_source(options: SensorOptions) -> Counter:
        sensors.append(options)
        return Counter()

    machine = Machine("simulator", Counter(), Counter(), Counter(), Counter(), Counter(), sensor_source)
    s = snapshot(machine, interval=0)
    assert sleeps == [0]
    assert s.samples == {"cpu": 2, "memory": 2, "gpu": 2, "disk": 2, "network": 2, "sensors": 1} and s.errors == {}
    assert sensors == [SensorOptions(), SensorOptions()]  # no sensor options: LibreHardwareMonitor off


def test_snapshot_of_the_simulator(sleeps):
    s = snapshot(open_machine("1"), interval=0)
    assert set(s.samples) == set(FAMILIES) and s.errors == {}
    assert s.samples["disk"].volume.id == "C:\\" and s.samples["network"].adapter.id == ""
    assert s.samples["gpu"].gpu == simulator.GPU


def test_snapshot_of_one_volume_gpu_and_adapter(sleeps):
    s = snapshot(open_machine("busy"), interval=0, volume="D:\\", gpu=simulator.GPU.id, adapter="Ethernet")
    assert s.samples["disk"].volume.id == "D:\\" and s.samples["network"].adapter.id == "Ethernet"
    assert s.samples["gpu"].gpu == simulator.GPU


def test_snapshot_reports_what_is_missing(sleeps):
    s = snapshot(open_machine("minimal"), sensors=SensorOptions(lhm=True), interval=0)
    assert set(s.errors) == {"gpu", "sensors"} and all(isinstance(e, NotAvailable) for e in s.errors.values())
    assert set(s.samples) == {"cpu", "memory", "disk", "network"}


def test_snapshot_waits_the_interval(sleeps):
    snapshot(open_machine("1"), interval=2.5)
    assert sleeps == [2.5]


def test_snapshot_opens_the_machine_itself(sleeps, monkeypatch):
    monkeypatch.setenv(SIMULATOR_ENV, "minimal")
    s = snapshot(interval=0)
    assert "gpu" in s.errors and s.samples["memory"].total == simulator.profile("minimal").memory_total
