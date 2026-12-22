"""The presenter (adapters/streamdock/presenter.py): a sampler's view and an action's settings -> a plain Picture."""

import pytest

from system_monitor.adapters.render import Picture
from system_monitor.adapters.streamdock import presenter
from system_monitor.adapters.streamdock.settings import ActionSettings
from system_monitor.application.monitor import MISSING, SourceView
from system_monitor.domain.metrics import METRICS, metric
from system_monitor.domain.samples import (
    AdapterInfo,
    CpuSample,
    DiskSample,
    GpuInfo,
    GpuSample,
    MemorySample,
    NetworkSample,
    SensorInfo,
    VolumeInfo,
)
from tests.factories import BOARD, CPU_PACKAGE, FAN_1, FAN_2, offline, ok, sensors

GB = 1024**3
S = ActionSettings
GPU = GpuInfo("nvml:GPU-1", "NVIDIA GeForce RTX 4090")
C = VolumeInfo("C:\\", "C:", True)
ALL = AdapterInfo("", "All adapters")
SNAPSHOT = sensors({FAN_1: 0, FAN_2: 900, CPU_PACKAGE: 91, BOARD: 35})


def cpu(usage=30.0, clock=4700.0, core=50.0):
    return CpuSample(usage, None, core, clock, 32)


def net(down=None, up=None):
    return NetworkSample(ALL, down, up)


def disk(used=61.4, free=736 * GB, total=1907 * GB, volume=C, **changes):
    return DiskSample(volume, total, free, used, **changes)


def show(action, state, **settings):
    return presenter.picture(action, S(**settings), state)


# --- statuses ---


def test_waiting_nothing_read_yet():
    assert show("cpu", SourceView()) == Picture("CPU", "--", "%", "", "USAGE")
    assert show("network", SourceView(), metric="network.up", bits=False) == Picture("Network", "--", "MB/s", "", "UP")
    assert show("sensors", SourceView()) == Picture("Sensor", "--", "", "", "")  # fan or temperature: not known yet
    assert show("cpu", SourceView(), metric="cpu.temperature") == Picture("CPU", "--", "\u00b0C", "", "TEMP")


def test_missing_says_why():
    p = show("gpu", SourceView(MISSING, reason="NO SENSOR", error="no GPU"), theme="status", view="value")
    assert p == Picture("GPU", "N/A", "", "", "NO SENSOR", "missing", dim=True, theme="status", view="value")
    p = show("disk", SourceView(MISSING, reason="NOT FOUND"), instance="Z:\\")
    assert (p.label, p.value, p.caption, p.tone, p.dim) == ("Z:", "N/A", "NOT FOUND", "missing", True)
    assert show("sensors", SourceView(MISSING, reason="NO ACCESS")).caption == "NO ACCESS"


def test_offline_before_the_first_answer():
    assert show("cpu", offline()) == Picture("CPU", "--", "%", "", "OFFLINE", "offline", dim=True)
    assert show("cpu", offline(reason="")).caption == "OFFLINE"
    assert show("network", offline(reason="GONE")).caption == "GONE"


def test_offline_keeps_the_last_value_dimmed():
    p = show("cpu", offline(cpu(20.0), cpu(30.0)))
    assert p == Picture("CPU", "30", "%", "4.70 GHz", "OFFLINE", "offline", False, True, 30.0, (20.0, 30.0))
    assert show("cpu", offline(cpu(30.0), reason="")).caption == "OFFLINE"


def test_offline_scaled_metrics_keep_their_bar():
    """A fan in rpm has no natural scale: its dimmed bar is the last level of the graph, as in the design."""
    view = offline(sensors({FAN_1: 1500}), sensors({FAN_1: 750}))
    p = show("sensors", view)
    assert (p.value, p.unit, p.caption, p.tone, p.dim) == ("750", "rpm", "OFFLINE", "offline", True)
    assert p.history == (100.0, 50.0) and p.level == 50.0


def test_a_reading():
    p = show("cpu", ok(cpu(20.0), cpu(32.5)))
    assert p == Picture("CPU", "33", "%", "4.70 GHz", "USAGE", level=32.5, history=(20.0, 32.5))


def test_theme_and_view_come_from_the_settings():
    p = show("cpu", ok(cpu()), theme="accent", view="value")
    assert (p.theme, p.view) == ("accent", "value")


# --- "--" before the second reading, "N/A" after ---


def test_a_rate_needs_two_readings():
    p = show("network", ok(net()))
    assert (p.value, p.unit, p.caption, p.tone, p.dim, p.history) == ("--", "Mb/s", "DOWN", "normal", False, (None,))
    p = show("cpu", ok(CpuSample()))
    assert (p.value, p.unit, p.caption, p.dim) == ("--", "%", "USAGE", False)
    p = show("network", SourceView("ok", net(), ()))  # no history at all: still waiting
    assert p.value == "--"


def test_no_value_after_two_readings_means_no_sensor():
    p = show("network", ok(net(), net()))
    assert p == Picture("Network", "N/A", "", "", "NO SENSOR", "missing", dim=True)
    p = show("gpu", ok(GpuSample(GPU), GpuSample(GPU, temperature=40.0)), metric="gpu.fan")
    assert (p.value, p.sub, p.caption) == ("N/A", "40\u00b0C", "NO SENSOR")


# --- warnings ---


@pytest.mark.parametrize(
    ("action", "metric_id", "sample", "tone", "caption"),
    [
        ("cpu", "cpu.usage", cpu(84.9), "normal", "USAGE"),
        ("cpu", "cpu.usage", cpu(85.0), "high", "HIGH"),
        ("cpu", "cpu.usage", cpu(95.0), "critical", "CRITICAL"),
        ("cpu", "cpu.core_max", cpu(core=96.0), "high", "HIGH"),
        ("memory", "memory.used", MemorySample(100 * GB, 90 * GB, 90.0), "high", "HIGH"),
        ("gpu", "gpu.temperature", GpuSample(GPU, temperature=79.0), "normal", "TEMP"),
        ("gpu", "gpu.temperature", GpuSample(GPU, temperature=80.0), "high", "HOT"),
        ("gpu", "gpu.temperature", GpuSample(GPU, temperature=90.0), "critical", "CRITICAL"),
        ("disk", "disk.temperature", disk(temperature=66.0), "high", "HOT"),
        ("disk", "disk.used", disk(used=92.0), "high", "LOW SPACE"),
        ("disk", "disk.used", disk(used=96.0), "critical", "LOW SPACE"),
        ("disk", "disk.free", disk(used=96.0, free=4 * GB), "critical", "LOW SPACE"),  # warned by the used share
        ("cpu", "cpu.clock", cpu(99.0, clock=6000.0), "normal", "CLOCK"),  # no warning levels
        ("memory", "memory.swap", MemorySample(1, 1, 50.0, 99.0), "normal", "SWAP"),
    ],
)
def test_warnings_by_family_with_the_default_levels(action, metric_id, sample, tone, caption):
    p = show(action, ok(sample), metric=metric_id)
    assert (p.tone, p.caption, p.badge) == (tone, caption, tone != "normal")


def test_warnings_from_the_sensors_and_the_cpu_temperature():
    p = show("sensors", ok(SNAPSHOT), metric=CPU_PACKAGE.id)  # sensor temperatures: 80 / 90
    assert (p.label, p.value, p.unit, p.sub, p.tone, p.caption) == (
        "CPU Package", "91", "\u00b0C", "Intel Core i9", "critical", "CRITICAL",
    )  # fmt: skip
    p = show("sensors", ok(SNAPSHOT), metric=BOARD.id)
    assert (p.tone, p.caption, p.badge) == ("normal", "TEMP", False)
    p = show("cpu", ok(SNAPSHOT), metric="cpu.temperature")  # the CPU's own: 85 / 95
    assert (p.label, p.value, p.sub, p.tone, p.caption, p.badge) == ("CPU", "91", "CPU Package", "high", "HOT", True)


def test_custom_warning_levels():
    custom = {"cpu.usage": {"high": "50", "critical": "60"}}
    assert show("cpu", ok(cpu(49.0)), levels=custom).caption == "USAGE"
    assert show("cpu", ok(cpu(55.0)), levels=custom).caption == "HIGH"
    assert show("cpu", ok(cpu(65.0)), levels=custom).tone == "critical"
    assert show("cpu", ok(cpu(90.0)), levels={"cpu.usage": {"high": "", "critical": "92"}}).caption == "HIGH"
    p = show("cpu", ok(cpu(99.0)), levels={"cpu.usage": {"high": "off"}})
    assert (p.tone, p.caption, p.badge) == ("normal", "USAGE", False)
    assert show("cpu", ok(cpu(90.0)), levels={"cpu.clock": {"high": "1"}}).caption == "HIGH"  # another metric's
    sensor = {"sensor:" + BOARD.id: {"high": "30", "critical": "40"}}
    assert show("sensors", ok(SNAPSHOT), metric=BOARD.id, levels=sensor).caption == "HOT"


def test_a_fan_at_zero_is_idle_not_an_error():
    p = show("gpu", ok(GpuSample(GPU, temperature=37.0, fan_rpm=0.0)), metric="gpu.fan")
    assert (p.value, p.unit, p.sub, p.caption, p.tone, p.dim) == ("0", "rpm", "37\u00b0C", "IDLE", "normal", False)
    p = show("sensors", ok(SNAPSHOT))  # the first fan, standing still
    assert (p.label, p.value, p.caption) == ("Fan #1", "0", "IDLE")
    assert show("gpu", ok(GpuSample(GPU, fan_rpm=1200.0)), metric="gpu.fan").caption == "FAN"
    assert show("gpu", ok(GpuSample(GPU, fan_percent=0.0)), metric="gpu.fan").caption == "IDLE"  # in % too
    assert show("gpu", ok(GpuSample(GPU, fan_percent=40.0)), metric="gpu.fan").caption == "FAN"


# --- labels ---


def test_labels_per_action():
    assert show("cpu", ok(cpu())).label == "CPU"
    assert show("gpu", ok(GpuSample(GPU, usage=5.0))).label == "GPU"
    assert show("memory", ok(MemorySample(100, 50, 50.0, 3.0))).label == "RAM"
    assert show("memory", ok(MemorySample(100, 50, 50.0, 3.0)), metric="memory.swap").label == "Swap"
    assert show("memory", SourceView(), metric="memory.swap").label == "Swap"
    assert presenter._label("thermal", METRICS["cpu.usage"], None, None, S()) == "THERMAL"


def test_disk_labels():
    assert show("disk", ok(disk())).label == "C:"
    assert show("disk", ok(disk(volume=VolumeInfo("/media/x", "\u30c7\u30fc\u30bf")))).label == "Disk"  # not drawable
    assert show("disk", ok(disk(volume=VolumeInfo("/", "")))).label == "Disk"
    assert show("disk", SourceView(), instance="D:\\").label == "D:"
    assert show("disk", SourceView(), instance="/").label == "/"
    assert show("disk", SourceView(), instance="/mnt/data/").label == "/mnt/data"
    assert show("disk", SourceView()).label == "Disk"


def test_network_labels():
    assert show("network", ok(net(1.0, 1.0)), instance="Ethernet 2").label == "Ethernet 2"
    assert show("network", ok(net(1.0, 1.0)), instance="\u30a4\u30fc\u30b5\u30cd\u30c3\u30c8").label == "Network"
    assert show("network", ok(net(1.0, 1.0))).label == "Network"


def test_sensor_labels():
    odd = SensorInfo("/x/fan/9", "\u30d5\u30a1\u30f3", "fan", "\u30c1\u30c3\u30d7")
    p = show("sensors", ok(sensors({odd: 800.0})))
    assert (p.label, p.sub, p.value) == ("Sensor", "", "800")
    assert show("sensors", ok(SNAPSHOT), metric=FAN_2.id).label == "Fan #2"


# --- the sensors action and the CPU temperature ---


def test_the_sensors_action():
    p = show("sensors", ok(SNAPSHOT), metric=FAN_2.id)
    assert (p.label, p.value, p.unit, p.sub, p.caption) == ("Fan #2", "900", "rpm", "Nuvoton NCT6798D", "FAN")
    p = show("sensors", ok(sensors({BOARD: 35.0, FAN_2: 1100.0})))  # the default: the first fan, not the first
    assert (p.label, p.value) == ("Fan #2", "1100")
    p = show("sensors", ok(sensors({BOARD: 35.0})))  # no fan: the first sensor
    assert (p.label, p.value, p.caption) == ("Motherboard", "35", "TEMP")


def test_a_sensor_that_is_gone_or_none_at_all():
    p = show("sensors", ok(SNAPSHOT), metric="/lpc/0/fan/7")
    assert p == Picture("Sensor", "N/A", "", "", "NOT FOUND", "missing", dim=True)
    p = show("sensors", ok(sensors({})))
    assert p == Picture("Sensor", "N/A", "", "", "NO SENSOR", "missing", dim=True)
    p = show("sensors", ok(sensors({FAN_1: None}), sensors({FAN_1: None})))  # listed, but no value
    assert (p.label, p.value, p.caption) == ("Fan #1", "N/A", "NO SENSOR")


def test_the_cpu_temperature_through_the_sensor_role():
    p = show("cpu", ok(sensors({FAN_1: 900, CPU_PACKAGE: 48.4})), metric="cpu.temperature")
    assert (p.label, p.value, p.unit, p.sub, p.caption) == ("CPU", "48", "\u00b0C", "CPU Package", "TEMP")
    assert p.level == 48.4
    p = show("cpu", ok(sensors({FAN_1: 900, BOARD: 35})), metric="cpu.temperature")
    assert p == Picture("CPU", "N/A", "", "", "NO SENSOR", "missing", dim=True)


def test_shown_metric():
    assert presenter.shown_metric("cpu", S()) is METRICS["cpu.usage"]
    assert presenter.shown_metric("gpu", S(metric="gpu.power")) is METRICS["gpu.power"]
    assert presenter.shown_metric("gpu", S(metric="cpu.usage")) is METRICS["gpu.usage"]  # not one of its own
    m = presenter.shown_metric("sensors", S(metric=BOARD.id), SNAPSHOT)
    assert (m.id, m.name, m.kind) == ("sensor:" + BOARD.id, "Motherboard", "temperature")
    m = presenter.shown_metric("sensors", S(metric="gone"), SNAPSHOT)
    assert (m.id, m.source, m.caption, m.kind) == ("sensor:gone", "sensors", "", "")
    assert presenter.shown_metric("sensors", S(), cpu()).id == "sensor:"  # not a snapshot (yet)


# --- the history graph ---


def test_natural_levels_with_gaps():
    view = ok(cpu(10.0), CpuSample(), cpu(30.0), cpu(150.0))
    p = show("cpu", view)
    assert p.history == (10.0, None, 30.0, 100.0) and p.level == 100.0


def test_scaled_levels_never_below_the_floor():
    small = ok(net(12_500.0), net(25_000.0))  # 100 and 200 kb/s against the 1 Mb/s floor (125,000 B/s)
    assert show("network", small).history == (10.0, 20.0)
    big = ok(net(250_000.0), net(None), net(500_000.0))  # above it: relative to the largest, with a gap
    p = show("network", big)
    assert p.history == (50.0, None, 100.0) and p.level == 100.0
    p = show("cpu", ok(cpu(clock=500.0), cpu(clock=250.0)), metric="cpu.clock")  # clocks: 1000 MHz at least
    assert p.history == (50.0, 25.0) and p.level == 25.0


def test_a_sample_of_another_shape_is_a_gap():
    p = show("cpu", ok(cpu(20.0), object(), cpu(40.0)))
    assert p.history == (20.0, None, 40.0)
    p = show("network", ok(object(), net(125_000.0)))
    assert p.history == (None, 100.0)


def test_no_number_in_the_whole_history():
    assert presenter._history("network", METRICS["network.down"], ok(net(), net()), S()) == (None, None)
    assert presenter._history("network", METRICS["network.down"], SourceView(), S()) == ()


def test_a_scaled_reading_without_history_has_no_level():
    p = show("network", SourceView("ok", net(10_000.0, 1.0), ()))
    assert (p.value, p.unit, p.level, p.history) == ("80.0", "kb/s", None, ())


def test_the_sensors_history_follows_the_chosen_sensor():
    view = ok(sensors({FAN_1: 1000.0, FAN_2: 500.0}), sensors({FAN_1: 2000.0, FAN_2: 250.0}))
    assert show("sensors", view).history == (50.0, 100.0)
    assert show("sensors", view, metric=FAN_2.id).history == (50.0, 25.0)  # below the 1000 rpm floor
    temps = ok(sensors({CPU_PACKAGE: 40.0}), sensors({BOARD: 30.0}), sensors({CPU_PACKAGE: 60.0}))
    assert show("cpu", temps, metric="cpu.temperature").history == (40.0, None, 60.0)


# --- the unit beside "--" ---


@pytest.mark.parametrize(
    ("metric_id", "unit"),
    [
        ("cpu.usage", "%"),
        ("cpu.core_max", "%"),
        ("cpu.clock", "GHz"),
        ("cpu.temperature", "\u00b0C"),
        ("gpu.usage", "%"),
        ("gpu.memory", "GB"),
        ("gpu.temperature", "\u00b0C"),
        ("gpu.fan", "rpm"),
        ("gpu.power", "W"),
        ("gpu.clock", "GHz"),
        ("memory.used", "%"),
        ("memory.used_bytes", "GB"),
        ("memory.swap", "%"),
        ("disk.used", "%"),
        ("disk.free", "GB"),
        ("disk.activity", "%"),
        ("disk.read", "MB/s"),
        ("disk.write", "MB/s"),
        ("disk.temperature", "\u00b0C"),
        ("network.down", "Mb/s"),
        ("network.up", "Mb/s"),
    ],
)
def test_read_unit_for_every_metric(metric_id, unit):
    assert presenter.read_unit(METRICS[metric_id], S()) == unit
    action = metric_id.split(".")[0]
    assert show(action, SourceView(), metric=metric_id).unit == unit


def test_read_unit_follows_the_settings_and_the_sensor_kind():
    assert presenter.read_unit(METRICS["network.down"], S(bits=False)) == "MB/s"
    assert presenter.read_unit(presenter.shown_metric("sensors", S()), S()) == ""
    fan = presenter.shown_metric("sensors", S(metric=SNAPSHOT.ordered()[0].id), SNAPSHOT)
    assert presenter.read_unit(fan, S()) == "rpm"
    assert presenter.read_unit(presenter.shown_metric("sensors", S(metric=BOARD.id), SNAPSHOT), S()) == "\u00b0C"
    temperature = presenter.shown_metric("sensors", S(metric=BOARD.id), SNAPSHOT)
    assert presenter.read_unit(temperature, S()) == "\u00b0C"
    assert presenter.read_unit(metric("cpu", "cpu.temperature"), S()) == "\u00b0C"


def test_the_used_memory_in_gb_before_and_after_the_first_reading():
    assert show("memory", SourceView(), metric="memory.used_bytes").unit == "GB"  # not "-- B"
    p = show("memory", ok(MemorySample(128 * GB, 56 * GB, 43.75)), metric="memory.used_bytes")
    assert (p.value, p.unit, p.sub, p.level) == ("56.0", "GB", "44 % of 128 GB", 43.75)


def test_a_view_of_the_previous_source_waits_for_the_new_one():
    """The metric just changed (cpu.usage -> cpu.temperature) while a CPU sample was on its way: no error, "--"."""
    from system_monitor.domain.samples import CpuSample

    old = SourceView("ok", CpuSample(usage=10.0), (CpuSample(usage=10.0),))
    assert show("cpu", old, metric="cpu.temperature") == Picture("CPU", "--", "\u00b0C", "", "TEMP")


def test_a_rate_that_restarts_for_one_reading_shows_dashes_not_no_sensor():
    """A counter reset or an adapter that came or went gives one None after valid readings: "--", not N/A."""
    from system_monitor.domain.samples import AdapterInfo, NetworkSample

    net = AdapterInfo("", "All adapters")
    samples = (NetworkSample(net, 1000.0, 10.0), NetworkSample(net, 2000.0, 20.0), NetworkSample(net, None, None))
    p = show("network", SourceView("ok", samples[-1], samples))
    assert (p.value, p.tone, p.dim, p.caption) == ("--", "normal", False, "DOWN")
    never = tuple(NetworkSample(net, None, None) for _ in range(3))
    p = show("network", SourceView("ok", never[-1], never))
    assert (p.value, p.caption, p.dim) == ("N/A", "NO SENSOR", True)  # never had a value: really missing


def test_the_cpu_temperature_line_is_drawable():
    """A sensor renamed in LibreHardwareMonitor (or a free-text hwmon label) must not reach the picture as boxes."""
    from system_monitor.domain.samples import CPU_TEMPERATURE, TEMPERATURE, SensorInfo, SensorSnapshot

    sensor = SensorInfo("/intelcpu/0/temperature/0", "CPU\u6e29\u5ea6", TEMPERATURE, "Intel", CPU_TEMPERATURE)
    snap = SensorSnapshot((sensor,), {sensor.id: 50.0})
    p = show("cpu", SourceView("ok", snap, (snap,)), metric="cpu.temperature")
    assert p.value == "50" and p.sub == ""
