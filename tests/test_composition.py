"""The composition roots: the library facade (system_monitor) and the plugin (system_monitor.main)."""

import sys
import threading

import pytest
import websocket

import system_monitor
from system_monitor import main as plugin_main
from system_monitor.adapters.simulator import simulated_machine
from system_monitor.adapters.streamdock.actions.base import MetricAction
from system_monitor.adapters.streamdock.runtime.logger import Logger
from system_monitor.adapters.streamdock.runtime.plugin import Plugin
from system_monitor.application.monitor import start_thread
from system_monitor.library import SIMULATOR_ENV

ARGS = ["-port", "5", "-pluginUUID", "u", "-registerEvent", "registerPlugin", "-info", "{}"]
PREFIX = "com.unotakashi.systemmonitor."


@pytest.fixture
def logged(monkeypatch):
    lines = []
    for level in ("info", "warning", "error"):
        monkeypatch.setattr(Logger, level, classmethod(lambda cls, m, level=level: lines.append((level, m))))
    return lines


def test_the_public_api():
    expected = {"ACTIONS", "ACTION_METRICS", "METRICS", "SIMULATOR_ENV", "Machine", "Metric", "MonitorError",
                "NoAccess", "NotAvailable", "NotFound", "Options", "Reading", "SensorOptions", "SimulatorSetting",
                "SourceOffline", "UnsafeRequest", "__version__", "open_machine", "read", "snapshot"}  # fmt: skip
    assert set(system_monitor.__all__) == expected
    assert all(hasattr(system_monitor, name) for name in system_monitor.__all__)
    assert system_monitor.__version__ == "0.1.0" and system_monitor.SIMULATOR_ENV == SIMULATOR_ENV


def test_the_public_api_reads_the_simulator():
    machine = system_monitor.open_machine("1")
    s = system_monitor.snapshot(machine, interval=0)
    reading = system_monitor.read(system_monitor.METRICS["cpu.usage"], s.samples["cpu"])
    assert isinstance(reading, system_monitor.Reading) and reading.unit == "%" and reading.number is not None
    with pytest.raises(system_monitor.SimulatorSetting):
        system_monitor.open_machine("nope")


def test_build_plugin_wires_the_machine_into_the_actions(monkeypatch):
    monkeypatch.setattr(websocket.WebSocketApp, "run_forever", lambda self: pytest.fail("connected"))
    machine = simulated_machine("minimal")
    plugin = plugin_main.build_plugin(0, "uuid", "registerPlugin", machine=machine, connect=False)
    assert isinstance(plugin, Plugin) and plugin.plugin_uuid == "uuid" and plugin.ws.url == "ws://127.0.0.1:0"
    action = plugin._create_action(PREFIX + "cpu", "k", {"metric": "cpu.clock"}, plugin)
    assert isinstance(action, MetricAction) and action.registry.machine is machine and action.plugin is plugin
    assert action.registry._run is start_thread and action.registry._log is Logger  # threads; the plugin's log
    assert plugin._create_action(PREFIX + "nope", "x", {}, plugin) is None


def test_build_plugin_opens_the_machine_the_environment_names(monkeypatch):
    monkeypatch.setenv(SIMULATOR_ENV, "busy")
    plugin = plugin_main.build_plugin(0, "uuid", "registerPlugin", connect=False)
    action = plugin._create_action(PREFIX + "gpu", "g", {}, plugin)
    assert action.registry.machine.platform == "simulator"
    assert action.registry.machine.sources["gpu"] == "simulator (busy)"


def test_build_plugin_connects_by_default(monkeypatch):
    connected = threading.Event()
    monkeypatch.setattr(websocket.WebSocketApp, "run_forever", lambda self: connected.set())
    plugin = plugin_main.build_plugin(1234, "uuid", "registerPlugin", machine=simulated_machine())
    assert connected.wait(2) and plugin.stopped.wait(2) and plugin.ws.url == "ws://127.0.0.1:1234"


def test_parse_args():
    args = plugin_main.parse_args(ARGS)
    assert (args.port, args.pluginUUID, args.registerEvent, args.info) == (5, "u", "registerPlugin", "{}")
    with pytest.raises(SystemExit):
        plugin_main.parse_args(["-port", "x", "-pluginUUID", "u", "-registerEvent", "r", "-info", "{}"])


def test_main_runs_until_the_connection_closes(monkeypatch, logged):
    built = []

    class FakePlugin:
        stopped = threading.Event()

    FakePlugin.stopped.set()  # Stream Dock closes the connection at once

    def fake_build(port, uuid, event, machine=None, connect=True, trace=False):
        built.append((port, uuid, event, machine, connect, trace))
        return FakePlugin()

    slept = []
    monkeypatch.setattr(plugin_main, "build_plugin", fake_build)
    monkeypatch.setattr(plugin_main, "sleep", slept.append)
    plugin_main.main(ARGS)
    assert built == [(5, "u", "registerPlugin", None, True, False)] and slept == [1.0]  # the SDK's start-up pause
    assert logged == [("info", "plugin start"), ("info", "plugin stopped")]


def test_main_reads_sys_argv(monkeypatch, logged):
    class Stopped:
        stopped = threading.Event()

    Stopped.stopped.set()
    built = []
    monkeypatch.setattr(sys, "argv", ["main.py", *ARGS])
    monkeypatch.setattr(plugin_main, "build_plugin", lambda *a, **k: built.append(a) or Stopped())
    plugin_main.main(startup_delay=0)
    assert built == [(5, "u", "registerPlugin")] and ("info", "plugin stopped") in logged


def test_main_waits_while_the_connection_is_open(monkeypatch, logged):
    stopped = threading.Event()

    class OpenPlugin:
        pass

    OpenPlugin.stopped = stopped
    monkeypatch.setattr(plugin_main, "build_plugin", lambda *a, **k: OpenPlugin())
    t = threading.Thread(target=plugin_main.main, args=(ARGS,), kwargs={"startup_delay": 0}, daemon=True)
    t.start()
    t.join(0.2)
    assert t.is_alive()  # still connected
    stopped.set()
    t.join(5)
    assert not t.is_alive() and logged[-1] == ("info", "plugin stopped")


def test_main_ends_when_the_connection_is_refused_before_it_is_watched(monkeypatch, logged):
    """Stream Dock refuses (or drops) the connection before main() waits for it."""
    monkeypatch.setattr(websocket.WebSocketApp, "run_forever", lambda self: None)
    monkeypatch.setenv(SIMULATOR_ENV, "1")
    t = threading.Thread(target=plugin_main.main, args=(ARGS,), kwargs={"startup_delay": 0}, daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive() and logged[-1] == ("info", "plugin stopped")


def test_missing_arguments_are_logged(monkeypatch, logged, capsys):
    monkeypatch.setattr(plugin_main, "build_plugin", lambda *a, **k: pytest.fail("started anyway"))
    for argv in ([], ["-port", "5"], ARGS[:-2]):
        with pytest.raises(SystemExit) as e:
            plugin_main.main(argv, startup_delay=0)
        assert e.value.code == 2
    missing = "not starting: Stream Dock's arguments are missing (-port, -pluginUUID, -registerEvent, -info)"
    assert logged == [("error", missing)] * 3
    assert "required" in capsys.readouterr().err


def test_the_plugin_refuses_to_start_with_an_unknown_simulator_value(monkeypatch, logged):
    monkeypatch.setenv(SIMULATOR_ENV, "mutli")
    monkeypatch.setattr(plugin_main, "Plugin", lambda *a, **k: pytest.fail("connected anyway"))
    with pytest.raises(SystemExit) as e:
        plugin_main.main(ARGS, startup_delay=0)
    assert e.value.code == 2
    assert logged[0] == ("info", "plugin start") and logged[1][0] == "error"
    assert logged[1][1].startswith("not starting: ") and "mutli" in logged[1][1] and len(logged) == 2


def test_the_trace_logs_every_reading(monkeypatch):
    """SYSTEM_MONITOR_TRACE=1 logs each sample (the binary's smoke test checks real CPU values with it)."""
    lines = []
    monkeypatch.setattr(plugin_main.Logger, "info", classmethod(lambda cls, m: lines.append(m)))
    assert plugin_main.tracing({"SYSTEM_MONITOR_TRACE": "1"}) and not plugin_main.tracing({})
    assert not plugin_main.tracing({"SYSTEM_MONITOR_TRACE": "yes"})
    monkeypatch.setenv("SYSTEM_MONITOR_TRACE", "1")
    assert plugin_main.tracing()
    plugin = plugin_main.build_plugin(0, "u", "r", machine=simulated_machine("1"), connect=False, trace=True)
    registry = plugin._create_action("com.unotakashi.systemmonitor.cpu", "c", {}, plugin).registry
    registry.sampler("memory")._outcome()
    assert lines and lines[0].startswith("reading memory|: MemorySample(")
    quiet = plugin_main.build_plugin(0, "u", "r", machine=simulated_machine("1"), connect=False)
    lines.clear()
    quiet._create_action("com.unotakashi.systemmonitor.cpu", "c", {}, quiet).registry.sampler("memory")._outcome()
    assert lines == []
