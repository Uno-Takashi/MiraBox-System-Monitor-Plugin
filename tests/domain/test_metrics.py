"""The metrics of each action, how each is read from its sample, the bar scale, warnings and stepping."""

import math
from dataclasses import replace

import pytest

from system_monitor.domain import metrics as mt
from system_monitor.domain.metrics import (
    ACTION_METRICS,
    ACTIONS,
    BADGES,
    CPU_MODES,
    CRITICAL,
    HIGH,
    METRICS,
    NORMAL,
    Metric,
    Options,
    Reading,
    badge,
    metric,
    parse_levels,
    read,
    scaled,
    sensor_metric,
    sensor_reading,
    step,
    tone,
)
from system_monitor.domain.samples import (
    CPU_TEMPERATURE,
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

GIB, MIB = 1024**3, 1024**2
M = METRICS


def approx(x):
    return pytest.approx(x, rel=1e-9)


# --- the table ---


def test_the_metrics_of_each_action_default_first():
    assert ACTIONS == ("cpu", "gpu", "memory", "disk", "network", "sensors")
    assert ACTION_METRICS == {
        "cpu": ("cpu.usage", "cpu.core_max", "cpu.clock", "cpu.temperature"),
        "gpu": ("gpu.usage", "gpu.memory", "gpu.temperature", "gpu.fan", "gpu.power", "gpu.clock"),
        "memory": ("memory.used", "memory.used_bytes", "memory.swap"),
        "disk": ("disk.used", "disk.free", "disk.activity", "disk.read", "disk.write", "disk.temperature"),
        "network": ("network.down", "network.up"),
        "sensors": (),  # the sensors its source reports
    }


@pytest.mark.parametrize("m", list(METRICS.values()), ids=list(METRICS))
def test_every_metric_is_consistent(m):
    assert m.action == m.id.split(".")[0] and m.action in ACTIONS
    assert m.source in ACTIONS and m.name and m.caption == m.caption.upper()
    assert (m.levels is None) == (m.warning == "")  # warnings have a badge, and only those
    assert m.warning == "" or m.warning in BADGES
    if m.levels:
        assert m.levels[0] <= m.levels[1]
    assert (m.source == "sensors") == bool(m.role)


def test_the_cpu_temperature_comes_from_the_sensors():
    m = M["cpu.temperature"]
    assert (m.action, m.source, m.role, m.kind, m.levels, m.warning) == (
        "cpu",
        "sensors",
        CPU_TEMPERATURE,
        mt.TEMPERATURE,
        (85.0, 95.0),
        mt.HEAT,
    )


@pytest.mark.parametrize(
    "metric_id, levels, warning",
    [
        ("cpu.usage", (85.0, 95.0), mt.LOAD),
        ("cpu.core_max", (95.0, 100.0), mt.LOAD),
        ("gpu.usage", (85.0, 95.0), mt.LOAD),
        ("gpu.memory", (90.0, 97.0), mt.LOAD),
        ("gpu.temperature", (80.0, 90.0), mt.HEAT),
        ("memory.used", (85.0, 95.0), mt.LOAD),
        ("memory.used_bytes", (85.0, 95.0), mt.LOAD),
        ("disk.used", (90.0, 95.0), mt.SPACE),
        ("disk.free", (90.0, 95.0), mt.SPACE),
        ("disk.temperature", (65.0, 75.0), mt.HEAT),
        ("cpu.clock", None, ""),
        ("gpu.fan", None, ""),
        ("network.down", None, ""),
    ],
)
def test_the_default_warning_levels(metric_id, levels, warning):
    assert (M[metric_id].levels, M[metric_id].warning) == (levels, warning)


def test_choosing_a_metric():
    assert metric("cpu", "cpu.clock") is M["cpu.clock"]
    assert metric("cpu", None) is M["cpu.usage"]  # none chosen: the first
    assert metric("cpu", "") is M["cpu.usage"]
    assert metric("cpu", "gpu.usage") is M["cpu.usage"]  # another action's: the first
    assert metric("network", "bogus") is M["network.down"]
    with pytest.raises(KeyError, match="sensors has no fixed metrics"):
        metric("sensors", None)
    with pytest.raises(KeyError):
        metric("bogus", "cpu.usage")


def test_the_options():
    assert Options() == Options("utility", True) and CPU_MODES == ("utility", "time")


# --- the CPU ---

CPU = CpuSample(usage=32.8, utility=65.1, core_max=53.8, clock_mhz=4712.0, cores=32)


def test_cpu_usage_like_task_manager_by_default():
    assert read(M["cpu.usage"], CPU) == Reading(65.1, "65", "%", sub="4.71 GHz", level=65.1, alert=65.1)
    assert read(M["cpu.usage"], CPU, Options(cpu_mode="utility")) == read(M["cpu.usage"], CPU)


def test_cpu_usage_by_time():
    r = read(M["cpu.usage"], CPU, Options(cpu_mode="time"))
    assert r == Reading(32.8, "33", "%", sub="4.71 GHz", level=32.8, alert=32.8)


def test_cpu_utility_falls_back_to_the_time_based_usage():
    sample = CpuSample(usage=32.8, utility=None, clock_mhz=4712.0)  # macOS, Linux: no utility counter
    assert read(M["cpu.usage"], sample).number == 32.8


def test_cpu_utility_is_capped_at_100():
    r = read(M["cpu.usage"], CpuSample(usage=60.0, utility=112.3))
    assert (r.number, r.text, r.level, r.alert, r.sub) == (100.0, "100", 100.0, 100.0, "")


def test_cpu_without_readings():
    assert read(M["cpu.usage"], CpuSample()) == Reading(None, "--", "%", sub="", level=None, alert=None)
    assert read(M["cpu.core_max"], CpuSample()) == Reading(None, "--", "%")
    assert read(M["cpu.clock"], CpuSample()) == Reading(None, "--", "GHz", floor=1000.0)
    assert read(M["cpu.usage"], CpuSample(usage=5.0, clock_mhz=0.0)).sub == ""


def test_cpu_busiest_core():
    # the average beside the busiest core is time-based like the core itself, whatever the CPU usage setting
    assert read(M["cpu.core_max"], CPU) == Reading(53.8, "54", "%", sub="avg 33 %", level=53.8, alert=53.8)
    assert read(M["cpu.core_max"], CPU, Options(cpu_mode="time")).sub == "avg 33 %"
    assert read(M["cpu.core_max"], replace(CPU, usage=None)).sub == ""
    assert read(M["cpu.core_max"], CpuSample(core_max=140.0)) == Reading(100.0, "100", "%", level=100.0, alert=100.0)


def test_cpu_clock():
    assert read(M["cpu.clock"], CPU) == Reading(4712.0, "4.71", "GHz", sub="65 %", floor=1000.0)
    assert read(M["cpu.clock"], CpuSample(clock_mhz=800.0)) == Reading(800.0, "800", "MHz", floor=1000.0)


# --- the GPU ---

RTX = GpuInfo("nvml:GPU-1", "NVIDIA GeForce RTX 4090")
GPU = GpuSample(
    RTX,
    usage=36.0,
    memory_used=2716 * MIB,
    memory_total=24564 * MIB,
    temperature=37.0,
    fan_rpm=1450.0,
    fan_percent=40.0,
    power_w=20.9,
    power_limit_w=450.0,
    clock_mhz=210.0,
)


def test_gpu_usage():
    assert read(M["gpu.usage"], GPU) == Reading(36.0, "36", "%", sub="37°C", level=36.0, alert=36.0)
    no_temp = GpuSample(RTX, usage=36.0, memory_used=2716 * MIB)
    assert read(M["gpu.usage"], no_temp).sub == "2.65 GB VRAM"
    assert read(M["gpu.usage"], GpuSample(RTX, usage=136.0)) == Reading(100.0, "100", "%", level=100.0, alert=100.0)
    assert read(M["gpu.usage"], GpuSample(RTX)) == Reading(None, "--", "%")


def test_gpu_memory():
    share = 100.0 * 2716 / 24564
    r = read(M["gpu.memory"], GPU)
    assert r == Reading(float(2716 * MIB), "2.65", "GB", sub="of 24.0 GB", level=approx(share), alert=approx(share))
    assert isinstance(r.number, float)
    only_used = read(M["gpu.memory"], GpuSample(RTX, memory_used=512 * MIB))
    assert only_used == Reading(float(512 * MIB), "512", "MB")
    assert read(M["gpu.memory"], GpuSample(RTX, memory_total=0)) == Reading(None, "--", "GB")


def test_gpu_temperature():
    assert read(M["gpu.temperature"], GPU) == Reading(37.0, "37", "°C", sub="1450 rpm", level=37.0, alert=37.0)
    by_percent = GpuSample(RTX, temperature=71.0, fan_percent=40.0)  # NVML: percent of the maximum
    assert read(M["gpu.temperature"], by_percent).sub == "fan 40 %"
    hot = read(M["gpu.temperature"], GpuSample(RTX, temperature=105.0))
    assert (hot.sub, hot.level, hot.alert) == ("", 100.0, 105.0)  # the bar is capped, the warning is not
    assert read(M["gpu.temperature"], GpuSample(RTX)) == Reading(None, "--", "°C")


def test_gpu_fan():
    assert read(M["gpu.fan"], GPU) == Reading(1450.0, "1450", "rpm", sub="37°C", floor=1000.0)
    idle = read(M["gpu.fan"], GpuSample(RTX, fan_rpm=0.0, fan_percent=0.0))
    assert (idle.number, idle.text, idle.unit) == (0.0, "0", "rpm")  # zero-RPM mode: a reading, not missing
    by_percent = GpuSample(RTX, temperature=37.0, fan_percent=110.0)
    assert read(M["gpu.fan"], by_percent) == Reading(110.0, "110", "%", sub="37°C", level=100.0)
    assert read(M["gpu.fan"], GpuSample(RTX, temperature=37.0)) == Reading(None, "--", "rpm", sub="37°C")
    assert read(M["gpu.fan"], GpuSample(RTX)) == Reading(None, "--", "rpm")


def test_gpu_power():
    assert read(M["gpu.power"], GPU) == Reading(20.9, "21", "W", sub="of 450 W", level=approx(100.0 * 20.9 / 450))
    assert read(M["gpu.power"], GpuSample(RTX, power_w=4.62)) == Reading(4.62, "4.6", "W")
    assert read(M["gpu.power"], GpuSample(RTX, power_limit_w=450.0)) == Reading(None, "--", "W", sub="of 450 W")


def test_gpu_clock():
    assert read(M["gpu.clock"], GPU) == Reading(210.0, "210", "MHz", sub="36 %", floor=1000.0)
    assert read(M["gpu.clock"], GpuSample(RTX, clock_mhz=2520.0)) == Reading(2520.0, "2.52", "GHz", floor=1000.0)


# --- memory ---

RAM = MemorySample(total=128 * GIB, used=int(53.9 * GIB), percent=42.1, swap_percent=3.6)


def test_memory_used_percent():
    assert read(M["memory.used"], RAM) == Reading(42.1, "42", "%", sub="53.9 of 128 GB", level=42.1, alert=42.1)


def test_memory_used_in_another_unit_than_the_total_says_so():
    small = MemorySample(total=16 * GIB, used=900 * MIB, percent=5.5)
    assert read(M["memory.used"], small).sub == "900 MB of 16.0 GB"  # not "900 of 16.0 GB"
    big = MemorySample(total=1024 * GIB, used=1000 * GIB, percent=97.7)
    assert read(M["memory.used"], big).sub == "1000 GB of 1.00 TB"


def test_memory_used_bytes():
    r = read(M["memory.used_bytes"], RAM)
    assert r == Reading(float(int(53.9 * GIB)), "53.9", "GB", sub="42 % of 128 GB", level=42.1, alert=42.1)
    assert isinstance(r.number, float)


def test_memory_swap():
    assert read(M["memory.swap"], RAM) == Reading(3.6, "4", "%", level=3.6, alert=3.6)
    assert read(M["memory.swap"], MemorySample(GIB, GIB, 100.0)) == Reading(None, "--", "%")


def test_memory_percent_is_capped():
    assert read(M["memory.used"], MemorySample(GIB, GIB, 101.0)).number == 100.0


# --- disks ---

C = VolumeInfo("C:\\", "C:", system=True)
DISK = DiskSample(
    C,
    total=2047 * GIB,
    free=790 * GIB,
    used_percent=61.4,
    activity=6.0,
    read_rate=800_000.0,
    write_rate=1_200_000.0,
    temperature=37.0,
    drive="Micron_3500",
)


def test_disk_used():
    assert read(M["disk.used"], DISK) == Reading(61.4, "61", "%", sub="790 GB free", level=61.4, alert=61.4)
    assert read(M["disk.used"], DiskSample(C)) == Reading(None, "--", "%")


def test_disk_free_warns_on_the_used_share():
    r = read(M["disk.free"], DISK)
    assert r == Reading(float(790 * GIB), "790", "GB", sub="of 2.00 TB", level=approx(100.0 * 790 / 2047), alert=61.4)
    assert read(M["disk.free"], DiskSample(C, free=GIB)) == Reading(float(GIB), "1.00", "GB")
    assert read(M["disk.free"], DiskSample(C, total=0)) == Reading(None, "--", "GB")


def test_disk_activity():
    assert read(M["disk.activity"], DISK) == Reading(6.0, "6", "%", sub="2.00 MB/s", level=6.0, alert=6.0)
    assert read(M["disk.activity"], DiskSample(C, activity=100.4, read_rate=5.0)).sub == ""  # no write rate
    assert read(M["disk.activity"], DiskSample(C, write_rate=5.0)) == Reading(None, "--", "%")


def test_disk_read_and_write():
    assert read(M["disk.read"], DISK) == Reading(800_000.0, "800", "KB/s", sub="W 1.20 MB/s", floor=1_000_000.0)
    assert read(M["disk.write"], DISK) == Reading(1_200_000.0, "1.20", "MB/s", sub="R 800 KB/s", floor=1_000_000.0)
    first = DiskSample(C)  # rates need a second reading
    assert read(M["disk.read"], first) == Reading(None, "--", "MB/s", floor=1_000_000.0)
    assert read(M["disk.write"], first) == Reading(None, "--", "MB/s", floor=1_000_000.0)


def test_disk_temperature():
    assert read(M["disk.temperature"], DISK) == Reading(37.0, "37", "°C", sub="6 % busy", level=37.0, alert=37.0)
    assert read(M["disk.temperature"], DiskSample(C, temperature=42.0)).sub == ""
    assert read(M["disk.temperature"], DiskSample(C)) == Reading(None, "--", "°C")


# --- the network ---

NET = NetworkSample(AdapterInfo("", "All adapters"), down_rate=1_250_000.0, up_rate=10_000.0)


def test_network_in_bits_by_default():
    assert read(M["network.down"], NET) == Reading(1_250_000.0, "10.0", "Mb/s", sub="UP 80.0 kb/s", floor=125_000.0)
    assert read(M["network.up"], NET) == Reading(10_000.0, "80.0", "kb/s", sub="DOWN 10.0 Mb/s", floor=125_000.0)


def test_network_in_bytes():
    bytes_ = Options(bits=False)
    assert read(M["network.down"], NET, bytes_) == Reading(1_250_000.0, "1.25", "MB/s", "UP 10.0 KB/s", floor=125_000.0)
    assert read(M["network.up"], NET, bytes_) == Reading(10_000.0, "10.0", "KB/s", "DOWN 1.25 MB/s", floor=125_000.0)


def test_network_before_a_second_reading():
    first = NetworkSample(AdapterInfo("", "All adapters"))
    assert read(M["network.down"], first) == Reading(None, "--", "Mb/s", floor=125_000.0)
    assert read(M["network.up"], first, Options(bits=False)) == Reading(None, "--", "MB/s", floor=125_000.0)


@pytest.mark.parametrize(
    "source, sample",
    [("cpu", CPU), ("gpu", GPU), ("memory", RAM), ("disk", DISK), ("network", NET)],
)
def test_a_metric_a_reader_does_not_know(source, sample):
    with pytest.raises(KeyError):
        read(Metric(f"{source}.bogus", source, source, "Bogus", "BOGUS", mt.PERCENT), sample)


def test_a_sensor_sourced_metric_is_not_read_by_read():
    with pytest.raises(KeyError):
        read(M["cpu.temperature"], SensorSnapshot())


@pytest.mark.parametrize("metric_id", [i for i, m in METRICS.items() if m.source != "sensors"])
def test_every_metric_reads_an_empty_sample(metric_id):
    empty = {
        "cpu": CpuSample(),
        "gpu": GpuSample(RTX),
        "memory": MemorySample(0, 0, 0.0),
        "disk": DiskSample(C),
        "network": NetworkSample(AdapterInfo("", "")),
    }
    r = read(M[metric_id], empty[M[metric_id].source])
    assert r.text in ("--", "0") and r.unit


# --- sensors ---

FAN = SensorInfo("/lpc/nct6798d/0/fan/1", "Fan #1", "fan", "Nuvoton NCT6798D")
PACKAGE = SensorInfo(
    "/intelcpu/0/temperature/0", "CPU Package", "temperature", "Intel Core i9-14900KF", CPU_TEMPERATURE
)
LOCAL = SensorInfo("/gpu/0/temperature/0", "GPU Core", "temperature", "ジーフォース")
SILENT = SensorInfo("/lpc/nct6798d/0/fan/2", "Fan #2", "fan")
SENSORS = SensorSnapshot((PACKAGE, FAN, LOCAL, SILENT), {FAN.id: 1250.0, PACKAGE.id: 45.5, LOCAL.id: 52.0})


def test_the_metric_of_a_fan():
    m = sensor_metric(FAN)
    assert m == Metric("sensor:" + FAN.id, "sensors", "sensors", "Fan #1", "FAN", mt.FAN_RPM)
    assert (m.levels, m.warning, m.role) == (None, "", "")


def test_the_metric_of_a_temperature():
    m = sensor_metric(PACKAGE)
    assert m == Metric(
        "sensor:" + PACKAGE.id, "sensors", "sensors", "CPU Package", "TEMP", mt.TEMPERATURE, (80.0, 90.0), mt.HEAT
    )
    assert m.role == ""  # the sensors action shows it under its hardware, not its name


def test_a_fan_reading():
    m = sensor_metric(FAN)
    assert sensor_reading(m, SENSORS, FAN) == Reading(1250.0, "1250", "rpm", sub="Nuvoton NCT6798D", floor=1000.0)


def test_a_temperature_reading():
    m = sensor_metric(PACKAGE)
    r = sensor_reading(m, SENSORS, PACKAGE)
    assert r == Reading(45.5, "46", "°C", sub="Intel Core i9-14900KF", level=45.5, alert=45.5)


def test_the_cpu_temperature_is_shown_with_the_sensors_name():
    sensor = SENSORS.find(role=CPU_TEMPERATURE)
    r = sensor_reading(M["cpu.temperature"], SENSORS, sensor)
    assert r == Reading(45.5, "46", "°C", sub="CPU Package", level=45.5, alert=45.5)


def test_a_localised_hardware_name_is_left_out():
    assert sensor_reading(sensor_metric(LOCAL), SENSORS, LOCAL).sub == ""


def test_a_sensor_without_a_value_or_hardware():
    assert sensor_reading(sensor_metric(SILENT), SENSORS, SILENT) == Reading(None, "--", "rpm", floor=1000.0)


def test_a_missing_sensor_is_not_available():
    assert sensor_reading(M["cpu.temperature"], SensorSnapshot(), None) == Reading(None, "N/A", "")
    assert sensor_reading(sensor_metric(FAN), SENSORS, None) == Reading(None, "N/A", "")


def test_a_hot_sensor():
    hot = SensorSnapshot((PACKAGE,), {PACKAGE.id: 104.0})
    r = sensor_reading(M["cpu.temperature"], hot, PACKAGE)
    assert (r.level, r.alert) == (100.0, 104.0)


# --- the bar and graph scale ---


@pytest.mark.parametrize(
    "numbers, floor, levels",
    [
        ([], 1.0, []),
        ([None, None], 1.0, [None, None]),
        ([0.0, 50.0, 100.0], 1.0, [0.0, 50.0, 100.0]),  # relative to the largest
        ([None, 2.0, 4.0], 1.0, [None, 50.0, 100.0]),
        ([0.5], 1.0, [50.0]),  # never to less than the floor
        ([250_000.0, 500_000.0], 1_000_000.0, [25.0, 50.0]),
        ([-5.0, 10.0], 1.0, [0.0, 100.0]),
    ],
)
def test_scaled(numbers, floor, levels):
    assert scaled(numbers, floor) == levels


# --- warning levels ---


@pytest.mark.parametrize(
    "raw, levels",
    [
        (None, (85.0, 95.0)),  # not set: the default
        ("80", (85.0, 95.0)),
        ([80, 90], (85.0, 95.0)),
        ({}, (85.0, 95.0)),
        ({"high": "80", "critical": "90"}, (80.0, 90.0)),
        ({"high": " 80 ", "critical": "92.5"}, (80.0, 92.5)),
        ({"high": 70, "critical": 80.5}, (70.0, 80.5)),  # numbers, not text
        ({"high": "80"}, (80.0, 95.0)),  # one left empty keeps its default
        ({"high": "", "critical": "99"}, (85.0, 99.0)),
        ({"high": "off"}, None),
        ({"high": " OFF ", "critical": "99"}, None),
        ({"critical": "off"}, (85.0, 95.0)),  # only the high level turns them off
        ({"high": "abc", "critical": "x"}, (85.0, 95.0)),  # invalid: the default
        ({"high": None, "critical": True}, (85.0, 95.0)),
        ({"high": "95", "critical": "80"}, (80.0, 95.0)),  # swapped: put in order
        ({"high": "nan"}, (85.0, 95.0)),  # not a number either
        ({"critical": "NaN"}, (85.0, 95.0)),
        ({"high": "inf", "critical": "-inf"}, (85.0, 95.0)),
        ({"high": "99"}, (95.0, 99.0)),  # above the default critical: in order
    ],
)
def test_parse_levels(raw, levels):
    assert parse_levels(raw, (85.0, 95.0)) == levels


@pytest.mark.parametrize(
    "raw, levels",
    [
        (None, None),
        ({}, None),
        ({"high": "", "critical": ""}, None),
        ({"high": "80"}, (80.0, 80.0)),  # a metric without default levels can be given some
        ({"critical": "90"}, (90.0, 90.0)),
        ({"high": "70", "critical": "90"}, (70.0, 90.0)),
        ({"high": "nan"}, None),
    ],
)
def test_parse_levels_without_a_default(raw, levels):
    assert parse_levels(raw, None) == levels


@pytest.mark.parametrize(
    "alert, levels, result",
    [
        (None, (85.0, 95.0), NORMAL),
        (99.0, None, NORMAL),
        (84.9, (85.0, 95.0), NORMAL),
        (85.0, (85.0, 95.0), HIGH),
        (94.9, (85.0, 95.0), HIGH),
        (95.0, (85.0, 95.0), CRITICAL),
        (120.0, (85.0, 95.0), CRITICAL),
        (90.0, (90.0, 90.0), CRITICAL),
        (-1.0, (0.0, 10.0), NORMAL),
    ],
)
def test_tone(alert, levels, result):
    assert tone(alert, levels) == result


@pytest.mark.parametrize(
    "metric_id, high, critical",
    [
        ("cpu.usage", "HIGH", "CRITICAL"),
        ("gpu.memory", "HIGH", "CRITICAL"),
        ("gpu.temperature", "HOT", "CRITICAL"),
        ("cpu.temperature", "HOT", "CRITICAL"),
        ("disk.free", "LOW SPACE", "LOW SPACE"),
        ("disk.used", "LOW SPACE", "LOW SPACE"),
        ("cpu.clock", "", ""),  # no warning family: no badge, whatever the levels a user set
    ],
)
def test_badge(metric_id, high, critical):
    m = M[metric_id]
    assert (badge(m, NORMAL), badge(m, HIGH), badge(m, CRITICAL)) == ("", high, critical)


def test_a_sensors_badge():
    assert badge(sensor_metric(PACKAGE), CRITICAL) == "CRITICAL" and badge(sensor_metric(FAN), HIGH) == ""


def test_the_badge_words():
    assert BADGES == {"load": ("HIGH", "CRITICAL"), "heat": ("HOT", "CRITICAL"), "space": ("LOW SPACE", "LOW SPACE")}


# --- stepping ---

ITEMS = ("a", "b", "c")


@pytest.mark.parametrize(
    "current, ticks, wrapped, clamped",
    [
        ("a", 1, "b", "b"),
        ("c", 1, "a", "c"),  # a key wraps around, a knob stops at the end
        ("a", -1, "c", "a"),
        ("b", -1, "a", "a"),
        ("b", 0, "b", "b"),
        ("a", 4, "b", "c"),
        ("c", -7, "b", "a"),
        ("x", 1, "b", "b"),  # unknown: counts as the first
        ("", -1, "c", "a"),
    ],
)
def test_step(current, ticks, wrapped, clamped):
    assert step(ITEMS, current, ticks, wrap=True) == wrapped
    assert step(ITEMS, current, ticks, wrap=False) == clamped


def test_step_through_nothing_stays():
    assert step((), "sensor:x", 1, wrap=True) == "sensor:x"
    assert step((), "", -1, wrap=False) == ""


def test_step_through_one():
    assert step(("only",), "only", 3, wrap=True) == "only" == step(("only",), "only", -3, wrap=False)


def test_step_through_the_cpu_metrics():
    ids = ACTION_METRICS["cpu"]
    assert step(ids, "cpu.temperature", 1, wrap=True) == "cpu.usage"
    assert step(ids, "cpu.temperature", 1, wrap=False) == "cpu.temperature"


def test_a_nan_reading_has_no_bar():
    r = read(M["gpu.temperature"], GpuSample(RTX, temperature=math.nan))
    assert (r.text, r.level) == ("--", None)
