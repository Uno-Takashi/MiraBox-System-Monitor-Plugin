"""The metric actions (adapters/streamdock/actions), dispatched through the plugin runtime, on the whole stack: the
shared samplers (application.monitor) over the simulated PC, with a fake timer and a recording WebSocket."""

import base64
import io
import json
import threading

import pytest
from PIL import Image

from system_monitor.adapters.render import data_url, draw_key, draw_knob
from system_monitor.adapters.simulator import GPU, SENSORS, simulated_machine
from system_monitor.adapters.streamdock import presenter
from system_monitor.adapters.streamdock.actions import ACTIONS, action_factory
from system_monitor.adapters.streamdock.actions.base import MetricAction
from system_monitor.adapters.streamdock.runtime.plugin import Plugin
from system_monitor.application.monitor import MISSING, OFFLINE, OK, SamplerRegistry, SourceView
from system_monitor.application.ports import SensorOptions
from system_monitor.domain.metrics import ACTION_METRICS
from system_monitor.domain.metrics import ACTIONS as KINDS
from system_monitor.domain.samples import SensorSnapshot

PREFIX = "com.unotakashi.systemmonitor."
SIZES = {"Keypad": (144, 144), "Knob": (176, 112)}
ORDERED = [s.id for s in SENSORS if s.kind == "fan"] + [s.id for s in SENSORS if s.kind != "fan"]


class FakeWS:
    def __init__(self):
        self.sent = []

    def send(self, message):
        self.sent.append(json.loads(message))

    def of(self, context, event):
        return [m for m in self.sent if m.get("context") == context and m["event"] == event]


class FakeTimer:
    """The plugin's scheduler: remembers the intervals, calls nothing by itself."""

    def __init__(self):
        self.intervals = {}

    def set_interval(self, key, delay_ms, callback):
        self.intervals[key] = (delay_ms, callback)

    def clear_interval(self, key):
        self.intervals.pop(key, None)

    def delays(self):
        return {key: delay for key, (delay, _) in self.intervals.items()}


class Rig:
    """The plugin with its actions, the registry over a simulated PC, and a task runner that runs the reads at once
    (or, with `defer`, when `run()` is called)."""

    def __init__(self, scenario="1", defer=False):
        self.machine = simulated_machine(scenario)
        self.defer = defer
        self.jobs = []
        self.registry = SamplerRegistry(self.machine, run_in_background=self._submit)
        self.plugin = Plugin(0, "plugin-uuid", "registerPlugin", action_factory(self.registry), connect=False)
        self.ws = FakeWS()
        self.plugin.ws = self.ws
        self.timer = FakeTimer()
        self.plugin.timer = self.timer

    def _submit(self, job):
        self.jobs.append(job)
        if not self.defer:
            self.run()

    def run(self):
        while self.jobs:
            self.jobs.pop(0)()

    def send(self, event, kind, context, **payload):
        self.plugin.handle({"event": event, "action": PREFIX + kind, "context": context, "payload": payload})

    def appear(self, kind, context, controller="Keypad", **settings) -> MetricAction:
        self.send("willAppear", kind, context, settings=settings, controller=controller)
        return self.plugin.actions[context]

    def poll(self, sampler_name):
        """The timer fires for one sampler."""
        self.timer.intervals[f"system-monitor:{sampler_name}"][1]()

    def images(self, context):
        return [m["payload"]["image"] for m in self.ws.of(context, "setImage")]

    def saved(self, context):
        return [m["payload"] for m in self.ws.of(context, "setSettings")]

    def answers(self, context):
        return [m["payload"] for m in self.ws.of(context, "sendToPropertyInspector")]


@pytest.fixture
def rig():
    return Rig()


def png_size(url):
    assert url.startswith("data:image/png;base64,")
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).size


def expected(action: MetricAction, view=None) -> str:
    """The picture the action should show now: its latest view drawn with its settings."""
    current = view or action.subscription.view()
    draw = draw_knob if action.controller == "Knob" else draw_key
    return data_url(draw(presenter.picture(action.kind, action.config, current)))


# --- appearing and drawing ---


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("controller", SIZES)
def test_every_action_appears_on_a_key_and_a_knob(rig, kind, controller):
    action = rig.appear(kind, "c", controller)
    assert isinstance(action, MetricAction) and action.kind == kind and action.controller == controller
    assert rig.ws.of("c", "setTitle") == [{"event": "setTitle", "context": "c", "payload": {"title": "", "target": 0}}]
    images = rig.images("c")
    assert len(images) == 2  # "--" before the first reading, then the reading
    assert all(png_size(url) == SIZES[controller] for url in images)
    assert images[0] == expected(action, SourceView())
    assert images[-1] == expected(action) and action.subscription.view().status == OK
    assert not rig.ws.of("c", "showAlert")


def test_a_key_and_a_knob_share_one_sampler(rig):
    key = rig.appear("cpu", "k")
    knob = rig.appear("cpu", "n", "Knob", refresh="0.5")
    assert key.subscription.sampler is knob.subscription.sampler
    assert set(key.subscription.sampler.subscribers) == {"k", "n"}
    assert rig.timer.delays() == {"system-monitor:cpu|": 500.0}  # the fastest asked for
    assert len(rig.images("n")) == 1  # the knob gets the reading the key already has


def test_polling_draws_each_new_reading(rig):
    key = rig.appear("memory", "k")
    count = len(rig.images("k"))
    rig.poll("memory|")
    assert len(rig.images("k")) == count + 1 and rig.images("k")[-1] == expected(key)
    assert len(key.subscription.view().history) == 2


def test_identical_pictures_are_not_sent_again(rig):
    key = rig.appear("memory", "k")
    count = len(rig.images("k"))
    key.show()
    key.show(SourceView())  # an old view a slow thread delivers late: drawn from the latest anyway
    rig.send("didReceiveSettings", "memory", "k", settings={})  # nothing changed
    assert len(rig.images("k")) == count


def test_drawing_before_the_action_appeared(rig):
    action = rig.plugin._create_action(PREFIX + "sensors", "x", {}, rig.plugin)
    assert action.subscription is None and action.controller is None
    action.show()  # no subscription: "nothing read yet", on a key
    assert rig.images("x") == [expected(action, SourceView())]
    reading = SourceView(OK, rig.machine.sensors(SensorOptions()).read(), ())
    action.show(reading)
    assert rig.images("x")[-1] == expected(action, reading)
    action.step(1, wrap=True)  # nothing to step through yet
    action.on_will_disappear()
    assert len(rig.ws.of("x", "showAlert")) == 1 and action._current(action.config) == ""


def test_pictures_are_drawn_one_at_a_time(rig):
    knob = rig.appear("cpu", "k", "Knob")
    inside, overlaps = [], []
    original = knob.set_image

    def set_image(url):
        if inside:
            overlaps.append(url)
        inside.append(url)
        threading.Event().wait(0.01)
        inside.pop()
        original(url)

    knob.set_image = set_image
    knob._image = None
    threads = [threading.Thread(target=knob.show) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert overlaps == [] and len(rig.images("k")) == 3  # two at appearing, one redraw


# --- gestures ---


def test_a_key_press_steps_to_the_next_metric_and_wraps(rig):
    key = rig.appear("cpu", "k")
    for metric in ("cpu.core_max", "cpu.clock", "cpu.temperature", "cpu.usage"):
        before = rig.images("k")[-1]
        rig.send("keyUp", "cpu", "k", settings=dict(key.settings))  # Stream Dock sends the saved settings
        assert rig.saved("k")[-1] == {"metric": metric} and key.settings == {"metric": metric}
        assert rig.images("k")[-1] != before and rig.images("k")[-1] == expected(key)
    rig.send("keyDown", "cpu", "k", settings={})  # only the release steps
    assert len(rig.saved("k")) == 4


def test_a_key_press_adopts_the_settings_it_carries(rig):
    key = rig.appear("memory", "k")
    rig.send("keyUp", "memory", "k", settings={"metric": "memory.swap", "theme": "accent"})
    assert rig.saved("k") == [{"metric": "memory.used", "theme": "accent"}]  # wrapped from the last
    rig.send("keyUp", "memory", "k")  # no settings: the action's own
    assert rig.saved("k")[-1] == {"metric": "memory.used_bytes", "theme": "accent"}
    rig.send("keyUp", "memory", "k", settings="not a dict")
    assert rig.saved("k")[-1]["metric"] == "memory.swap" and key.config.theme == "accent"


def test_turning_the_knob_steps_and_stops_at_the_ends(rig):
    knob = rig.appear("gpu", "n", "Knob")
    rig.send("dialRotate", "gpu", "n", ticks=1)
    assert rig.saved("n")[-1] == {"metric": "gpu.memory"}
    rig.send("dialRotate", "gpu", "n", ticks=10)
    assert rig.saved("n")[-1] == {"metric": "gpu.clock"}  # stopped at the last
    saved, images = len(rig.saved("n")), len(rig.images("n"))
    rig.send("dialRotate", "gpu", "n", ticks=1)  # already there: nothing to do
    rig.send("dialRotate", "gpu", "n", ticks=0)
    rig.send("dialRotate", "gpu", "n")
    assert (len(rig.saved("n")), len(rig.images("n"))) == (saved, images)
    rig.send("dialRotate", "gpu", "n", ticks=-2)
    assert rig.saved("n")[-1] == {"metric": "gpu.fan"} and rig.images("n")[-1] == expected(knob)
    rig.send("dialRotate", "gpu", "n", ticks=-100)
    assert rig.saved("n")[-1] == {"metric": "gpu.usage"}  # stopped at the first
    rig.send("dialRotate", "gpu", "n", ticks=-1)
    assert len(rig.saved("n")) == saved + 2


def test_turning_back_at_the_first_saves_it_explicitly(rig):
    knob = rig.appear("network", "n", "Knob")
    images = len(rig.images("n"))
    rig.send("dialRotate", "network", "n", ticks=-1)  # "" (the default) is the first: now saved by name
    assert rig.saved("n") == [{"metric": "network.down"}] and knob.config.metric == "network.down"
    assert len(rig.images("n")) == images  # the same picture


def test_a_bad_tick_count_is_logged_not_fatal(rig, monkeypatch):
    errors = []
    monkeypatch.setattr("system_monitor.adapters.streamdock.runtime.plugin.Logger.error",
                        classmethod(lambda cls, m: errors.append(m)))  # fmt: skip
    rig.appear("gpu", "n", "Knob")
    rig.send("dialRotate", "gpu", "n", ticks="many")
    assert errors and errors[0].startswith("dialRotate on n: ValueError") and "n" in rig.plugin.actions


def test_pressing_the_knob_or_tapping_its_screen_toggles_the_view(rig):
    knob = rig.appear("disk", "n", "Knob", metric="disk.free")
    before = rig.images("n")[-1]
    rig.send("dialUp", "disk", "n", settings={})
    assert rig.saved("n")[-1] == {"metric": "disk.free", "view": "value"}
    assert rig.images("n")[-1] != before and rig.images("n")[-1] == expected(knob)
    rig.send("touchTap", "disk", "n", tapPos=[10, 10], hold=False)
    assert rig.saved("n")[-1] == {"metric": "disk.free", "view": "history"} and rig.images("n")[-1] == before
    rig.send("dialDown", "disk", "n")  # the press itself does nothing; its release toggles
    assert len(rig.saved("n")) == 2


def test_a_key_in_the_value_view(rig):
    key = rig.appear("cpu", "k", view="value", theme="status")
    assert rig.images("k")[-1] == expected(key) and key.config.view == "value"


# --- following the right sampler ---


def test_the_subscription_follows_the_metrics_source(rig):
    knob = rig.appear("cpu", "n", "Knob", metric="cpu.temperature", lhm="on", lhmPort="9000", refresh="2")
    assert knob.subscription.sampler.name == "sensors|lhm:9000"
    assert knob._followed == ("sensors", "", SensorOptions(True, 9000), 2.0)
    assert rig.timer.delays() == {"system-monitor:sensors|lhm:9000": 2000.0}
    assert isinstance(knob.subscription.view().sample, SensorSnapshot)
    p = presenter.picture("cpu", knob.config, knob.subscription.view())
    assert (p.label, p.unit, p.sub) == ("CPU", "\u00b0C", "CPU Package")
    key = rig.appear("cpu", "k", metric="cpu.temperature")
    assert key.subscription.sampler.name == "sensors|builtin"


def test_the_instance_only_matters_to_gpus_drives_and_adapters(rig):
    names = {
        rig.appear("gpu", "g", instance=GPU.id).subscription.sampler.name,
        rig.appear("disk", "d", instance="D:\\").subscription.sampler.name,
        rig.appear("network", "w", instance="Ethernet").subscription.sampler.name,
        rig.appear("cpu", "c", instance="D:\\").subscription.sampler.name,
        rig.appear("memory", "m", instance="x", lhm="on").subscription.sampler.name,
        rig.appear("sensors", "s", instance="x", lhm="on").subscription.sampler.name,
    }
    assert names == {f"gpu|{GPU.id}", "disk|D:\\", "network|Ethernet", "cpu|", "memory|", "sensors|lhm:8085"}
    d = rig.plugin.actions["d"]
    assert presenter.picture("disk", d.config, d.subscription.view()).label == "D:"


def test_new_settings_follow_another_sampler_only_when_needed(rig):
    knob = rig.appear("cpu", "n", "Knob")
    first = knob.subscription
    images = len(rig.images("n"))
    rig.send("didReceiveSettings", "cpu", "n", settings={"theme": "accent"})
    assert knob.subscription is first and len(rig.images("n")) == images + 1  # redrawn in the new theme
    rig.send("didReceiveSettings", "cpu", "n", settings={"theme": "accent", "metric": "cpu.clock", "lhm": "on"})
    assert knob.subscription is first  # the same source; sensor options do not matter to it
    rig.send("didReceiveSettings", "cpu", "n", settings={"metric": "cpu.temperature"})
    second = knob.subscription
    assert first.closed and second is not first and second.sampler.name == "sensors|builtin"
    assert "n" not in first.sampler.subscribers and rig.timer.delays() == {"system-monitor:sensors|builtin": 1000.0}
    rig.send("didReceiveSettings", "cpu", "n", settings={"metric": "cpu.temperature", "lhm": "on"})
    third = knob.subscription
    assert second.closed and third.sampler.name == "sensors|lhm:8085"
    rig.send("didReceiveSettings", "cpu", "n", settings={"metric": "cpu.temperature", "lhm": "on", "refresh": "5"})
    assert third.closed and knob.subscription.sampler is third.sampler and knob.subscription.interval == 5.0
    assert rig.timer.delays() == {"system-monitor:sensors|lhm:8085": 5000.0}
    assert rig.images("n")[-1] == expected(knob) and not rig.saved("n")  # settings from Stream Dock: not saved back


def test_leaving_unsubscribes_and_stops_the_polling(rig):
    key = rig.appear("cpu", "k")
    rig.appear("cpu", "n", "Knob")
    sampler = key.subscription.sampler
    subscription = key.subscription
    rig.send("willDisappear", "cpu", "k")
    assert subscription.closed and key.subscription is None and sampler.subscribers == ("n",)
    assert rig.timer.delays() == {"system-monitor:cpu|": 1000.0}  # the knob still shows it
    rig.send("deleteAction", "cpu", "n")
    assert sampler.subscribers == () and rig.timer.intervals == {} and rig.plugin.actions == {}


def test_a_view_that_arrives_after_leaving_is_dropped(rig):
    key = rig.appear("cpu", "k")
    subscription = key.subscription
    rig.send("willDisappear", "cpu", "k")
    images = len(rig.images("k"))
    subscription._on_view(SourceView())
    assert len(rig.images("k")) == images


# --- what the action shows when a source is missing or stops ---


def test_a_missing_source_says_why():
    rig = Rig("minimal")
    gpu = rig.appear("gpu", "g", "Knob")
    assert gpu.subscription.view().status == MISSING
    p = presenter.picture("gpu", gpu.config, gpu.subscription.view())
    assert (p.value, p.caption, p.dim) == ("N/A", "NO SENSOR", True) and rig.images("g")[-1] == expected(gpu)
    rig.appear("cpu", "t", metric="cpu.temperature")
    assert rig.plugin.actions["t"].subscription.view().reason == "NO SENSOR"


def test_a_source_that_stops_keeps_the_last_value_dimmed(rig):
    knob = rig.appear("sensors", "s", "Knob")
    rig.machine.sensors(SensorOptions()).offline = True
    rig.poll("sensors|builtin")
    view = knob.subscription.view()
    assert view.status == OFFLINE and view.sample is not None
    p = presenter.picture("sensors", knob.config, view)
    assert (p.caption, p.dim, p.label) == ("OFFLINE", True, "Fan #1") and rig.images("s")[-1] == expected(knob)


# --- the sensors action ---


def test_the_sensors_action_steps_through_the_sensors():
    rig = Rig(defer=True)
    key = rig.appear("sensors", "s")
    rig.send("keyUp", "sensors", "s", settings={})  # before the first reading: nothing to step through
    rig.send("dialRotate", "sensors", "s", ticks=1)
    assert len(rig.ws.of("s", "showAlert")) == 2 and not rig.saved("s")
    rig.run()  # the first reading
    for sensor in ORDERED[1:] + ORDERED[:1]:  # from the first fan, wrapping around
        rig.send("keyUp", "sensors", "s", settings=dict(key.settings))
        assert rig.saved("s")[-1] == {"metric": sensor} and rig.images("s")[-1] == expected(key)
    knob = rig.appear("sensors", "n", "Knob")
    rig.send("dialRotate", "sensors", "n", ticks=10)
    assert rig.saved("n")[-1] == {"metric": ORDERED[-1]}  # the last sensor, and no further
    rig.send("dialRotate", "sensors", "n", ticks=-1)
    assert rig.saved("n")[-1] == {"metric": ORDERED[-2]}
    p = presenter.picture("sensors", knob.config, knob.subscription.view())
    assert p.label == "Motherboard" and rig.images("n")[-1] == expected(knob)


def test_a_sensor_that_is_gone(rig):
    key = rig.appear("sensors", "s", metric="/lpc/0/fan/7")
    p = presenter.picture("sensors", key.config, key.subscription.view())
    assert (p.value, p.caption) == ("N/A", "NOT FOUND")
    rig.send("keyUp", "sensors", "s")  # an unknown sensor counts as the first: the press goes to the second
    assert rig.saved("s")[-1] == {"metric": ORDERED[1]}


def test_the_sensors_action_without_a_sensor_source_alerts():
    rig = Rig("minimal")
    rig.appear("sensors", "s")
    rig.send("keyUp", "sensors", "s")
    assert len(rig.ws.of("s", "showAlert")) == 1 and not rig.saved("s")


# --- the property inspector ---


def test_describe_answers_at_once(rig):
    rig.appear("cpu", "c")
    rig.send("sendToPlugin", "cpu", "c", request="describe")
    [message] = rig.ws.of("c", "sendToPropertyInspector")
    assert message["action"] == PREFIX + "cpu"
    assert message["payload"] == {
        "describe": {
            "action": "cpu",
            "platform": "simulator",
            "metrics": [
                {"id": "cpu.usage", "name": "Usage", "levels": [85.0, 95.0], "levelUnit": "%"},
                {"id": "cpu.core_max", "name": "Busiest core", "levels": [95.0, 100.0], "levelUnit": "%"},
                {"id": "cpu.clock", "name": "Clock", "levels": None, "levelUnit": "%"},
                {"id": "cpu.temperature", "name": "Temperature", "levels": [85.0, 95.0], "levelUnit": "\u00b0C"},
            ],
            "instanceLabel": "",
            "sensorLevels": [80.0, 90.0],
        }
    }  # the CPU has no instances: no list follows


def test_the_instance_lists(rig):
    for kind in ("gpu", "disk", "network", "sensors", "memory"):
        rig.appear(kind, kind)
        rig.send("sendToPlugin", kind, kind, request="describe")
    gpu, disk, network, sensors = (rig.answers(k) for k in ("gpu", "disk", "network", "sensors"))
    assert gpu[0]["describe"]["instanceLabel"] == "GPU" and len(gpu[0]["describe"]["metrics"]) == 6
    assert gpu[1] == {"instances": [{"id": GPU.id, "name": GPU.name, "kind": ""}], "error": None}
    assert [i["name"] for i in disk[1]["instances"]] == ["C: (system)", "D:", "E:"]
    assert disk[0]["describe"]["instanceLabel"] == "Drive"
    assert network[1] == {"instances": [{"id": "Ethernet", "name": "Ethernet", "kind": ""}], "error": None}
    assert sensors[0]["describe"] == {"action": "sensors", "platform": "simulator", "metrics": [],
                                      "instanceLabel": "Sensor", "sensorLevels": [80.0, 90.0]}  # fmt: skip
    assert [(i["id"], i["kind"]) for i in sensors[1]["instances"]] == [
        (s, "fan" if "fan" in s else "temperature") for s in ORDERED
    ]
    assert sensors[1]["instances"][0]["name"] == "Fan #1 (Nuvoton NCT6798D)"
    assert len(rig.answers("memory")) == 1  # describe only


def test_the_sensor_list_uses_the_actions_source_options(rig):
    asked = []
    real = rig.machine.sensors

    def recording(options):
        asked.append(options)
        return real(options)

    rig.machine.sensors = recording
    rig.appear("sensors", "s", lhm="on", lhmPort="8086")
    rig.send("sendToPlugin", "sensors", "s", request="describe")
    assert SensorOptions(True, 8086) in asked and len(rig.answers("s")[1]["instances"]) == 5


def test_the_instance_list_says_why_it_is_empty():
    rig = Rig("minimal")
    rig.appear("sensors", "s")
    rig.send("sendToPlugin", "sensors", "s", request="describe")
    assert rig.answers("s")[1] == {"instances": [], "error": "NO SENSOR: no sensor source in this simulation"}
    rig.appear("gpu", "g")
    rig.send("sendToPlugin", "gpu", "g", request="describe")
    assert rig.answers("g")[1] == {"instances": [], "error": None}  # no GPU: an empty list, not an error


def test_other_requests_are_ignored(rig):
    rig.appear("gpu", "g")
    rig.send("sendToPlugin", "gpu", "g", request="listDevices")
    rig.send("sendToPlugin", "gpu", "g")
    assert rig.answers("g") == []


# --- the factory ---


def test_the_factory_makes_one_metric_action_per_kind(rig):
    assert set(ACTIONS) == set(KINDS) == set(ACTION_METRICS)
    create = action_factory(rig.registry)
    for kind in KINDS:
        action = create(PREFIX + kind, "c-" + kind, {"metric": "x"}, rig.plugin)
        assert isinstance(action, MetricAction) and action.kind == kind and action.registry is rig.registry
        assert action.settings == {"metric": "x"} and action.subscription is None
    assert create(PREFIX + "battery", "x", {}, rig.plugin) is None
    assert create("battery", "x", {}, rig.plugin) is None
    assert rig.plugin._create_action(PREFIX + "nope", "x", {}, rig.plugin) is None


def test_the_warning_levels_say_what_they_compare_with():
    from system_monitor.adapters.streamdock.actions.base import level_unit

    units = {mid: level_unit(presenter.METRICS[mid]) for mid in presenter.METRICS}
    assert units["memory.used_bytes"] == units["gpu.memory"] == units["disk.free"] == units["disk.used"] == "% used"
    assert units["cpu.usage"] == units["memory.used"] == "%" and units["gpu.temperature"] == "\u00b0C"
