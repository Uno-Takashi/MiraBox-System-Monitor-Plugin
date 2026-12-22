"""The plugin runtime (adapters/streamdock/runtime): dispatch, action output, timer, logger."""

import json
import logging
import sys
import threading

import pytest
import websocket

from system_monitor.adapters.streamdock.runtime import logger as logger_module
from system_monitor.adapters.streamdock.runtime.action import Action
from system_monitor.adapters.streamdock.runtime.logger import Logger
from system_monitor.adapters.streamdock.runtime.plugin import Plugin
from system_monitor.adapters.streamdock.runtime.timer import Timer


class FakeWS:
    def __init__(self):
        self.sent = []

    def send(self, message):
        self.sent.append(json.loads(message))


class Recorder(Action):
    def __init__(self, *args):
        super().__init__(*args)
        self.calls = []

    def on_appeared(self):
        self.calls.append(("appeared", self.controller, self.width, self.height, self.settings))

    def on_will_disappear(self):
        self.calls.append(("gone",))

    def on_delete_action(self, data):
        self.calls.append(("deleted", data["context"]))

    def on_did_receive_settings(self, settings):
        super().on_did_receive_settings(settings)
        self.calls.append(("settings", self.settings))


def _record(name):
    def handler(self, payload):
        self.calls.append((name, payload))

    return handler


for _event, _method in (
    ("keyDown", "on_key_down"),
    ("keyUp", "on_key_up"),
    ("dialDown", "on_dial_down"),
    ("dialUp", "on_dial_up"),
    ("dialRotate", "on_dial_rotate"),
    ("touchTap", "on_touch_tap"),
    ("sendToPlugin", "on_send_to_plugin"),
):
    setattr(Recorder, _method, _record(_event))


@pytest.fixture
def errors(monkeypatch):
    logged = []
    monkeypatch.setattr(Logger, "error", classmethod(lambda cls, m: logged.append(m)))
    return logged


def make_plugin():
    made = []

    def create(uuid, context, settings, plugin):
        if uuid.endswith("nope"):
            return None
        action = Recorder(uuid, context, settings, plugin)
        made.append(action)
        return action

    plugin = Plugin(0, "uuid", "registerPlugin", create, connect=False)
    plugin.ws = FakeWS()
    return plugin, made


def test_register_on_open(monkeypatch):
    infos = []
    monkeypatch.setattr(Logger, "info", classmethod(lambda cls, m: infos.append(m)))
    plugin, _ = make_plugin()
    ws = FakeWS()
    plugin._on_open(ws, "registerPlugin")
    assert ws.sent == [{"event": "registerPlugin", "uuid": "uuid"}] and infos == ["WebSocket connected"]


def test_every_input_event_reaches_the_action(errors):
    plugin, made = make_plugin()
    appear = {"controller": "Knob", "width": 176, "height": 112, "settings": {"metric": "cpu.clock"}}
    plugin.handle({"event": "willAppear", "action": "x.cpu", "context": "c", "payload": appear})
    plugin.handle({"event": "willAppear", "action": "x.cpu", "context": "c", "payload": {}})  # already there
    for event in ("keyDown", "keyUp", "dialDown", "dialUp", "dialRotate", "touchTap", "sendToPlugin"):
        plugin.handle({"event": event, "context": "c", "payload": {"event": event}})
    plugin.handle({"event": "dialRotate", "context": "c"})  # no payload: an empty one
    plugin.handle({"event": "titleParametersDidChange", "context": "c", "payload": {}})  # not handled: ignored
    plugin.handle({"event": "keyUp", "context": "nobody", "payload": {}})  # no such action: ignored
    [action] = made
    assert action.calls == [
        ("appeared", "Knob", 176, 112, {"metric": "cpu.clock"}),
        ("keyDown", {"event": "keyDown"}),
        ("keyUp", {"event": "keyUp"}),
        ("dialDown", {"event": "dialDown"}),
        ("dialUp", {"event": "dialUp"}),
        ("dialRotate", {"event": "dialRotate"}),
        ("touchTap", {"event": "touchTap"}),
        ("sendToPlugin", {"event": "sendToPlugin"}),
        ("dialRotate", {}),
    ]
    assert action.action == "x.cpu" and action.context == "c" and errors == []


def test_settings_disappearing_and_deleting(errors):
    plugin, made = make_plugin()
    plugin.handle({"event": "willAppear", "action": "x.cpu", "context": "c", "payload": {"settings": {"a": 1}}})
    plugin.handle({"event": "didReceiveSettings", "context": "c", "payload": {"settings": {"b": 2}}})
    plugin.handle({"event": "didReceiveSettings", "context": "c", "payload": {}})
    plugin.handle({"event": "didReceiveSettings", "context": "nobody", "payload": {"settings": {"c": 3}}})
    plugin.handle({"event": "willDisappear", "context": "c"})
    plugin.handle({"event": "willDisappear", "context": "c"})  # gone already
    assert made[0].calls[1:] == [("settings", {"b": 2}), ("settings", {}), ("gone",)]
    assert plugin.actions == {}

    plugin.handle({"event": "willAppear", "action": "x.cpu", "context": "d", "payload": {}})
    plugin.handle({"event": "deleteAction", "context": "d"})
    plugin.handle({"event": "deleteAction", "context": "d"})  # deleted already
    assert made[1].calls[1:] == [("deleted", "d")] and plugin.actions == {}
    assert made[1].controller is None and made[1].width is None and made[1].settings == {}


def test_kept_alive_actions_stay_when_hidden():
    plugin, made = make_plugin()
    Recorder.keep_alive_when_hidden = True
    try:
        plugin.handle({"event": "willAppear", "action": "x.cpu", "context": "c", "payload": {}})
        plugin.handle({"event": "willDisappear", "context": "c"})
        assert "c" in plugin.actions and made[0].calls[-1] == ("gone",)
        plugin.handle({"event": "willAppear", "action": "x.cpu", "context": "c", "payload": {}})
        assert len(made) == 1  # the kept instance is not made again
        plugin.handle({"event": "deleteAction", "context": "c"})
        assert plugin.actions == {}
    finally:
        Recorder.keep_alive_when_hidden = False


def test_unknown_actions_are_logged_and_not_kept(errors):
    plugin, made = make_plugin()
    plugin.handle({"event": "willAppear", "action": "x.nope", "context": "c", "payload": {}})
    assert plugin.actions == {} and made == [] and errors == ["unknown action 'x.nope'"]
    seen = []
    nothing = Plugin(0, "uuid", "registerPlugin", lambda *a: seen.append(a[:3]), connect=False)
    nothing.handle({"event": "willAppear", "context": "e", "payload": None})  # no action, no payload
    assert seen == [("", "e", {})] and nothing.actions == {} and errors[-1] == "unknown action None"


def test_a_failing_handler_is_logged_and_the_connection_kept(errors):
    plugin, made = make_plugin()
    plugin.handle({"event": "willAppear", "action": "x.cpu", "context": "c", "payload": {}})

    def boom(payload):
        raise RuntimeError("broken")

    made[0].on_touch_tap = boom
    plugin.handle({"event": "touchTap", "context": "c", "payload": {}})
    assert errors == ["touchTap on c: RuntimeError('broken')"] and "c" in plugin.actions

    def failing_factory(uuid, context, settings, plugin):
        raise ValueError("no such kind")

    broken = Plugin(0, "uuid", "registerPlugin", failing_factory, connect=False)
    broken.handle({"event": "willAppear", "action": "x.cpu", "context": "d", "payload": {}})
    assert errors[-1] == "willAppear on d: ValueError('no such kind')" and broken.actions == {}


def test_websocket_callbacks_parse_and_log(errors):
    plugin = Plugin(0, "uuid", "registerPlugin", lambda *a: None, connect=False)
    plugin.ws.on_message(plugin.ws, json.dumps({"event": "willAppear", "action": "x", "context": "c"}))
    plugin.ws.on_error(plugin.ws, "boom")
    assert errors == ["unknown action 'x'", "WebSocket error: boom"]
    assert not plugin.stopped.is_set()
    plugin.ws.on_close(plugin.ws, 1000, "bye")
    assert plugin.stopped.is_set()


def test_a_normal_close_is_not_logged_as_an_error(errors, monkeypatch):
    """websocket-client (1.9) passes Stream Dock's normal close (code 1000) to on_error before on_close."""
    infos = []
    monkeypatch.setattr(Logger, "info", classmethod(lambda cls, m: infos.append(m)))
    plugin = Plugin(0, "uuid", "registerPlugin", lambda *a: None, connect=False)
    normal = websocket.WebSocketConnectionClosedException("Connection closed normally (code 1000)")
    normal.status_code = 1000
    plugin.ws.on_error(plugin.ws, normal)
    assert infos == ["WebSocket closed: Connection closed normally (code 1000)"] and errors == []
    going_away = websocket.WebSocketConnectionClosedException("Connection closed (code 1001)")
    going_away.status_code = 1001
    plugin.ws.on_error(plugin.ws, going_away)
    plugin.ws.on_error(plugin.ws, websocket.WebSocketConnectionClosedException("closed unexpectedly"))
    assert errors == ["WebSocket error: Connection closed (code 1001)", "WebSocket error: closed unexpectedly"]


def test_the_connection_url_and_the_thread(monkeypatch):
    started = threading.Event()
    urls = []

    def run_forever(self):
        urls.append(self.url)
        started.set()

    monkeypatch.setattr(websocket.WebSocketApp, "run_forever", run_forever)
    plugin = Plugin(54321, "uuid", "registerPlugin", lambda *a: None, connect=True)
    assert started.wait(2) and urls == ["ws://127.0.0.1:54321"]
    assert plugin.stopped.wait(2)  # run_forever returned: the connection has ended


def test_stopped_is_set_even_when_run_forever_raises(monkeypatch):
    def run_forever(self):
        raise OSError("refused")

    monkeypatch.setattr(websocket.WebSocketApp, "run_forever", run_forever)
    monkeypatch.setattr(threading, "excepthook", lambda args: None)  # the thread's traceback is expected
    plugin = Plugin(0, "uuid", "registerPlugin", lambda *a: None, connect=True)
    assert plugin.stopped.wait(2)


def test_no_connection_without_connect(monkeypatch):
    monkeypatch.setattr(websocket.WebSocketApp, "run_forever", lambda self: pytest.fail("connected"))
    plugin = Plugin(0, "uuid", "registerPlugin", lambda *a: None, connect=False)
    assert not plugin.stopped.is_set() and plugin.actions == {} and plugin.plugin_uuid == "uuid"


def test_the_send_helpers_json():
    plugin, _ = make_plugin()
    a = Action("com.x.cpu", "ctx", None, plugin)
    a.set_image("data:image/png;base64,AAAA")
    a.set_title("t")
    a.set_state(1)
    a.set_settings({"metric": "cpu.clock"})
    a.show_ok()
    a.show_alert()
    a.send_to_property_inspector({"describe": {}})
    assert plugin.ws.sent == [
        {"event": "setImage", "context": "ctx", "payload": {"target": 0, "image": "data:image/png;base64,AAAA"}},
        {"event": "setTitle", "context": "ctx", "payload": {"title": "t", "target": 0}},
        {"event": "setState", "context": "ctx", "payload": {"state": 1}},
        {"event": "setSettings", "context": "ctx", "payload": {"metric": "cpu.clock"}},
        {"event": "showOk", "context": "ctx"},
        {"event": "showAlert", "context": "ctx"},
        {"event": "sendToPropertyInspector", "action": "com.x.cpu", "context": "ctx", "payload": {"describe": {}}},
    ]
    assert a.settings == {"metric": "cpu.clock"}


def test_the_default_handlers_do_nothing():
    plugin, _ = make_plugin()
    a = Action("x", "c", {"k": "v"}, plugin)
    for handler in (
        a.on_key_down,
        a.on_key_up,
        a.on_dial_down,
        a.on_dial_up,
        a.on_dial_rotate,
        a.on_touch_tap,
        a.on_send_to_plugin,
        a.on_delete_action,
    ):
        assert handler({}) is None
    a.on_appeared()
    a.on_will_disappear()
    assert plugin.ws.sent == [] and a.settings == {"k": "v"}
    a.on_did_receive_settings(None)
    assert a.settings == {}


def test_an_action_without_a_connection_sends_nothing():
    class NoWS:
        ws = None

    a = Action("x", "c", {}, NoWS())
    a.show_alert()
    a.set_settings({"a": 1})
    assert a.settings == {"a": 1}


def test_the_timer_repeats_at_its_interval_and_survives_a_failing_callback(errors):
    timer = Timer(tick=0.005)
    ran = threading.Event()
    count = []

    def tick():
        count.append(1)
        if len(count) >= 3:
            ran.set()

    timer.set_interval("boom", 1, lambda: 1 / 0)
    timer.set_interval("ok", 2, tick)
    assert ran.wait(2)  # called again and again
    timer.clear_interval("ok")
    timer.clear_interval("boom")
    timer.clear_interval("never set")
    threading.Event().wait(0.02)  # a call that was already under way ends
    settled = len(count)
    threading.Event().wait(0.05)
    assert len(count) == settled  # not called after clear_interval
    assert any(e.startswith("timer boom: division by zero") for e in errors)


def test_the_timer_waits_one_delay_before_the_first_call():
    timer = Timer(tick=0.005)
    called = threading.Event()
    timer.set_interval("slow", 60_000, called.set)
    assert not called.wait(0.05)
    timer.set_interval("slow", 1, called.set)  # set again: replaced
    assert called.wait(2)
    timer.clear_interval("slow")


@pytest.fixture
def fresh_logger(monkeypatch):
    """The named logger without handlers, restored afterwards."""
    named = logging.getLogger("SystemMonitor")
    old = named.handlers[:]
    named.handlers.clear()
    monkeypatch.setattr(Logger, "_logger", None)
    try:
        yield named
    finally:
        for h in named.handlers:
            h.close()
        named.handlers[:] = old


def test_the_logger_writes_to_logs_in_the_plugin_folder(tmp_path, monkeypatch, fresh_logger):
    monkeypatch.setattr(logger_module, "_log_dir", lambda: str(tmp_path / "logs"))
    Logger.info("hello")
    Logger.warning("careful")
    Logger.error("bad")
    for h in fresh_logger.handlers:
        h.flush()
    text = (tmp_path / "logs" / "plugin.log").read_text(encoding="utf-8")
    assert " - INFO - hello" in text and " - WARNING - careful" in text and " - ERROR - bad" in text
    assert Logger.get() is fresh_logger and logger_module._build() is fresh_logger  # built once
    assert len(fresh_logger.handlers) == 2  # the console and the file


def test_the_logger_without_a_console_or_a_writable_folder(tmp_path, monkeypatch, fresh_logger):
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    monkeypatch.setattr(logger_module, "_log_dir", lambda: str(blocked / "logs"))
    monkeypatch.setattr(sys, "stderr", None)
    logger = logger_module._build()
    assert logger.handlers == []


def test_the_log_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "SystemMonitor.exe"))
    assert logger_module._log_dir() == str(tmp_path / "logs")  # next to the executable
    monkeypatch.delattr(sys, "frozen")
    root = logger_module.os.path.dirname(logger_module._log_dir())
    assert logger_module.os.path.isfile(logger_module.os.path.join(root, "pyproject.toml"))  # the repository root
