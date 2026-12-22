"""Base class for one action instance (one key or knob on the device).

Derived from the MiraboxSpace StreamDock-Plugin-SDK (SDPythonSDK, MIT). See THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

import json
from typing import Any


class Action:
    """One placed instance of an action. Stream Dock identifies it by `context`.

    Subclasses override the ``on_*`` handlers they need. The plugin sets ``controller``
    ("Keypad" or "Knob") right after construction and then calls ``on_appeared()``.
    """

    # Keep the instance when its page is hidden (willDisappear) instead of dropping it.
    keep_alive_when_hidden = False

    def __init__(self, action: str, context: str, settings: dict, plugin):
        self.action = action
        self.context = context
        self.settings = settings or {}
        self.controller: str | None = None
        self.width: int | None = None  # drawable size in pixels, when Stream Dock reports it
        self.height: int | None = None
        self.plugin = plugin
        self._server = plugin.ws

    # --- lifecycle ---
    def on_appeared(self) -> None:
        """Called once ``controller`` is known."""

    def on_will_disappear(self) -> None:
        """The instance left the screen (page or profile switch)."""

    def on_delete_action(self, data: dict) -> None:
        """The user removed this instance."""

    def on_did_receive_settings(self, settings: dict) -> None:
        self.settings = settings or {}

    # --- input (override as needed) ---
    def on_key_down(self, payload: dict) -> None: ...
    def on_key_up(self, payload: dict) -> None: ...
    def on_dial_down(self, payload: dict) -> None: ...
    def on_dial_up(self, payload: dict) -> None: ...
    def on_dial_rotate(self, payload: dict) -> None: ...
    def on_touch_tap(self, payload: dict) -> None: ...
    def on_send_to_plugin(self, payload: dict) -> None: ...

    # --- output ---
    def _send(self, message: dict[str, Any]) -> None:
        if self._server:
            self._server.send(json.dumps(message))

    def set_image(self, url: str) -> None:
        """Show an image (a data: URL) on the key or the knob's control bar segment."""
        self._send({"event": "setImage", "context": self.context, "payload": {"target": 0, "image": url}})

    def set_title(self, title: str) -> None:
        self._send({"event": "setTitle", "context": self.context, "payload": {"title": title, "target": 0}})

    def set_state(self, state: int) -> None:
        self._send({"event": "setState", "context": self.context, "payload": {"state": state}})

    def set_settings(self, settings: dict) -> None:
        self.settings = settings
        self._send({"event": "setSettings", "context": self.context, "payload": settings})

    def show_ok(self) -> None:
        self._send({"event": "showOk", "context": self.context})

    def show_alert(self) -> None:
        self._send({"event": "showAlert", "context": self.context})

    def send_to_property_inspector(self, payload: dict) -> None:
        self._send(
            {"event": "sendToPropertyInspector", "action": self.action, "context": self.context, "payload": payload}
        )
