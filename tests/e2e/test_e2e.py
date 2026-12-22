"""End to end: the real plugin process (main.py) on the simulated PC (SYSTEM_MONITOR_SIMULATOR=1) against a fake
MiraBox Stream Dock (a WebSocket server on 127.0.0.1 in this test).

Every action appears on a key and on a knob and gets a PNG of the right size; then each is pressed, turned both
ways, pressed as a knob and given new settings, and each gesture brings a new picture (and, for a new metric or
view, a setSettings with it). When the WebSocket closes, the plugin exits by itself with code 0.
scripts/exe_smoke.py runs a shorter version of this against the packaged binary.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from websockets.asyncio.server import ServerConnection, serve

from system_monitor.adapters.simulator import SENSORS
from system_monitor.domain.metrics import ACTION_METRICS, ACTIONS

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "com.unotakashi.systemmonitor."
SIZES = {"Keypad": (144, 144), "Knob": (176, 112)}
DATA_URL = "data:image/png;base64,"
TIMEOUT = 10.0
SLOW = {"refresh": "5"}  # the samplers poll every 5 s: a picture that comes at once comes from the event
FANS = [s.id for s in SENSORS if s.kind == "fan"]


def plugin_command(port: int) -> list[str]:
    info = json.dumps({"application": {"platform": "windows", "version": "3"}, "devices": []})
    return [sys.executable, "main.py", "-port", str(port), "-pluginUUID", "e2e-uuid", "-registerEvent",
            "registerPlugin", "-info", info]  # fmt: skip


def png_size(url: str) -> tuple[int, int]:
    assert url.startswith(DATA_URL), url[:40]
    data = base64.b64decode(url[len(DATA_URL) :])
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
    return struct.unpack(">II", data[16:24])


class FakeStreamDock:
    """The WebSocket server side of Stream Dock, for one plugin process."""

    def __init__(self) -> None:
        self.received: asyncio.Queue[dict] = asyncio.Queue()
        self.connected = asyncio.Event()
        self.ws: ServerConnection | None = None
        self.register: dict | None = None
        self.controllers: dict[str, str] = {}
        self.last_image: dict[str, str] = {}
        self.sizes: list[tuple[str, tuple[int, int]]] = []

    async def handler(self, ws: ServerConnection) -> None:
        self.ws = ws
        self.register = json.loads(await ws.recv())
        self.connected.set()
        async for raw in ws:
            message = json.loads(raw)
            if message.get("event") == "setImage":
                context = message["context"]
                self.sizes.append((context, png_size(message["payload"]["image"])))
                self.last_image[context] = message["payload"]["image"]
            await self.received.put(message)

    async def send(self, event: str, context: str, payload: dict) -> None:
        assert self.ws is not None
        kind = context.split("-")[0]
        message = {"event": event, "action": PREFIX + kind, "context": context, "device": "e2e", "payload": payload}
        await self.ws.send(json.dumps(message))

    async def expect(self, event: str, context: str, check=lambda payload: True) -> dict:
        """The next `event` for `context` that passes `check` (other messages are skipped)."""
        async with asyncio.timeout(TIMEOUT):
            while True:
                message = await self.received.get()
                if message.get("event") == event and message.get("context") == context and check(message["payload"]):
                    return message["payload"]

    async def new_picture(self, context: str, before: str) -> str:
        payload = await self.expect("setImage", context, lambda p: p["image"] != before)
        assert png_size(payload["image"]) == SIZES[self.controllers[context]]
        return payload["image"]

    async def appear(self, context: str, controller: str, settings: dict) -> None:
        self.controllers[context] = controller
        where = {"coordinates": {"column": 0, "row": 0}, "state": 0, "isInMultiAction": False}
        await self.send("willAppear", context, {"settings": settings, "controller": controller, **where})
        assert await self.expect("setTitle", context) == {"title": "", "target": 0}
        await self.expect("setImage", context)

    async def gesture(self, context: str, event: str, payload: dict, saved: dict | None) -> None:
        """Send an event; expect `saved` as the action's new settings (if any) and a new picture."""
        before = self.last_image[context]
        await self.send(event, context, payload)
        if saved is not None:
            assert await self.expect("setSettings", context) == saved
        await self.new_picture(context, before)


async def steps(dock: FakeStreamDock) -> None:
    for kind in ACTIONS:
        for controller in SIZES:
            await dock.appear(f"{kind}-{controller.lower()}", controller, dict(SLOW))

    for kind in ACTIONS:
        key, knob = f"{kind}-keypad", f"{kind}-knob"
        second = FANS[1] if kind == "sensors" else ACTION_METRICS[kind][1]
        first = FANS[0] if kind == "sensors" else ACTION_METRICS[kind][0]
        await dock.gesture(key, "keyUp", {"settings": dict(SLOW), "state": 0}, {**SLOW, "metric": second})
        await dock.gesture(knob, "dialRotate", {"settings": dict(SLOW), "ticks": 1, "pressed": False},
                           {**SLOW, "metric": second})  # fmt: skip
        await dock.gesture(knob, "dialRotate", {"settings": dict(SLOW), "ticks": -1, "pressed": False},
                           {**SLOW, "metric": first})  # fmt: skip
        await dock.gesture(knob, "dialUp", {"settings": dict(SLOW), "controller": "Knob"},
                           {**SLOW, "metric": first, "view": "value"})  # fmt: skip
        await dock.gesture(knob, "didReceiveSettings", {"settings": {**SLOW, "metric": first, "view": "value",
                                                                     "theme": "accent"}}, None)  # fmt: skip
        await dock.gesture(key, "didReceiveSettings", {"settings": {**SLOW, "view": "value"}}, None)

    # an instance: the D: drive instead of the system drive, and a sensor chosen by id
    await dock.gesture("disk-keypad", "didReceiveSettings", {"settings": {**SLOW, "view": "value", "instance": "D:\\"}},
                       None)  # fmt: skip
    await dock.gesture("sensors-keypad", "didReceiveSettings", {"settings": {**SLOW, "metric": SENSORS[2].id}}, None)

    # the property inspector asks what to offer
    await dock.send("sendToPlugin", "disk-knob", {"request": "describe"})
    describe = await dock.expect("sendToPropertyInspector", "disk-knob", lambda p: "describe" in p)
    assert describe["describe"]["action"] == "disk" and describe["describe"]["platform"] == "simulator"
    listed = await dock.expect("sendToPropertyInspector", "disk-knob", lambda p: "instances" in p)
    assert [i["id"] for i in listed["instances"]] == ["C:\\", "D:\\", "E:\\"] and listed["error"] is None

    for kind in ACTIONS:
        for controller in SIZES:
            await dock.send("willDisappear", f"{kind}-{controller.lower()}", {"settings": {}, "controller": controller})


async def run_plugin() -> tuple[FakeStreamDock, int, str]:
    dock = FakeStreamDock()
    env = {**os.environ, "SYSTEM_MONITOR_SIMULATOR": "1"}
    with tempfile.TemporaryFile() as output:
        async with serve(dock.handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            proc = subprocess.Popen(plugin_command(port), cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT)
            try:
                async with asyncio.timeout(30):
                    await dock.connected.wait()
                await steps(dock)
                assert proc.poll() is None, "the plugin stopped during the test"
                assert dock.ws is not None
                await dock.ws.close()
                code = await asyncio.to_thread(proc.wait, 10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=10)
                output.seek(0)
                printed = output.read().decode("utf-8", "replace")
                if proc.returncode != 0:
                    print(printed[-4000:], file=sys.stderr)
    return dock, code, printed


def test_the_plugin_end_to_end():
    dock, code, printed = asyncio.run(run_plugin())
    assert dock.register == {"event": "registerPlugin", "uuid": "e2e-uuid"}
    assert code == 0  # it left by itself when the WebSocket closed
    contexts = {f"{kind}-{controller.lower()}": SIZES[controller] for kind in ACTIONS for controller in SIZES}
    assert {context for context, _ in dock.sizes} == set(contexts)
    assert all(size == contexts[context] for context, size in dock.sizes)  # every picture at its exact size
    assert " - ERROR - " not in printed and "Traceback" not in printed, printed[-4000:]
    assert "plugin start" in printed and "WebSocket connected" in printed and "plugin stopped" in printed
