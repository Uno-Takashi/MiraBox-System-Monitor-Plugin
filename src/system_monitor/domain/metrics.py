"""The metrics each action can show, how each is read from its source's sample, and its warning levels.

An action (cpu, gpu, memory, disk, network, sensors) has an ordered list of metrics; the first is the default. A
metric names the source it is read from: usually the action's own, but the CPU temperature comes from the sensor
source (LibreHardwareMonitor on Windows, the SMC on macOS, psutil on Linux). The sensors action's metrics are the
sensors its source reports (`sensor_metric`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import values as v
from .samples import (
    CPU_TEMPERATURE,
    FAN,
    CpuSample,
    DiskSample,
    GpuSample,
    MemorySample,
    NetworkSample,
    SensorInfo,
    SensorSnapshot,
)

ACTIONS = ("cpu", "gpu", "memory", "disk", "network", "sensors")

# Kinds of number (how they are written, scaled on the bar and graph, and warned about).
PERCENT = "percent"
TEMPERATURE = "temperature"
CLOCK = "clock"
SIZE = "size"
RATE = "rate"
FAN_RPM = "rpm"
POWER = "power"

# Warning families: the words of the badge.
LOAD = "load"
HEAT = "heat"
SPACE = "space"
BADGES = {LOAD: ("HIGH", "CRITICAL"), HEAT: ("HOT", "CRITICAL"), SPACE: ("LOW SPACE", "LOW SPACE")}


@dataclass(frozen=True)
class Metric:
    id: str  # "cpu.usage"; for a sensor "sensor:<sensor id>"
    action: str
    source: str  # the source it is read from: one of ACTIONS ("sensors" for temperatures and fans)
    name: str  # in the property inspector: "Usage"
    caption: str  # on the picture: "USAGE"
    kind: str
    levels: tuple[float, float] | None = None  # default (high, critical); None = no warnings
    warning: str = ""  # LOAD, HEAT or SPACE
    role: str = ""  # for a sensor-sourced metric: the role of the sensor to show (CPU_TEMPERATURE)


@dataclass(frozen=True)
class Reading:
    """One metric of one sample, ready to be drawn."""

    number: float | None  # the raw value (None: no reading)
    text: str  # "33", "4.71", "--"
    unit: str  # "%", "GHz"
    sub: str = ""  # a related value for the second line ("4.71 GHz", "736 GB free")
    level: float | None = None  # 0..100 on the bar and graph; None: scaled to the history
    alert: float | None = None  # what the warning levels compare with (disk free space: the used %)
    floor: float = 1.0  # for scaled metrics: the smallest full scale (1 Mb/s, 1000 rpm)


_LOAD_LEVELS = (85.0, 95.0)


def _m(
    id: str,
    source: str,
    name: str,
    caption: str,
    kind: str,
    levels: tuple[float, float] | None = None,
    warning: str = "",
    role: str = "",
) -> Metric:
    return Metric(id, id.split(".")[0], source, name, caption, kind, levels, warning, role)


METRICS: dict[str, Metric] = {
    m.id: m
    for m in (
        _m("cpu.usage", "cpu", "Usage", "USAGE", PERCENT, _LOAD_LEVELS, LOAD),
        _m("cpu.core_max", "cpu", "Busiest core", "MAX CORE", PERCENT, (95.0, 100.0), LOAD),
        _m("cpu.clock", "cpu", "Clock", "CLOCK", CLOCK),
        _m("cpu.temperature", "sensors", "Temperature", "TEMP", TEMPERATURE, (85.0, 95.0), HEAT, CPU_TEMPERATURE),
        _m("gpu.usage", "gpu", "Usage", "USAGE", PERCENT, _LOAD_LEVELS, LOAD),
        _m("gpu.memory", "gpu", "Memory (VRAM)", "VRAM", SIZE, (90.0, 97.0), LOAD),
        _m("gpu.temperature", "gpu", "Temperature", "TEMP", TEMPERATURE, (80.0, 90.0), HEAT),
        _m("gpu.fan", "gpu", "Fan", "FAN", FAN_RPM),
        _m("gpu.power", "gpu", "Power", "POWER", POWER),
        _m("gpu.clock", "gpu", "Clock", "CLOCK", CLOCK),
        _m("memory.used", "memory", "Used (%)", "USED", PERCENT, _LOAD_LEVELS, LOAD),
        _m("memory.used_bytes", "memory", "Used (GB)", "USED", SIZE, _LOAD_LEVELS, LOAD),
        _m("memory.swap", "memory", "Swap / page file", "SWAP", PERCENT),
        _m("disk.used", "disk", "Used (%)", "USED", PERCENT, (90.0, 95.0), SPACE),
        _m("disk.free", "disk", "Free space", "FREE", SIZE, (90.0, 95.0), SPACE),
        _m("disk.activity", "disk", "Activity", "ACTIVE", PERCENT),
        _m("disk.read", "disk", "Read", "READ", RATE),
        _m("disk.write", "disk", "Write", "WRITE", RATE),
        _m("disk.temperature", "disk", "Temperature", "TEMP", TEMPERATURE, (65.0, 75.0), HEAT),
        _m("network.down", "network", "Download", "DOWN", RATE),
        _m("network.up", "network", "Upload", "UP", RATE),
    )
}

ACTION_METRICS: dict[str, tuple[str, ...]] = {
    action: tuple(m.id for m in METRICS.values() if m.action == action) for action in ACTIONS
}

SENSOR_PREFIX = "sensor:"
SENSOR_TEMPERATURE_LEVELS = (80.0, 90.0)


def sensor_metric(sensor: SensorInfo) -> Metric:
    """The sensors action's metric for one sensor."""
    if sensor.kind == FAN:
        return Metric(SENSOR_PREFIX + sensor.id, "sensors", "sensors", sensor.name, "FAN", FAN_RPM)
    return Metric(
        SENSOR_PREFIX + sensor.id,
        "sensors",
        "sensors",
        sensor.name,
        "TEMP",
        TEMPERATURE,
        SENSOR_TEMPERATURE_LEVELS,
        HEAT,
    )


def metric(action: str, metric_id: str | None) -> Metric:
    """The metric `metric_id` of `action`, or the action's first one when it names none of its metrics."""
    ids = ACTION_METRICS.get(action, ())
    if metric_id in ids:
        return METRICS[metric_id]
    if not ids:
        raise KeyError(f"{action} has no fixed metrics")
    return METRICS[ids[0]]


# --- reading a metric from a sample ---


@dataclass(frozen=True)
class Options:
    """The settings that change how a value is read or written."""

    cpu_mode: str = "utility"  # "utility" (Task Manager) or "time"
    bits: bool = True  # network rates in bits (Mb/s) or bytes (MB/s) per second


CPU_MODES = ("utility", "time")


def _pair(text_unit: tuple[str, str]) -> str:
    return v.joined(*text_unit)


def _cpu(m: Metric, s: CpuSample, o: Options) -> Reading:
    usage = s.utility if o.cpu_mode == "utility" and s.utility is not None else s.usage
    usage = v.clamp_percent(usage)  # Task Manager caps the utility at 100 % too
    if m.id == "cpu.usage":
        sub = _pair(v.clock(s.clock_mhz)) if s.clock_mhz else ""
        return Reading(usage, *v.percent(usage), sub=sub, level=usage, alert=usage)
    if m.id == "cpu.core_max":
        core = v.clamp_percent(s.core_max)
        average = v.clamp_percent(s.usage)  # time-based like the busiest core: "MAX CORE 60 %, avg 83 %" would mislead
        sub = f"avg {_pair(v.percent(average))}" if average is not None else ""
        return Reading(core, *v.percent(core), sub=sub, level=core, alert=core)
    if m.id == "cpu.clock":
        sub = _pair(v.percent(usage)) if usage is not None else ""
        return Reading(s.clock_mhz, *v.clock(s.clock_mhz), sub=sub, floor=1000.0)
    raise KeyError(m.id)


def _percent_of(part: float | None, total: float | None) -> float | None:
    if part is None or not total:
        return None
    return v.clamp_percent(100.0 * part / total)


def _gpu(m: Metric, s: GpuSample, o: Options) -> Reading:
    temp = _pair(v.temperature(s.temperature)) if s.temperature is not None else ""
    if m.id == "gpu.usage":
        usage = v.clamp_percent(s.usage)
        sub = temp or (f"{v.size_text(s.memory_used)} VRAM" if s.memory_used is not None else "")
        return Reading(usage, *v.percent(usage), sub=sub, level=usage, alert=usage)
    if m.id == "gpu.memory":
        share = _percent_of(s.memory_used, s.memory_total)
        sub = f"of {v.size_text(s.memory_total)}" if s.memory_total else ""
        number = float(s.memory_used) if s.memory_used is not None else None
        return Reading(number, *v.size(s.memory_used), sub=sub, level=share, alert=share)
    if m.id == "gpu.temperature":
        if s.fan_rpm is not None:
            sub = _pair(v.rpm(s.fan_rpm))
        elif s.fan_percent is not None:
            sub = f"fan {_pair(v.percent(s.fan_percent))}"
        else:
            sub = ""
        t = s.temperature
        return Reading(t, *v.temperature(t), sub=sub, level=v.clamp_percent(t), alert=t)
    if m.id == "gpu.fan":
        if s.fan_rpm is not None:
            return Reading(s.fan_rpm, *v.rpm(s.fan_rpm), sub=temp, floor=1000.0)
        if s.fan_percent is not None:
            pct = s.fan_percent
            return Reading(pct, *v.percent(pct), sub=temp, level=v.clamp_percent(pct))
        return Reading(None, *v.rpm(None), sub=temp)
    if m.id == "gpu.power":
        sub = f"of {_pair(v.watts(s.power_limit_w))}" if s.power_limit_w else ""
        return Reading(s.power_w, *v.watts(s.power_w), sub=sub, level=_percent_of(s.power_w, s.power_limit_w))
    if m.id == "gpu.clock":
        usage = v.clamp_percent(s.usage)
        sub = _pair(v.percent(usage)) if usage is not None else ""
        return Reading(s.clock_mhz, *v.clock(s.clock_mhz), sub=sub, floor=1000.0)
    raise KeyError(m.id)


def _memory(m: Metric, s: MemorySample, o: Options) -> Reading:
    pct = v.clamp_percent(s.percent)
    if m.id == "memory.used":
        used, used_unit = v.size(s.used)
        total, unit = v.size(s.total)
        amount = used if used_unit == unit else f"{used} {used_unit}"  # "900 MB of 16.0 GB", not "900 of 16.0 GB"
        return Reading(pct, *v.percent(pct), sub=f"{amount} of {total} {unit}", level=pct, alert=pct)
    if m.id == "memory.used_bytes":
        sub = f"{_pair(v.percent(pct))} of {v.size_text(s.total)}"
        return Reading(float(s.used), *v.size(s.used), sub=sub, level=pct, alert=pct)
    if m.id == "memory.swap":
        swap = v.clamp_percent(s.swap_percent)
        return Reading(swap, *v.percent(swap), level=swap, alert=swap)
    raise KeyError(m.id)


def _disk(m: Metric, s: DiskSample, o: Options) -> Reading:
    used = v.clamp_percent(s.used_percent)
    if m.id == "disk.used":
        sub = f"{v.size_text(s.free)} free" if s.free is not None else ""
        return Reading(used, *v.percent(used), sub=sub, level=used, alert=used)
    if m.id == "disk.free":
        sub = f"of {v.size_text(s.total)}" if s.total else ""
        number = float(s.free) if s.free is not None else None
        return Reading(number, *v.size(s.free), sub=sub, level=_percent_of(s.free, s.total), alert=used)
    if m.id == "disk.activity":
        busy = v.clamp_percent(s.activity)
        total = None if s.read_rate is None or s.write_rate is None else s.read_rate + s.write_rate
        sub = v.rate_text(total) if total is not None else ""
        return Reading(busy, *v.percent(busy), sub=sub, level=busy, alert=busy)
    if m.id == "disk.read":
        sub = f"W {v.rate_text(s.write_rate)}" if s.write_rate is not None else ""
        return Reading(s.read_rate, *v.rate(s.read_rate), sub=sub, floor=1_000_000.0)
    if m.id == "disk.write":
        sub = f"R {v.rate_text(s.read_rate)}" if s.read_rate is not None else ""
        return Reading(s.write_rate, *v.rate(s.write_rate), sub=sub, floor=1_000_000.0)
    if m.id == "disk.temperature":
        busy = v.clamp_percent(s.activity)
        sub = f"{v.whole(busy)} % busy" if busy is not None else ""
        t = s.temperature
        return Reading(t, *v.temperature(t), sub=sub, level=v.clamp_percent(t), alert=t)
    raise KeyError(m.id)


def _network(m: Metric, s: NetworkSample, o: Options) -> Reading:
    floor = 125_000.0  # 1 Mb/s full scale at least
    if m.id == "network.down":
        sub = f"UP {v.rate_text(s.up_rate, o.bits)}" if s.up_rate is not None else ""
        return Reading(s.down_rate, *v.rate(s.down_rate, o.bits), sub=sub, floor=floor)
    if m.id == "network.up":
        sub = f"DOWN {v.rate_text(s.down_rate, o.bits)}" if s.down_rate is not None else ""
        return Reading(s.up_rate, *v.rate(s.up_rate, o.bits), sub=sub, floor=floor)
    raise KeyError(m.id)


def sensor_reading(m: Metric, snapshot: SensorSnapshot, sensor: SensorInfo | None) -> Reading:
    """A sensor-sourced metric (the sensors action's, or the CPU temperature)."""
    if sensor is None:
        return Reading(None, v.NA, "")
    value = snapshot.value(sensor)
    sub = v.ascii_text(sensor.name if m.role else sensor.hardware, "")
    if sensor.kind == FAN:
        return Reading(value, *v.rpm(value), sub=sub, floor=1000.0)
    return Reading(value, *v.temperature(value), sub=sub, level=v.clamp_percent(value), alert=value)


_READERS = {"cpu": _cpu, "gpu": _gpu, "memory": _memory, "disk": _disk, "network": _network}


def read(m: Metric, sample: object, options: Options | None = None) -> Reading:
    """The reading of metric `m` from `sample` (the sample of `m.source`). Sensor-sourced metrics: see
    `sensor_reading`."""
    return _READERS[m.source](m, sample, options or Options())  # type: ignore[arg-type]


# --- bar and graph ---


def scaled(numbers: list[float | None], floor: float) -> list[float | None]:
    """Levels 0..100 for numbers without a natural scale (rates, clocks, rpm): relative to the largest in the
    window, never to less than `floor`."""
    finite = [n for n in numbers if n is not None]
    top = max([floor, *finite]) if finite else floor
    return [None if n is None else max(0.0, min(100.0, 100.0 * n / top)) for n in numbers]


# --- warnings ---

NORMAL = "normal"
HIGH = "high"
CRITICAL = "critical"


def parse_levels(raw: object, default: tuple[float, float] | None) -> tuple[float, float] | None:
    """The warning levels a setting gives ({"high": "80", "critical": "90"}), else the default. A level left empty
    keeps its default; "off" in high turns the warnings off."""
    if not isinstance(raw, dict):
        return default
    if str(raw.get("high", "")).strip().lower() == "off":
        return None

    def number(key: str, fallback: float | None) -> float | None:
        text = str(raw.get(key, "")).strip()
        if not text:
            return fallback
        try:
            value = float(text)
        except ValueError:
            return fallback
        # "nan" compares false with everything: as high it turned the warnings off, as critical it made it the high
        return value if math.isfinite(value) else fallback

    high = number("high", default[0] if default else None)
    critical = number("critical", default[1] if default else None)
    if high is None and critical is None:
        return None
    if high is None:
        high = critical
    if critical is None:
        critical = high
    return (min(high, critical), max(high, critical))  # type: ignore[type-var]


def tone(alert: float | None, levels: tuple[float, float] | None) -> str:
    if alert is None or levels is None:
        return NORMAL
    high, critical = levels
    if alert >= critical:
        return CRITICAL
    if alert >= high:
        return HIGH
    return NORMAL


def badge(m: Metric, level_tone: str) -> str:
    """The badge text for a warning tone ("" when there is none)."""
    if level_tone == NORMAL or m.warning not in BADGES:
        return ""
    high, critical = BADGES[m.warning]
    return critical if level_tone == CRITICAL else high


# --- stepping through metrics ---


def step(items: tuple[str, ...], current: str, ticks: int, wrap: bool) -> str:
    """The item `ticks` places after `current` (before, when negative): a key wraps around like a device button, a
    knob stops at the ends. An unknown `current` counts as the first item."""
    if not items:
        return current
    index = items.index(current) if current in items else 0
    if wrap:
        return items[(index + ticks) % len(items)]
    return items[max(0, min(len(items) - 1, index + ticks))]
