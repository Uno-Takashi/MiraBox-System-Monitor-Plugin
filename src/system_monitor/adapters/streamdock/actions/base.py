"""The metric action: one placed key or knob showing one metric of one kind of hardware.

UUIDs: com.unotakashi.systemmonitor.{cpu,gpu,memory,disk,network,sensors}, each on a key or a knob (one class:
`controller` from willAppear says which picture to draw).

- key press (released): the next metric of the action, wrapping around like a device button;
- knob turn: the next or previous metric, stopping at the first and the last;
- knob press (released) or a tap on the screen above it: switch the view between history and value.

The chosen metric and view are saved in the action's settings, so they survive a restart. The sensors action steps
through the sensors its source reports (fans first, then temperatures). Reading happens in the shared samplers,
never on the WebSocket thread; this class only subscribes, draws and sends.
"""

from __future__ import annotations

import threading

from ....application.monitor import SamplerRegistry, SourceView, Subscription
from ....application.use_cases import Choice
from ....domain.metrics import (
    ACTION_METRICS,
    SENSOR_TEMPERATURE_LEVELS,
    SIZE,
    SPACE,
    TEMPERATURE,
    Metric,
    step,
)
from ....domain.samples import SensorSnapshot
from ...render import data_url, draw_key, draw_knob
from .. import presenter
from ..runtime.action import Action
from ..settings import ActionSettings

KNOB = "Knob"


def level_unit(m: Metric) -> str:
    """What a metric's warning levels are compared with, for the settings panel: sizes and free space warn on the
    share in use."""
    if m.kind == TEMPERATURE:
        return "\u00b0C"
    return "% used" if m.kind == SIZE or m.warning == SPACE else "%"


INSTANCE_LABELS = {"gpu": "GPU", "disk": "Drive", "network": "Adapter", "sensors": "Sensor"}


class MetricAction(Action):
    def __init__(self, action: str, context: str, settings: dict, plugin, registry: SamplerRegistry):
        super().__init__(action, context, settings, plugin)
        self.kind = action.rsplit(".", 1)[-1]
        self.registry = registry
        self.subscription: Subscription | None = None
        self._followed: tuple | None = None  # what the subscription follows: (source, instance, sensors, interval)
        self._image: str | None = None
        self._show_lock = threading.Lock()  # views arrive on the samplers' threads

    @property
    def config(self) -> ActionSettings:
        return ActionSettings.parse(self.settings)

    # --- following the right sampler ---
    def _source(self, config: ActionSettings) -> tuple[str, str]:
        m = presenter.shown_metric(self.kind, config)
        if m.source in ("gpu", "disk", "network"):
            return m.source, config.instance
        return m.source, ""

    def _follow(self) -> None:
        config = self.config
        source, instance = self._source(config)
        sensors = config.sensor_options() if source == "sensors" else None
        wanted = (source, instance, sensors, config.refresh)
        if self.subscription is not None and wanted == self._followed:
            return
        self._leave()
        sub = self.registry.subscription(self.context, source, instance, config.refresh, self.show, sensors)
        self.subscription, self._followed = sub, wanted
        sub.start(self.plugin.timer)

    def _leave(self) -> None:
        if self.subscription is not None:
            self.subscription.close()
            self.subscription = None
            self._followed = None

    # --- lifecycle ---
    def on_appeared(self) -> None:
        self.set_title("")  # the picture carries everything
        self._image = None
        self._follow()

    def on_will_disappear(self) -> None:
        self._leave()

    def on_delete_action(self, data: dict) -> None:
        self._leave()

    def on_did_receive_settings(self, settings: dict) -> None:
        super().on_did_receive_settings(settings)
        self._follow()
        self.show()

    # --- drawing ---
    def show(self, view: SourceView | None = None) -> None:
        """Draw and send the picture, always from the subscription's latest view; skip it when nothing changed."""
        with self._show_lock:
            sub = self.subscription
            current = sub.view() if sub is not None else (view or SourceView())
            picture = presenter.picture(self.kind, self.config, current)
            draw = draw_knob if self.controller == KNOB else draw_key
            url = data_url(draw(picture))
            if url != self._image:
                self.set_image(url)
                self._image = url

    # --- gestures ---
    def _metric_ids(self) -> tuple[str, ...]:
        if self.kind != "sensors":
            return ACTION_METRICS[self.kind]
        sample = self.subscription.view().sample if self.subscription is not None else None
        return tuple(s.id for s in sample.ordered()) if isinstance(sample, SensorSnapshot) else ()

    def _current(self, config: ActionSettings) -> str:
        if self.kind != "sensors":
            return presenter.shown_metric(self.kind, config).id
        sample = self.subscription.view().sample if self.subscription is not None else None
        sensor = sample.find(config.metric) if isinstance(sample, SensorSnapshot) else None
        return sensor.id if sensor is not None else config.metric

    def _save(self, **changes: str) -> None:
        self.set_settings({**self.settings, **changes})
        self._follow()
        self.show()

    def step(self, ticks: int, wrap: bool) -> None:
        ids = self._metric_ids()
        if not ids:  # the sensors action before its first reading: nothing to step through
            self.show_alert()
            return
        config = self.config
        current = self._current(config)
        new = step(ids, current, ticks, wrap)
        if new != current or config.metric != new:
            self._save(metric=new)

    def toggle_view(self) -> None:
        self._save(view="value" if self.config.view == "history" else "history")

    def on_key_up(self, payload: dict) -> None:
        if isinstance(payload.get("settings"), dict):
            self.settings = payload["settings"]  # the key's current configuration
        self.step(+1, wrap=True)

    def on_dial_rotate(self, payload: dict) -> None:
        ticks = int(payload.get("ticks") or 0)
        if ticks:
            self.step(ticks, wrap=False)

    def on_dial_up(self, payload: dict) -> None:
        self.toggle_view()

    def on_touch_tap(self, payload: dict) -> None:
        self.toggle_view()

    # --- the property inspector ---
    def describe(self) -> dict:
        metrics = [
            {
                "id": mid,
                "name": presenter.METRICS[mid].name,
                "levels": presenter.METRICS[mid].levels,
                "levelUnit": level_unit(presenter.METRICS[mid]),
            }
            for mid in ACTION_METRICS[self.kind]
        ]
        return {
            "action": self.kind,
            "platform": self.registry.machine.platform,
            "metrics": metrics,
            "instanceLabel": INSTANCE_LABELS.get(self.kind, ""),
            "sensorLevels": SENSOR_TEMPERATURE_LEVELS,
        }

    def on_send_to_plugin(self, payload: dict) -> None:
        """{"request": "describe"} -> {"describe": {action, platform, metrics, instanceLabel}} at once, then
        {"instances": [{id, name, kind}], "error": null | "why"} once the list was read (in the background; without
        the "" default, which the property inspector lists itself)."""
        if payload.get("request") != "describe":
            return
        self.send_to_property_inspector({"describe": self.describe()})
        if self.kind in INSTANCE_LABELS:
            self.registry.list_instances(self.kind, self.config.sensor_options(), self._send_instances)

    def _send_instances(self, choices: list[Choice], error: str | None) -> None:
        # "" (the default: all adapters) is not listed: the property inspector has its own first entry for it
        listed = [{"id": c.id, "name": c.name, "kind": c.kind} for c in choices if c.id]
        self.send_to_property_inspector({"instances": listed, "error": error})
