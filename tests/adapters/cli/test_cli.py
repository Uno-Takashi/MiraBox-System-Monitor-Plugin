"""The command line (adapters/cli/app.py), in process on the simulator, and as a subprocess."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from system_monitor.adapters.cli import app
from system_monitor.adapters.simulator import GPU, simulated_machine
from system_monitor.application.ports import SensorOptions
from system_monitor.application.use_cases import Snapshot
from system_monitor.domain.errors import NoAccess, NotAvailable
from system_monitor.domain.metrics import ACTION_METRICS
from system_monitor.domain.samples import CpuSample, MemorySample, SensorInfo
from system_monitor.library import SIMULATOR_ENV
from tests.factories import BOARD, CPU_PACKAGE, FAN_1, sensors

ROOT = Path(__file__).resolve().parents[3]
FIXED_METRICS = sum(len(ids) for ids in ACTION_METRICS.values())  # 21; the sensors action adds one row per sensor
ROW_KEYS = ["action", "metric", "name", "value", "text", "unit", "sub", "status", "reason"]


@pytest.fixture(autouse=True)
def no_simulator_setting(monkeypatch):
    """Whatever the developer exported: the tests choose the simulator themselves."""
    monkeypatch.delenv(SIMULATOR_ENV, raising=False)


def cli(*argv, machine=None):
    """Run the command line; (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    factory = (lambda scenario: machine) if machine is not None else None
    with pytest.raises(SystemExit) as e:
        app.run(list(argv), out, err, factory)
    return e.value.code, out.getvalue(), err.getvalue()


def status(*argv, scenario="1"):
    code, out, err = cli("--simulator", scenario, "status", "--interval", "0.1", *argv)
    assert code == 0, err
    return out


def rows(out):
    return {(r["action"], r["metric"]): r for r in json.loads(out)["metrics"]}


# --- status ---


def test_status_prints_every_metric_by_action():
    out = status()
    lines = out.splitlines()
    assert lines[0] == "System Monitor 0.1.0 on simulator" and lines[1] == ""
    sections = [line for line in lines if line and not line.startswith(" ")][1:]
    assert sections == [f"{a.upper()}  (simulator (1))" for a in ("cpu", "gpu", "memory", "disk", "network", "sensors")]
    width = max(len(n) for n in ("Busiest core", "Memory (VRAM)", "Swap / page file", "Motherboard"))
    usage = next(line for line in lines if line.startswith("  Usage"))
    assert usage.startswith(f"  {'Usage':<{width}}  ") and usage.endswith(" GHz")  # the clock beside it
    assert "  Fan #1" in out and "  CPU Package" in out and "N/A" not in out
    assert all(line == line.rstrip() for line in lines)


def test_status_as_json():
    data = json.loads(status("--json"))
    assert list(data) == ["version", "platform", "sources", "metrics"]
    assert data["version"] == "0.1.0" and data["platform"] == "simulator"
    assert data["sources"] == {s: "simulator (1)" for s in ("cpu", "memory", "gpu", "disk", "network", "sensors")}
    assert len(data["metrics"]) == FIXED_METRICS + 5
    assert all(list(r) == ROW_KEYS for r in data["metrics"])
    assert all(r["status"] == "ok" and r["reason"] == "" for r in data["metrics"])
    by = {(r["action"], r["metric"]): r for r in data["metrics"]}
    usage = by["cpu", "cpu.usage"]
    assert usage["name"] == "Usage" and usage["unit"] == "%" and usage["text"] == f"{round(usage['value'])} %"
    assert by["cpu", "cpu.temperature"]["sub"] == "CPU Package" and by["cpu", "cpu.temperature"]["unit"] == "\u00b0C"
    fan = by["sensors", "sensor:/lpc/nct6798d/0/fan/1"]
    assert fan["name"] == "Fan #1" and fan["unit"] == "rpm" and fan["sub"] == "Nuvoton NCT6798D"
    assert by["disk", "disk.free"]["sub"] == "of 1.86 TB" and by["network", "network.down"]["unit"].endswith("b/s")


def test_status_of_the_busy_and_the_minimal_pc():
    busy = rows(status("--json", scenario="busy"))
    assert busy["disk", "disk.used"]["value"] == 96.2 and busy["cpu", "cpu.usage"]["value"] >= 84
    minimal = rows(status("--json", scenario="minimal"))
    gpu = [r for (action, _), r in minimal.items() if action == "gpu"]
    assert len(gpu) == 6
    assert all((r["status"], r["reason"], r["sub"]) == ("missing", "NO SENSOR", "no GPU") for r in gpu)
    assert minimal["cpu", "cpu.clock"] == {**minimal["cpu", "cpu.clock"], "status": "missing", "text": "N/A",
                                           "unit": "GHz", "reason": "NO SENSOR"}  # fmt: skip
    assert minimal["cpu", "cpu.temperature"]["reason"] == "NO SENSOR"
    assert minimal["sensors", "sensors"] == {
        "action": "sensors", "metric": "sensors", "name": "Sensors", "value": None, "text": "N/A", "unit": "",
        "sub": "no sensor source in this simulation", "status": "missing", "reason": "NO SENSOR",
    }  # fmt: skip
    out = status(scenario="minimal")
    assert "  Clock                      N/A  NO SENSOR: " in out  # the reason, then what else is known
    assert "SENSORS  (simulator (minimal))\n  Sensors" in out


def test_status_options_choose_the_volume_gpu_and_adapter():
    picked = rows(status("--json", "--volume", "D:\\", "--gpu", GPU.id, "--adapter", "Ethernet"))
    assert picked["disk", "disk.used"]["text"] == "2 %" and picked["gpu", "gpu.usage"]["status"] == "ok"
    gone = rows(status("--json", "--volume", "Z:\\", "--gpu", "nope", "--adapter", "Wi-Fi"))
    for metric in ("disk.used", "gpu.usage", "network.down"):
        row = gone[metric.split(".")[0], metric]
        assert (row["status"], row["reason"]) == ("missing", "NOT FOUND") and "is not there" in row["sub"]


def test_the_interval_between_the_two_readings(monkeypatch):
    slept = []
    monkeypatch.setattr("system_monitor.library.sleep", slept.append)
    for interval, expected in (("0.1", 0.1), ("2.5", 2.5), ("10", 10.0)):
        code, _, _ = cli("--simulator", "status", "--interval", interval)
        assert code == 0 and slept[-1] == expected
    cli("--simulator", "status")
    assert slept[-1] == 1.0  # the default


@pytest.mark.parametrize("interval", ["0", "0.01", "0.09", "-3", "10.5", "15", "60", "soon", "nan"])
def test_an_interval_outside_0_1_to_10_seconds_is_a_usage_error(monkeypatch, interval):
    """Shorter than 0.1 s measures noise; longer than 10 s, with the passes themselves, would exceed the gap after
    which usage and rates restart (all N/A): refused up front."""
    slept = []
    monkeypatch.setattr("system_monitor.library.sleep", slept.append)
    code, _, err = cli("--simulator", "status", "--interval", interval)
    assert code == 2 and "--interval" in err and slept == []


class SlowClock:
    """A clock that the sleep advances, and that every read of a slow source advances too."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def slow_machine(clock: SlowClock, sensor_seconds: float):
    """psutil-backed CPU and network on fakes that use `clock`, and a sensor source that takes `sensor_seconds` per
    read before failing (LibreHardwareMonitor turned on but stopped: a connect timeout on Windows)."""
    from collections import namedtuple

    from system_monitor.adapters.system import PsutilCpu, PsutilNetwork
    from system_monitor.domain.errors import SourceOffline
    from tests.application.fakes import make_machine

    times = namedtuple("scputimes", "user system idle")
    stat = namedtuple("snicstats", "isup duplex speed mtu flags")
    io = namedtuple("snetio", "bytes_sent bytes_recv packets_sent packets_recv errin errout dropin dropout")

    class Psutil:
        def cpu_times(self, percpu=False):
            return [times(clock.now * 0.3, 0.0, clock.now * 0.7)] * 4

        def cpu_freq(self):
            return None

        def net_if_stats(self):
            return {"Ethernet": stat(True, 2, 1000, 1500, "")}

        def net_io_counters(self, pernic=False):
            return {"Ethernet": io(int(clock.now * 1000), int(clock.now * 8000), 0, 0, 0, 0, 0, 0)}

    class StoppedLhm:
        def read(self):
            clock.now += sensor_seconds
            raise SourceOffline("LibreHardwareMonitor does not answer")

    ps = Psutil()
    return make_machine(
        cpu=PsutilCpu(ps, use_freq=False, clock=clock),
        network=PsutilNetwork(ps, clock),
        sensors=lambda options: StoppedLhm(),
    )


def test_the_longest_interval_still_gives_usage_and_rates_with_a_slow_source(monkeypatch):
    """Each source is read again after the interval plus the rest of both passes: with the longest interval allowed
    and a stopped LibreHardwareMonitor costing 2 s per pass, the CPU usage and the network rates are still there."""
    clock = SlowClock()
    monkeypatch.setattr("system_monitor.library.sleep", lambda seconds: setattr(clock, "now", clock.now + seconds))
    machine = slow_machine(clock, sensor_seconds=2.0)
    code, out, _ = cli("status", "--json", "--lhm", "--interval", str(app.MAX_INTERVAL), machine=machine)
    rows = {r["metric"]: r for r in json.loads(out)["metrics"]}
    assert code == 0 and rows["cpu.usage"]["value"] == pytest.approx(30.0)
    assert rows["network.down"]["value"] == pytest.approx(8000.0) and rows["network.up"]["value"] == pytest.approx(
        1000.0
    )
    assert rows["sensors"]["reason"] == "OFFLINE"


def test_why_15_seconds_was_too_long():
    """With a 15 s interval and a 2 s pass, every source is read again more than 15 s later: usage and rates restart
    and all show N/A. (That is what the command line accepted before.)"""
    from system_monitor.application.ports import SensorOptions
    from system_monitor.application.use_cases import read_all

    clock = SlowClock()
    machine = slow_machine(clock, sensor_seconds=2.0)
    s = read_all(machine, SensorOptions(lhm=True), lambda seconds: setattr(clock, "now", clock.now + seconds), 15.0)
    assert s.samples["cpu"].usage is None and s.samples["network"].down_rate is None


def test_the_lhm_options_reach_the_sensor_source():
    machine = simulated_machine("1")
    asked = []
    real = machine.sensors
    machine.sensors = lambda options: asked.append(options) or real(options)
    code, _, _ = cli("status", "--interval", "0.1", "--lhm", "--lhm-port", "8086", machine=machine)
    assert code == 0 and set(asked) == {SensorOptions(True, 8086)}
    asked.clear()
    cli("list", "--lhm-port", "nonsense", machine=machine)
    assert set(asked) == {SensorOptions(False, 8085)}


# --- list ---


def test_list():
    code, out, _ = cli("--simulator", "list")
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "GPUs:" and lines[1] == f"  {GPU.id:<40} {GPU.name}"
    assert lines[2:6] == ["Volumes:", f"  {'C:' + chr(92):<40} C: (system)", f"  {'D:' + chr(92):<40} D:",
                          f"  {'E:' + chr(92):<40} E:"]  # fmt: skip
    assert lines[6:8] == ["Network adapters:", f"  {'Ethernet':<40} Ethernet"]  # not "" (all adapters)
    assert lines[8] == "Sensors:" and lines[9] == f"  {'/lpc/nct6798d/0/fan/1':<40} Fan #1 (Nuvoton NCT6798D) [fan]"
    assert lines[-1].endswith("GPU Core (NVIDIA GeForce RTX 4090) [temperature]") and len(lines) == 14


def test_list_as_json():
    code, out, _ = cli("--simulator", "list", "--json")
    data = json.loads(out)
    assert code == 0 and list(data) == ["gpus", "volumes", "adapters", "sensors", "errors"]
    assert data["gpus"] == [{"id": GPU.id, "name": GPU.name}] and data["errors"] == {}
    assert data["adapters"] == [{"id": "Ethernet", "name": "Ethernet"}]
    assert data["sensors"][2] == {"id": "/intelcpu/0/temperature/0", "name": "CPU Package (Intel Core i9-14900KF)",
                                  "kind": "temperature"}  # fmt: skip


def test_list_reports_a_source_that_fails_and_lists_the_rest():
    code, out, _ = cli("--simulator", "minimal", "list")
    assert code == 0
    assert out.splitlines() == [
        "GPUs:", "  (none)", "Volumes:", f"  {'C:' + chr(92):<40} C: (system)", "Network adapters:",
        f"  {'Ethernet':<40} Ethernet", "Sensors:", "  (none)",
        "sensors: NO SENSOR: no sensor source in this simulation",
    ]  # fmt: skip
    machine = simulated_machine("1")

    def broken():
        raise RuntimeError("driver crashed")

    machine.gpus.gpus = broken
    code, out, _ = cli("list", "--json", machine=machine)
    data = json.loads(out)
    assert code == 0 and data["errors"] == {"gpu": "ERROR: driver crashed"} and data["gpus"] == []
    assert len(data["volumes"]) == 3 and len(data["sensors"]) == 5


# --- status rows for missing sources and metrics ---


def test_status_rows_when_nothing_was_read():
    rows_ = app.status_rows(Snapshot())
    assert len(rows_) == FIXED_METRICS + 1
    assert all((r["status"], r["text"], r["value"]) == ("missing", "N/A", None) for r in rows_)
    assert {r["sub"] for r in rows_} == {"not read", "no sensor source"} and {r["reason"] for r in rows_} == {"ERROR"}


def test_status_rows_tell_a_missing_source_from_a_failing_one():
    s = Snapshot(errors={"cpu": RuntimeError("boom"), "gpu": NotAvailable("no GPU"), "sensors": NoAccess("admin")})
    by = {(r["action"], r["metric"]): r for r in app.status_rows(s)}
    assert (by["cpu", "cpu.usage"]["status"], by["cpu", "cpu.usage"]["reason"], by["cpu", "cpu.usage"]["sub"]) == (
        "error", "ERROR", "boom",
    )  # fmt: skip
    assert (by["gpu", "gpu.fan"]["status"], by["gpu", "gpu.fan"]["reason"]) == ("missing", "NO SENSOR")
    assert (by["cpu", "cpu.temperature"]["status"], by["cpu", "cpu.temperature"]["reason"]) == ("missing", "NO ACCESS")
    assert by["sensors", "sensors"]["reason"] == "NO ACCESS" and by["sensors", "sensors"]["sub"] == "admin"


def test_status_rows_for_metrics_without_a_value():
    unnamed = SensorInfo("/x/fan/3", "Fan #3", "fan")  # no hardware name
    snapshot = sensors({FAN_1: 1200.0, unnamed: None, BOARD: 35.0})
    s = Snapshot(samples={"cpu": CpuSample(usage=40.0), "memory": MemorySample(16, 8, 50.0), "sensors": snapshot})
    by = {(r["action"], r["metric"]): r for r in app.status_rows(s)}
    assert by["cpu", "cpu.clock"] == {"action": "cpu", "metric": "cpu.clock", "name": "Clock", "value": None,
                                      "text": "N/A", "unit": "GHz", "sub": "40 %", "status": "missing",
                                      "reason": "NO SENSOR"}  # fmt: skip
    assert (by["cpu", "cpu.temperature"]["status"], by["cpu", "cpu.temperature"]["reason"]) == ("missing", "NO SENSOR")
    assert (by["memory", "memory.swap"]["sub"], by["memory", "memory.swap"]["status"]) == ("", "missing")
    fan3 = by["sensors", "sensor:/x/fan/3"]
    assert (fan3["status"], fan3["reason"], fan3["text"], fan3["sub"]) == ("missing", "NO SENSOR", "N/A", "")
    assert by["sensors", "sensor:" + FAN_1.id]["text"] == "1200 rpm"
    assert by["sensors", "sensor:" + BOARD.id]["text"] == "35\u00b0C"
    ordered = [m for (action, m) in by if action == "sensors"]
    assert ordered == ["sensor:" + FAN_1.id, "sensor:/x/fan/3", "sensor:" + BOARD.id]  # fans first


def test_the_cpu_temperature_row_comes_from_the_sensor_role():
    s = Snapshot(samples={"sensors": sensors({FAN_1: 900.0, CPU_PACKAGE: 47.6})})
    by = {(r["action"], r["metric"]): r for r in app.status_rows(s)}
    temp = by["cpu", "cpu.temperature"]
    assert (temp["value"], temp["text"], temp["sub"], temp["status"]) == (47.6, "48\u00b0C", "CPU Package", "ok")


def test_the_human_status_details():
    data = {"version": "9", "platform": "test", "sources": {"cpu": "fake"}, "metrics": [
        {**dict.fromkeys(ROW_KEYS, ""), "action": "cpu", "name": "Usage", "text": "5 %", "sub": "4 GHz",
         "status": "ok"},
        {**dict.fromkeys(ROW_KEYS, ""), "action": "cpu", "name": "Clock", "text": "N/A", "sub": "5 %",
         "status": "missing", "reason": "NO SENSOR"},
        {**dict.fromkeys(ROW_KEYS, ""), "action": "gpu", "name": "Fan", "text": "N/A", "status": "missing",
         "reason": "NO SENSOR"},
    ]}  # fmt: skip
    out = io.StringIO()
    app._print_status(data, out)
    assert out.getvalue().splitlines() == [
        "System Monitor 9 on test", "", "CPU  (fake)", "  Usage           5 %  4 GHz",
        "  Clock           N/A  NO SENSOR: 5 %", "", "GPU  ()", "  Fan             N/A  NO SENSOR",
    ]  # fmt: skip


# --- usage, errors and the entry point ---


def test_a_refused_simulator_scenario_is_a_usage_error():
    code, out, err = cli("--simulator", "nope", "status")
    assert code == 2 and out == "" and "unknown simulator scenario 'nope'" in err


def test_the_environment_chooses_the_simulator(monkeypatch):
    monkeypatch.setenv(SIMULATOR_ENV, "busy")
    code, out, _ = cli("status", "--json", "--interval", "0.1")
    assert code == 0 and json.loads(out)["sources"]["cpu"] == "simulator (busy)"
    monkeypatch.setenv(SIMULATOR_ENV, "mutli")
    code, out, err = cli("list")
    assert code == 2 and out == "" and SIMULATOR_ENV in err and "mutli" in err


def test_unknown_commands_and_options_are_usage_errors():
    code, _, err = cli("frob")
    assert code == 2 and "invalid choice: 'frob'" in err  # on the stream the caller gave
    assert cli()[0] == 2  # a command is required
    assert cli("list", "--volume", "C:")[0] == 2  # a status option
    assert cli("--simulator", "status", "--interval", "soon")[0] == 2


def test_version(capsys):
    assert cli("--version")[0] == 0
    assert capsys.readouterr().out == "system-monitor 0.1.0\n"


@pytest.mark.parametrize(
    ("argv", "expanded"),
    [
        (["--simulator", "status"], ["--simulator=1", "status"]),
        (["--simulator", "list", "--json"], ["--simulator=1", "list", "--json"]),
        (["--simulator"], ["--simulator=1"]),
        (["--simulator", "--version"], ["--simulator=1", "--version"]),
        (["--simulator", "busy", "status"], ["--simulator=busy", "status"]),
        (["--simulator", "nope", "list"], ["--simulator=nope", "list"]),
        (["--simulator=minimal", "status"], ["--simulator=minimal", "status"]),
        (["status", "--json"], ["status", "--json"]),
    ],
)
def test_the_simulator_flag_takes_an_optional_scenario(argv, expanded):
    assert app._expand_simulator(argv) == expanded


def test_the_entry_point_reads_sys_argv_and_writes_to_stdout(monkeypatch):
    class Console(io.StringIO):
        errors_set = None

        def reconfigure(self, errors):
            self.errors_set = errors

    console = Console()
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(sys, "argv", ["system-monitor", "--simulator", "list", "--json"])
    with pytest.raises(SystemExit) as e:
        app.run()
    assert e.value.code == 0 and console.errors_set == "replace"  # a character it cannot show is replaced
    assert json.loads(console.getvalue())["adapters"] == [{"id": "Ethernet", "name": "Ethernet"}]


def test_the_entry_point_on_a_plain_stream_and_stderr(monkeypatch, capsys):
    stream = io.StringIO()  # no reconfigure()
    monkeypatch.setattr(sys, "stdout", stream)
    with pytest.raises(SystemExit) as e:
        app.run(["--simulator", "minimal", "list"])
    assert e.value.code == 0 and stream.getvalue().startswith("GPUs:\n  (none)\n")
    with pytest.raises(SystemExit) as e:
        app.run(["--simulator", "x", "list"], out=io.StringIO())
    assert e.value.code == 2 and "unknown simulator scenario 'x'" in capsys.readouterr().err


def test_the_command_line_imports_neither_pillow_nor_websocket():
    code = (
        "import sys; sys.path.insert(0, 'src'); import system_monitor.adapters.cli.app; "
        "assert 'PIL' not in sys.modules and 'websocket' not in sys.modules, sorted(sys.modules)"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


def test_as_a_subprocess():
    env = {k: v for k, v in os.environ.items() if k != SIMULATOR_ENV}
    result = subprocess.run(
        [sys.executable, "cli.py", "--simulator", "busy", "status", "--json", "--interval", "0.1"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["sources"]["gpu"] == "simulator (busy)"
