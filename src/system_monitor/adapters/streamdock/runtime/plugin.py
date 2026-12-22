"""The WebSocket connection to MiraBox Stream Dock and the dispatch of its events to action instances.

Derived from the MiraboxSpace StreamDock-Plugin-SDK (SDPythonSDK, MIT). See THIRD_PARTY_NOTICES.md.
Changes from the SDK: actions come from an explicit registry instead of a directory scan, the
action learns its controller ("Keypad" / "Knob") from willAppear, touchTap (the N4 Pro screen
above a knob, upstream-documented) reaches the action, the SDK's optional HTTPS server (which
listened on all interfaces) is left out, and `stopped` is set when the connection ends however it
ends (closed, refused or dropped, even before anyone watched for it).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable

import websocket

from .action import Action
from .logger import Logger
from .timer import Timer

ActionFactory = Callable[[str, str, dict, "Plugin"], "Action | None"]

# Events whose handler takes the payload, by method name on the action.
_INPUT_EVENTS = {
    "keyDown": "on_key_down",
    "keyUp": "on_key_up",
    "dialDown": "on_dial_down",
    "dialUp": "on_dial_up",
    "dialRotate": "on_dial_rotate",
    "touchTap": "on_touch_tap",
    "sendToPlugin": "on_send_to_plugin",
}


class Plugin:
    def __init__(
        self, port: int, plugin_uuid: str, register_event: str, create_action: ActionFactory, connect: bool = True
    ):
        self.plugin_uuid = plugin_uuid
        self.actions: dict[str, Action] = {}
        self.timer = Timer()
        self.stopped = threading.Event()  # set when the connection to Stream Dock has ended
        self._create_action = create_action
        self.ws = websocket.WebSocketApp(
            f"ws://127.0.0.1:{port}",
            on_open=lambda ws: self._on_open(ws, register_event),
            on_message=lambda ws, message: self.handle(json.loads(message)),
            on_error=lambda ws, error: self._on_error(error),
            on_close=lambda ws, status_code, message: self.stopped.set(),
        )
        if connect:
            threading.Thread(target=self._run, daemon=True).start()

    @staticmethod
    def _on_error(error: object) -> None:
        # websocket-client reports Stream Dock's normal close (code 1000) here too: that is not an error
        if getattr(error, "status_code", None) == 1000:
            Logger.info(f"WebSocket closed: {error}")
        else:
            Logger.error(f"WebSocket error: {error}")

    def _run(self) -> None:
        try:
            self.ws.run_forever()
        finally:
            self.stopped.set()  # also when run_forever returns without calling on_close (a refused connection)

    def _on_open(self, ws, register_event: str) -> None:
        Logger.info("WebSocket connected")
        ws.send(json.dumps({"event": register_event, "uuid": self.plugin_uuid}))

    def handle(self, data: dict) -> None:
        """Dispatch one event from Stream Dock."""
        event = data.get("event")
        context = data.get("context")
        payload = data.get("payload") or {}
        action = self.actions.get(context)
        try:
            if event == "willAppear":
                if action is None:
                    self._appear(data, context, payload)
            elif event == "willDisappear" and action:
                action.on_will_disappear()
                if not action.keep_alive_when_hidden:
                    del self.actions[context]
            elif event == "deleteAction" and action:
                action.on_delete_action(data)
                self.actions.pop(context, None)
            elif event == "didReceiveSettings" and action:
                action.on_did_receive_settings(payload.get("settings") or {})
            elif event in _INPUT_EVENTS and action:
                getattr(action, _INPUT_EVENTS[event])(payload)
        except Exception as e:  # a failing handler must not drop the connection
            Logger.error(f"{event} on {context}: {e!r}")

    def _appear(self, data: dict, context: str, payload: dict) -> None:
        action = self._create_action(data.get("action", ""), context, payload.get("settings") or {}, self)
        if action is None:
            Logger.error(f"unknown action {data.get('action')!r}")
            return
        action.controller = payload.get("controller")
        action.width = payload.get("width")
        action.height = payload.get("height")
        self.actions[context] = action
        action.on_appeared()
