"""An action's settings (adapters/streamdock/settings.py): defaults for anything missing or odd."""

import pytest

from system_monitor.adapters.streamdock.settings import DEFAULT_REFRESH, REFRESH, ActionSettings
from system_monitor.application.ports import SensorOptions
from system_monitor.domain.metrics import Options


@pytest.mark.parametrize("raw", [None, {}])
def test_the_defaults(raw):
    s = ActionSettings.parse(raw)
    assert s == ActionSettings()
    assert (s.metric, s.instance, s.view, s.theme, s.refresh) == ("", "", "history", "mono", 1.0)
    assert (s.cpu_mode, s.bits, s.lhm, s.lhm_port, dict(s.levels)) == ("utility", True, False, 8085, {})


def test_every_field_as_the_property_inspector_saves_it():
    levels = {"cpu.usage": {"high": "80", "critical": "90"}}
    s = ActionSettings.parse(
        {
            "metric": "cpu.clock",
            "instance": "D:\\",
            "view": "value",
            "theme": "accent",
            "refresh": "0.5",
            "cpuMode": "time",
            "unit": "bytes",
            "lhm": "on",
            "lhmPort": "9000",
            "levels": levels,
        }
    )
    assert s == ActionSettings("cpu.clock", "D:\\", "value", "accent", 0.5, "time", False, True, 9000, levels)


@pytest.mark.parametrize(("value", "seconds"), [*REFRESH.items(), (" 2 ", 2.0), (5, 5.0), (1, 1.0), (0.5, 0.5)])
def test_the_refresh_choices(value, seconds):
    assert ActionSettings.parse({"refresh": value}).refresh == seconds


@pytest.mark.parametrize("value", ["3", "0", "", None, "fast", -1, [1]])
def test_an_odd_refresh_is_the_default(value):
    assert ActionSettings.parse({"refresh": value}).refresh == DEFAULT_REFRESH


def test_odd_values_fall_back_to_the_defaults():
    s = ActionSettings.parse(
        {
            "metric": None,
            "instance": None,
            "view": "VALUE",
            "theme": 7,
            "cpuMode": "fast",
            "unit": None,
            "lhm": "maybe",
            "lhmPort": "70000",
            "levels": ["cpu.usage", 80],
        }
    )
    assert s == ActionSettings()


def test_values_of_other_types():
    s = ActionSettings.parse({"metric": 5, "instance": 0, "view": None, "theme": None, "cpuMode": None})
    assert (s.metric, s.instance, s.view, s.theme, s.cpu_mode) == ("5", "", "history", "mono", "utility")


ON_OFF = [("on", True), ("ON", True), ("true", True), ("1", True), (True, True), (1, True), ("off", False),
          ("", False), (False, False), (None, False)]  # fmt: skip


@pytest.mark.parametrize(("value", "on"), ON_OFF)
def test_lhm_on_and_off(value, on):
    assert ActionSettings.parse({"lhm": value}).lhm is on


@pytest.mark.parametrize(("value", "port"), [("8086", 8086), (" 9000 ", 9000), (9000, 9000), ("0", 8085),
                                             ("65536", 8085), ("-1", 8085), ("port", 8085), (None, 8085),
                                             ("80.5", 8085), ("65535", 65535)])  # fmt: skip
def test_the_lhm_port(value, port):
    assert ActionSettings.parse({"lhmPort": value}).lhm_port == port


@pytest.mark.parametrize(("value", "bits"), [("bits", True), ("bytes", False), ("BYTES", True), ("", True)])
def test_the_network_unit(value, bits):
    assert ActionSettings.parse({"unit": value}).bits is bits


def test_options_and_sensor_options():
    s = ActionSettings.parse({"cpuMode": "time", "unit": "bytes", "lhm": "on", "lhmPort": "8086"})
    assert s.options() == Options(cpu_mode="time", bits=False)
    assert s.sensor_options() == SensorOptions(lhm=True, lhm_port=8086)
    assert ActionSettings().options() == Options() and ActionSettings().sensor_options() == SensorOptions()


def test_settings_are_values():
    a, b = ActionSettings.parse({"theme": "status"}), ActionSettings.parse({"theme": "status"})
    assert a == b
    with pytest.raises(AttributeError):
        a.theme = "mono"  # type: ignore[misc]
