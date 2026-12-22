"""End-to-end smoke test of the packaged plugin binary against a fake MiraBox Stream Dock.

    uv run python scripts/exe_smoke.py [path/to/SystemMonitor.exe] [--simulator-only]
    (SystemMonitor on macOS; any binary or `python main.py`-like command works on Linux too)

The fake Stream Dock is a WebSocket server on 127.0.0.1. The binary is started the way Stream Dock starts it
(-port -pluginUUID -registerEvent -info), and must register, then:

1. Simulated PC (SYSTEM_MONITOR_SIMULATOR=1): every action (cpu, gpu, memory, disk, network, sensors) appears on a
   key and on a knob and gets a PNG of the right size (144x144 on a key, 176x112 on a knob's control bar); a key
   press (keyUp), a knob turn both ways (dialRotate), a knob press (dialUp) and new settings (didReceiveSettings)
   each bring a new picture; when the WebSocket closes, the plugin exits by itself with code 0.
2. The real PC, read only (SYSTEM_MONITOR_SIMULATOR=0): every action appears on a key and gets a picture, a value
   or "N/A" (a CI runner has no GPU and no sensors). This loads the platform adapters inside the frozen binary.
   Two busy loops load the CPU for a few seconds, and the readings the plugin logs (SYSTEM_MONITOR_TRACE=1) must
   show a usage of at least 1 % with a core at least 25 % busy. Nothing is pressed; the plugin only reads.
   --simulator-only skips this part.

After each part, the new lines of logs/plugin.log next to the binary must exist and must not show a module that
PyInstaller left out. Needs no hardware and no Stream Dock. Exit 0 when everything passed, 1 otherwise, 2 when the
binary is missing.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from websockets.asyncio.server import ServerConnection, serve

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "com.unotakashi.systemmonitor."
ACTIONS = ("cpu", "gpu", "memory", "disk", "network", "sensors")
SIZES = {"Keypad": (144, 144), "Knob": (176, 112)}
PLUGIN_UUID = "smoke-plugin-uuid"
REGISTER_EVENT = "registerPlugin"
DATA_URL = "data:image/png;base64,"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
TIMEOUT = 20.0  # seconds for one picture (a one-file binary unpacks itself first; CI runners are slow)
MISSING_MODULE = re.compile(r"No module named|ModuleNotFoundError")


class SmokeFailure(Exception):
    """The binary did not behave as MiraBox Stream Dock expects."""


def png_size(data: bytes) -> tuple[int, int]:
    """The width and height in a PNG's IHDR chunk."""
    if data[:8] != PNG_SIGNATURE or data[12:16] != b"IHDR":
        raise SmokeFailure("the picture is not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def picture_size(message: dict) -> tuple[int, int]:
    """The size of the PNG data URL a setImage message carries."""
    image = (message.get("payload") or {}).get("image", "")
    if not isinstance(image, str) or not image.startswith(DATA_URL):
        raise SmokeFailure(f"setImage without a PNG data URL: {str(image)[:60]!r}")
    return png_size(base64.b64decode(image[len(DATA_URL) :]))


def info(version: str) -> str:
    """The -info argument, shaped like Stream Dock's."""
    system = "windows" if sys.platform == "win32" else "mac"
    return json.dumps(
        {
            "application": {"font": "", "language": "en", "platform": system, "platformVersion": "", "version": "3"},
            "plugin": {"uuid": PREFIX.rstrip("."), "version": version},
            "devicePixelRatio": 1,
            "devices": [{"id": "smoke-device", "name": "N4 Pro", "size": {"columns": 5, "rows": 3}, "type": 0}],
        }
    )


class FakeStreamDock:
    """The WebSocket server side of MiraBox Stream Dock, for one plugin process."""

    def __init__(self) -> None:
        self.received: asyncio.Queue[dict] = asyncio.Queue()
        self.connected = asyncio.Event()
        self.closed = asyncio.Event()
        self.ws: ServerConnection | None = None
        self.register: dict | None = None

    async def handler(self, ws: ServerConnection) -> None:
        if self.ws is not None:
            await ws.close(1008, "one plugin only")
            return
        self.ws = ws
        try:
            self.register = json.loads(await ws.recv())
            self.connected.set()
            async for message in ws:
                await self.received.put(json.loads(message))
        finally:
            self.closed.set()

    async def send(self, event: str, action: str, context: str, payload: dict) -> None:
        assert self.ws is not None
        message = {"event": event, "action": PREFIX + action, "context": context, "device": "smoke-device"}
        await self.ws.send(json.dumps({**message, "payload": payload}))

    def drain(self) -> None:
        """Forget what came before, so the next picture is one sent after the next event."""
        while not self.received.empty():
            self.received.get_nowait()

    async def picture(self, context: str, controller: str, why: str) -> None:
        """Wait for a setImage of `context` and check its size."""
        try:
            async with asyncio.timeout(TIMEOUT):
                while True:
                    message = await self.received.get()
                    if message.get("event") == "setImage" and message.get("context") == context:
                        break
        except TimeoutError:
            raise SmokeFailure(f"{context}: no picture within {TIMEOUT:.0f} s after {why}") from None
        size = picture_size(message)
        if size != SIZES[controller]:
            raise SmokeFailure(f"{context}: a {size[0]}x{size[1]} picture after {why}, expected {SIZES[controller]}")


def appear_payload(controller: str, column: int) -> dict:
    coordinates = {"column": column, "row": 0}
    return {"settings": {}, "controller": controller, "coordinates": coordinates, "state": 0, "isInMultiAction": False}


async def simulated_steps(dock: FakeStreamDock) -> None:
    for column, action in enumerate(ACTIONS):
        for controller in SIZES:
            context = f"{action}-{controller.lower()}"
            await dock.send("willAppear", action, context, appear_payload(controller, column))
            await dock.picture(context, controller, "willAppear")
    for column, action in enumerate(ACTIONS):
        key, knob = f"{action}-keypad", f"{action}-knob"
        steps = [
            ("keyUp", key, "Keypad", {"settings": {}, "coordinates": {"column": column, "row": 0}, "state": 0}),
            ("dialRotate", knob, "Knob", {"settings": {}, "ticks": 1, "pressed": False}),
            ("dialRotate", knob, "Knob", {"settings": {}, "ticks": -1, "pressed": False}),
            ("dialUp", knob, "Knob", {"settings": {}, "controller": "Knob"}),
            ("didReceiveSettings", key, "Keypad", {"settings": {}, "coordinates": {"column": column, "row": 0}}),
            ("didReceiveSettings", knob, "Knob", {"settings": {}, "controller": "Knob"}),
        ]
        for event, context, controller, payload in steps:
            dock.drain()
            await dock.send(event, action, context, payload)
            await dock.picture(context, controller, event)
    for action in ACTIONS:
        for controller in SIZES:
            context = f"{action}-{controller.lower()}"
            await dock.send("willDisappear", action, context, {"settings": {}, "controller": controller})


LOAD_SECONDS = 4.0  # the CPU key reads every second: three or four readings under load
LOAD = "import time\nend = time.monotonic() + 30\nwhile time.monotonic() < end: pass\n"  # ends by itself too
CPU_READING = re.compile(r"reading cpu\|: CpuSample\(usage=([^,]+), utility=([^,]+), core_max=([^,]+),")


async def real_steps(dock: FakeStreamDock) -> None:
    """Read only: every action appears on a key, while two busy loops load the CPU for a few seconds (the CPU
    readings must show it: see cpu_readings_are_plausible). Nothing is pressed or turned."""
    load = [subprocess.Popen([sys.executable, "-c", LOAD]) for _ in range(2)]
    try:
        for column, action in enumerate(ACTIONS):
            context = f"{action}-keypad"
            await dock.send("willAppear", action, context, appear_payload("Keypad", column))
            await dock.picture(context, "Keypad", "willAppear (real PC)")
        await asyncio.sleep(LOAD_SECONDS)
    finally:
        for proc in load:
            proc.kill()
            proc.wait(timeout=10)


def cpu_readings_are_plausible(written: str) -> None:
    """The traced CPU readings (SYSTEM_MONITOR_TRACE=1) under the load: at least one with usage and a busy core.
    A plugin that compared CPU times per calling thread read about 0 % on Windows; that must fail here."""
    readings = []
    for usage, _, core_max in CPU_READING.findall(written):
        if usage != "None":
            readings.append((float(usage), float(core_max)))
    if not any(usage >= 1.0 and core >= 25.0 for usage, core in readings):
        raise SmokeFailure(f"no plausible CPU reading under load (usage %, busiest core %): {readings or 'none'}")


def _read_from(path: Path, offset: int) -> str:
    with path.open("rb") as f:
        f.seek(offset)
        return f.read().decode("utf-8", "replace")


def log_tail(log: Path, offset: int) -> str:
    """What was written to `log` since it was `offset` bytes long. When the log rotated meanwhile (it is shorter now:
    the plugin's handler renamed it to plugin.log.1 at 1 MB), the rest of the rotated file and the whole new one."""
    if not log.is_file():
        return ""
    if log.stat().st_size >= offset:
        return _read_from(log, offset)
    rotated = log.with_name(log.name + ".1")
    before = _read_from(rotated, offset) if rotated.is_file() else ""
    return before + _read_from(log, 0)


async def run_plugin(
    command: Callable[[int], list[str]],
    cwd: Path,
    log: Path,
    simulator: str,
    steps: Callable[[FakeStreamDock], Awaitable[None]],
    check: Callable[[str], None] | None = None,
) -> None:
    dock = FakeStreamDock()
    offset = log.stat().st_size if log.is_file() else 0
    env = {**os.environ, "SYSTEM_MONITOR_SIMULATOR": simulator, "SYSTEM_MONITOR_TRACE": "1" if check else "0"}
    with tempfile.TemporaryFile() as output:
        async with serve(dock.handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            proc = subprocess.Popen(command(port), cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT)
            try:
                try:
                    async with asyncio.timeout(60):
                        await dock.connected.wait()
                except TimeoutError:
                    raise SmokeFailure(f"the plugin did not connect within 60 s (exit code {proc.poll()})") from None
                want = {"event": REGISTER_EVENT, "uuid": PLUGIN_UUID}
                if dock.register is None or any(dock.register.get(k) != v for k, v in want.items()):
                    raise SmokeFailure(f"the plugin registered with {dock.register}, expected {want}")
                await steps(dock)
                if proc.poll() is not None:
                    raise SmokeFailure(f"the plugin stopped during the test (exit code {proc.returncode})")
                if dock.ws is not None:
                    await dock.ws.close()
                try:
                    code = await asyncio.to_thread(proc.wait, 15)
                except subprocess.TimeoutExpired:
                    raise SmokeFailure("the plugin did not exit within 15 s after the WebSocket closed") from None
                if code != 0:
                    raise SmokeFailure(f"the plugin exited with code {code} after the WebSocket closed")
            except BaseException:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=10)
                output.seek(0)
                printed = output.read().decode("utf-8", "replace").strip()
                if printed:
                    print(f"--- the plugin's output ---\n{printed[-4000:]}", file=sys.stderr)
                tail = log_tail(log, offset).strip()
                if tail:
                    print(f"--- the new lines of {log} ---\n{tail[-4000:]}", file=sys.stderr)
                raise
    written = log_tail(log, offset)
    if not log.is_file():
        raise SmokeFailure(f"{log} was not written (the plugin logs next to its binary)")
    for line in written.splitlines():
        if MISSING_MODULE.search(line):
            raise SmokeFailure(f"{log}: a module is missing from the binary: {line.strip()}")
    if check is not None:
        check(written)


def version() -> str:
    text = (ROOT / "src" / "system_monitor" / "_version.py").read_text(encoding="utf-8")
    match = re.search(r'^(?:__version__|VERSION)\s*=\s*"([^"]+)"', text, re.M)
    return match.group(1) if match else "0.0.0"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    name = "SystemMonitor.exe" if sys.platform == "win32" else "SystemMonitor"
    ap.add_argument("binary", nargs="?", type=Path, default=ROOT / "dist" / name, help=f"default: dist/{name}")
    ap.add_argument("--simulator-only", action="store_true", help="skip the read-only run on the real PC")
    args = ap.parse_args(argv)
    exe = args.binary.resolve()
    if not exe.is_file():
        print(f"{exe} not found: build it first (uv run pyinstaller --noconfirm main.spec)", file=sys.stderr)
        return 2
    log = exe.parent / "logs" / "plugin.log"
    arguments = ["-pluginUUID", PLUGIN_UUID, "-registerEvent", REGISTER_EVENT, "-info", info(version())]

    def command(port: int) -> list[str]:
        return [str(exe), "-port", str(port), *arguments]

    parts: list[tuple[str, str, Callable, Callable | None]] = [
        ("simulated PC: every action on a key and a knob, presses, turns, settings, exit", "1", simulated_steps, None)
    ]
    if not args.simulator_only:
        title = "real PC, read only: every action on a key, CPU readings plausible under load"
        parts.append((title, "0", real_steps, cpu_readings_are_plausible))
    for title, simulator, steps, check in parts:
        try:
            asyncio.run(run_plugin(command, exe.parent, log, simulator, steps, check))
        except SmokeFailure as e:
            print(f"FAIL {title}: {e}", file=sys.stderr)
            return 1
        print(f"ok   {title}")
    print("plugin binary smoke test: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
