"""Smoke test of the built command line: the simulator, the JSON it prints, its exit codes, and a real read.

    uv run python scripts/cli_smoke.py [path/to/system-monitor[.exe]]

1. `--version`, and the simulated PCs (SYSTEM_MONITOR_SIMULATOR=1, `--simulator`, `--simulator busy`,
   `--simulator minimal`): `list --json` and `status --json` exit 0 and print the documented shape.
2. Refusals: an unknown simulator value (flag or environment) and an unknown command exit 2.
3. The real computer, read only: `list --json`, `status --json` and `status --json --lhm` (against a closed local
   port, so a LibreHardwareMonitor on this computer is never asked) exit 0, even on a CI runner without a GPU or
   sensors. This loads the platform adapters inside the frozen binary: a module PyInstaller left out shows up as
   an error naming it, and fails the test.

Needs no hardware. Exit 0 when everything passed, 1 otherwise, 2 when the binary is missing.
"""

from __future__ import annotations

import json
import numbers
import os
import re
import socket
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "system-monitor.exe" if sys.platform == "win32" else "system-monitor"
ACTIONS = {"cpu", "gpu", "memory", "disk", "network", "sensors"}
STATUSES = {"ok", "missing", "error"}
METRIC_KEYS = {"action", "metric", "name", "value", "text", "unit", "sub", "status", "reason"}
LIST_KEYS = {"gpus", "volumes", "adapters", "sensors", "errors"}
PLATFORM = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
MISSING_MODULE = re.compile(r"No module named|ModuleNotFoundError")


class ShapeError(Exception):
    """The output does not have the documented shape."""


def expect(condition: object, why: str) -> None:
    if not condition:
        raise ShapeError(why)


def is_number(value: object) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, bool)


def check_status(data: object, version: str, real: bool) -> None:
    """`status --json`: {"version", "platform", "sources", "metrics": [...]}."""
    expect(isinstance(data, dict), "status: not a JSON object")
    assert isinstance(data, dict)
    expect(data.get("version") == version, f"status: version {data.get('version')!r}, expected {version!r}")
    expect(isinstance(data.get("platform"), str) and data["platform"], "status: no platform")
    if real:
        expect(data["platform"] == PLATFORM, f"status: platform {data['platform']!r}, expected {PLATFORM!r}")
    sources = data.get("sources")
    expect(isinstance(sources, dict) and sources, "status: no sources")
    expect(all(isinstance(k, str) and isinstance(v, str) for k, v in sources.items()), "status: sources not text")
    metrics = data.get("metrics")
    expect(isinstance(metrics, list) and metrics, "status: no metrics")
    for m in metrics:
        expect(isinstance(m, dict) and METRIC_KEYS <= set(m), f"status: a metric without {METRIC_KEYS}: {m}")
        expect(m["action"] in ACTIONS, f"status: unknown action {m['action']!r}")
        expect(m["status"] in STATUSES, f"status: unknown status {m['status']!r}")
        expect(m["value"] is None or is_number(m["value"]), f"status: value {m['value']!r} is not a number or null")
        expect(isinstance(m["text"], str), f"status: text {m['text']!r} is not a string")
        reason = m.get("reason") or ""
        expect(not MISSING_MODULE.search(str(reason)), f"status: a module is missing from the binary: {reason}")
    expect({m["action"] for m in metrics} == ACTIONS, f"status: metrics for {sorted({m['action'] for m in metrics})}")
    expect(any(m["status"] == "ok" and is_number(m["value"]) for m in metrics), "status: not one metric read")


def check_list(data: object, simulated_pc: bool = False, minimal: bool = False) -> None:
    """`list --json`: {"gpus", "volumes", "adapters", "sensors", "errors"}."""
    expect(isinstance(data, dict) and LIST_KEYS <= set(data), f"list: not an object with {sorted(LIST_KEYS)}")
    assert isinstance(data, dict)
    for key in ("gpus", "volumes", "adapters", "sensors"):
        expect(isinstance(data[key], list), f"list: {key} is not a list")
        expect(all(isinstance(item, dict) and "id" in item for item in data[key]), f"list: {key} without ids")
    expect(all({"id", "name"} <= set(g) for g in data["gpus"]), "list: a GPU without id and name")
    expect(all({"id", "name", "kind"} <= set(s) for s in data["sensors"]), "list: a sensor without id, name, kind")
    expect(isinstance(data["errors"], dict), "list: errors is not an object")
    for source, message in data["errors"].items():
        expect(not MISSING_MODULE.search(str(message)), f"list: a module is missing from the binary: {source}")
    if simulated_pc:
        expect(data["gpus"] and data["volumes"] and data["adapters"], "list: the simulated PC lacks GPUs or drives")
    if minimal:
        expect(data["gpus"] == [] and data["sensors"] == [], "list: the minimal simulated PC has GPUs or sensors")


def minimal_list(data: object) -> None:
    check_list(data, minimal=True)


def closed_port() -> int:
    """A local port nothing listens on (bound and released at once)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def version() -> str:
    text = (ROOT / "src" / "system_monitor" / "_version.py").read_text(encoding="utf-8")
    match = re.search(r'^(?:__version__|VERSION)\s*=\s*"([^"]+)"', text, re.M)
    return match.group(1) if match else "?"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    exe = (Path(argv[0]) if argv else ROOT / "dist" / NAME).resolve()
    if not exe.is_file():
        print(f"{exe} not found: build it first (uv run pyinstaller --noconfirm cli.spec)", file=sys.stderr)
        return 2
    real_env = {k: v for k, v in os.environ.items() if k != "SYSTEM_MONITOR_SIMULATOR"}
    v = version()

    def run(*args: str, simulator: str | None = None) -> subprocess.CompletedProcess:
        env = real_env if simulator is None else {**real_env, "SYSTEM_MONITOR_SIMULATOR": simulator}
        command = [str(exe), *args]  # the system's encoding on both sides; an odd byte must not stop the check
        return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=180, env=env)

    def output(check: Callable[[object], None]) -> Callable[[subprocess.CompletedProcess], None]:
        return lambda result: check(json.loads(result.stdout))

    def version_printed(result: subprocess.CompletedProcess) -> None:
        expect(v in result.stdout + result.stderr, f"--version: {v} not printed")

    simulated_status = output(lambda d: check_status(d, v, real=False))
    real_status = output(lambda d: check_status(d, v, real=True))
    port = str(closed_port())
    checks: list[tuple[str, tuple[str, ...], str | None, int, Callable | None]] = [
        ("version", ("--version",), None, 0, version_printed),
        ("simulated list", ("list", "--json"), "1", 0, output(lambda d: check_list(d, simulated_pc=True))),
        ("simulated status", ("status", "--json"), "1", 0, simulated_status),
        ("--simulator status", ("--simulator", "status", "--json"), None, 0, simulated_status),
        ("--simulator busy", ("--simulator", "busy", "status", "--json"), None, 0, simulated_status),
        ("--simulator minimal", ("--simulator", "minimal", "list", "--json"), None, 0, output(minimal_list)),
        ("refused simulator flag", ("--simulator", "no-such-pc", "status"), None, 2, None),
        ("refused simulator variable", ("status",), "no-such-pc", 2, None),
        ("unknown command", ("no-such-command",), None, 2, None),
        ("real list (read only)", ("list", "--json"), None, 0, output(check_list)),
        ("real status (read only)", ("status", "--json"), None, 0, real_status),
        ("real status --lhm (closed port)", ("status", "--json", "--lhm", "--lhm-port", port), None, 0, real_status),
    ]
    failed = False
    for name, args, simulator, want, check in checks:
        result = run(*args, simulator=simulator)
        problem = "" if result.returncode == want else f"exit {result.returncode}, expected {want}"
        if not problem and check is not None:
            try:
                check(result)
            except (ShapeError, json.JSONDecodeError) as e:
                problem = str(e)
        failed |= bool(problem)
        print(f"{'ok  ' if not problem else 'FAIL'} {name}: {problem or result.stdout.strip()[:70]!r}")
        if problem:
            print(
                f"  stdout: {result.stdout.strip()[:2000]}\n  stderr: {result.stderr.strip()[:2000]}", file=sys.stderr
            )
    if failed:
        return 1
    print("command line smoke test: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
