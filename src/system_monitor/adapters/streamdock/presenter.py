"""The presenter: turns what a sampler reported (`SourceView`) and an action's settings into a plain `Picture`."""

from __future__ import annotations

from ...application.monitor import MISSING, OFFLINE, SourceView
from ...domain import values as v
from ...domain.metrics import (
    FAN_RPM,
    METRICS,
    TEMPERATURE,
    Metric,
    Reading,
    badge,
    metric,
    parse_levels,
    read,
    scaled,
    sensor_metric,
    sensor_reading,
    tone,
)
from ...domain.samples import (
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
from ..render import Picture
from .settings import ActionSettings

LABELS = {"cpu": "CPU", "gpu": "GPU", "memory": "RAM", "network": "Network", "sensors": "Sensor", "disk": "Disk"}
IDLE = "IDLE"
NO_SENSOR = "NO SENSOR"
NOT_FOUND = "NOT FOUND"


def _volume_name(instance: str) -> str:
    return (instance.rstrip("\\/") or instance) if instance else ""


def _sensor(snapshot: SensorSnapshot, m: Metric | None, settings: ActionSettings) -> SensorInfo | None:
    if m is not None and m.role:  # the CPU temperature: the sensor with that role
        return snapshot.find(role=m.role)
    return snapshot.find(settings.metric)


def shown_metric(action: str, settings: ActionSettings, sample: object | None = None) -> Metric:
    """The metric an action shows: its setting (or its first), or for the sensors action the sensor chosen (or the
    first fan) in the latest snapshot."""
    if action != "sensors":
        return metric(action, settings.metric)
    if isinstance(sample, SensorSnapshot):
        sensor = sample.find(settings.metric)
        if sensor is not None:
            return sensor_metric(sensor)
    return Metric(f"sensor:{settings.metric}", "sensors", "sensors", "Sensor", "", "")  # kind unknown until read


def _reading(action: str, m: Metric, sample: object, settings: ActionSettings) -> tuple[Reading, SensorInfo | None]:
    if m.source == "sensors":
        assert isinstance(sample, SensorSnapshot)
        sensor = _sensor(sample, None if action == "sensors" else m, settings)
        return sensor_reading(m, sample, sensor), sensor
    return read(m, sample, settings.options()), None


def _label(action: str, m: Metric, sample: object | None, sensor: SensorInfo | None, settings: ActionSettings) -> str:
    if action == "memory" and m.id == "memory.swap":
        return "Swap"
    if action == "disk":
        volume = getattr(sample, "volume", None)
        name = volume.name if volume is not None else _volume_name(settings.instance)
        return v.ascii_text(name, LABELS["disk"]) if name else LABELS["disk"]
    if action == "network" and settings.instance:
        return v.ascii_text(settings.instance, LABELS["network"])
    if action == "sensors" and sensor is not None:
        return v.ascii_text(sensor.name, LABELS["sensors"])
    return LABELS.get(action, action.upper())


def _history(action: str, m: Metric, view: SourceView, settings: ActionSettings) -> tuple[float | None, ...]:
    readings = []
    for sample in view.history:
        try:
            reading, _ = _reading(action, m, sample, settings)
        except Exception:  # a sample of another shape (the sensor list changed): a gap
            reading = Reading(None, v.NONE, "")
        readings.append(reading)
    if any(r.level is not None for r in readings):
        return tuple(r.level for r in readings)
    floor = next((r.floor for r in readings if r.number is not None), 1.0)
    return tuple(scaled([r.number for r in readings], floor))


def picture(action: str, settings: ActionSettings, view: SourceView) -> Picture:
    """The picture's content for an action showing `view` of its current metric's source."""
    m = shown_metric(action, settings, view.sample)
    common = {"theme": settings.theme, "view": settings.view}
    if view.status == MISSING:
        return Picture(
            _label(action, m, None, None, settings), v.NA, "", "", view.reason, "missing", dim=True, **common
        )
    if view.sample is None:  # nothing read yet, or the source stopped before its first answer
        label, unit = _label(action, m, None, None, settings), read_unit(m, settings)
        if view.status == OFFLINE:
            return Picture(label, v.NONE, unit, "", view.reason or "OFFLINE", "offline", dim=True, **common)
        return Picture(label, v.NONE, unit, "", m.caption, **common)
    try:
        reading, sensor = _reading(action, m, view.sample, settings)
    except (AssertionError, AttributeError, KeyError, TypeError):
        # a view of the source this action showed a moment ago (its metric just changed): wait for the new one
        return Picture(_label(action, m, None, None, settings), v.NONE, read_unit(m, settings), "", m.caption, **common)
    label = _label(action, m, view.sample, sensor, settings)
    history = _history(action, m, view, settings)
    if m.source == "sensors" and sensor is None:
        reason = NOT_FOUND if action == "sensors" and settings.metric else NO_SENSOR
        return Picture(label, v.NA, "", "", reason, "missing", dim=True, **common)
    level = reading.level if reading.level is not None else (history[-1] if history else None)
    if view.status == OFFLINE:  # the last value dimmed, its bar too (rates and rpm: scaled to the history)
        return Picture(label, reading.text, reading.unit, reading.sub, view.reason or "OFFLINE", "offline", False, True,
                       level, history, **common)  # fmt: skip
    if reading.number is None:
        if len(view.history) <= 1 or any(h is not None for h in history):
            # usage and rates need two readings (not yet), or a rate restarted for one reading (a counter reset, an
            # adapter came or went): "--", not "no sensor"
            return Picture(label, v.NONE, reading.unit, reading.sub, m.caption, history=history, **common)
        return Picture(label, v.NA, "", reading.sub, NO_SENSOR, "missing", dim=True, **common)
    levels = parse_levels(settings.levels.get(m.id), m.levels)
    level_tone = tone(reading.alert, levels)
    warning = badge(m, level_tone)
    caption = warning or (IDLE if m.kind == FAN_RPM and reading.number == 0 else m.caption)
    return Picture(label, reading.text, reading.unit, reading.sub, caption, level_tone, bool(warning), False, level,
                   history, **common)  # fmt: skip


def read_unit(m: Metric, settings: ActionSettings) -> str:
    """The unit shown beside "--" before the first reading."""
    if m.source == "sensors":
        return "rpm" if m.kind == FAN_RPM else v.DEGREES if m.kind == TEMPERATURE else ""
    return read(m, _EMPTY[m.source], settings.options()).unit


# Samples with nothing read, so every metric of them reads "--" with the unit it is shown in (memory: NaN, since a
# 0 would read "0 B" and give "-- B" for the used GB instead of "-- GB").
_EMPTY: dict[str, object] = {
    "cpu": CpuSample(),
    "memory": MemorySample(0, float("nan"), float("nan")),  # type: ignore[arg-type]
    "gpu": GpuSample(GpuInfo("", "")),
    "disk": DiskSample(VolumeInfo("", "")),
    "network": NetworkSample(AdapterInfo("", "")),
}

__all__ = ["METRICS", "picture", "shown_metric"]
