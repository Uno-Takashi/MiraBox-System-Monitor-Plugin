"""`system-monitor`: every metric the plugin can show, read once from this computer (or the simulator).

    system-monitor status                 # every metric with its value, or why it is missing
    system-monitor status --json          # the same as JSON
    system-monitor list                   # GPUs, volumes, network adapters and sensors (the ids the settings use)
    system-monitor status --lhm           # also read LibreHardwareMonitor's local web server (Windows)
    system-monitor --simulator status     # the simulated PC ("1"); --simulator busy / minimal for the others

Reads only. Exit 0 on success (even when some sources are missing), 2 for a usage error or a refused simulator
value, 1 for an unexpected failure. A composition root like `library`: it wires the machine and prints.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections.abc import Callable, Sequence
from typing import Any, TextIO

from ..._version import VERSION
from ...application.ports import Machine, SensorOptions
from ...application.use_cases import Snapshot, instances
from ...domain import values as v
from ...domain.errors import MonitorError
from ...domain.metrics import ACTION_METRICS, ACTIONS, METRICS, read, sensor_metric, sensor_reading
from ...domain.rates import MAX_GAP
from ...domain.safety import LHM_DEFAULT_PORT, lhm_port
from ...domain.samples import SensorSnapshot
from ...library import SCENARIOS, SimulatorSetting, open_machine, snapshot

COMMANDS = ("list", "status")


def _caption(error: BaseException) -> str:
    return error.caption if isinstance(error, MonitorError) else "ERROR"


def _status(error: BaseException) -> str:
    return "missing" if isinstance(error, MonitorError) else "error"


def _row(action: str, metric: str, name: str, value: Any, text: str, unit: str, sub: str, status: str,
         reason: str = "") -> dict[str, Any]:  # fmt: skip
    return {"action": action, "metric": metric, "name": name, "value": value, "text": text, "unit": unit,
            "sub": sub, "status": status, "reason": reason}  # fmt: skip


def status_rows(s: Snapshot) -> list[dict[str, Any]]:
    """One row per metric of every action (the sensors action: one per sensor)."""
    rows: list[dict[str, Any]] = []
    snapshot = s.samples.get("sensors")
    for action in ACTIONS:
        if action == "sensors":
            if isinstance(snapshot, SensorSnapshot):
                for sensor in snapshot.ordered():
                    m = sensor_metric(sensor)
                    r = sensor_reading(m, snapshot, sensor)
                    if r.number is None:  # listed without a value: N/A, like any other metric without one
                        rows.append(_row(action, m.id, sensor.name, None, v.NA, r.unit, r.sub, "missing", "NO SENSOR"))
                    else:
                        rows.append(_row(action, m.id, sensor.name, r.number, v.joined(r.text, r.unit), r.unit, r.sub,
                                         "ok"))  # fmt: skip
            else:
                e = s.errors.get("sensors", MonitorError("no sensor source"))
                rows.append(_row(action, "sensors", "Sensors", None, v.NA, "", str(e), _status(e), _caption(e)))
            continue
        for mid in ACTION_METRICS[action]:
            m = METRICS[mid]
            sample = s.samples.get(m.source)
            if sample is None:
                e = s.errors.get(m.source, MonitorError("not read"))
                rows.append(_row(action, mid, m.name, None, v.NA, "", str(e), _status(e), _caption(e)))
                continue
            if m.source == "sensors":
                r = sensor_reading(m, sample, sample.find(role=m.role))
            else:
                r = read(m, sample)
            if r.number is None:
                rows.append(_row(action, mid, m.name, None, v.NA, r.unit, r.sub, "missing", "NO SENSOR"))
            else:
                rows.append(_row(action, mid, m.name, r.number, v.joined(r.text, r.unit), r.unit, r.sub, "ok"))
    return rows


def list_choices(machine: Machine, sensors: SensorOptions) -> dict[str, Any]:
    out: dict[str, Any] = {"gpus": [], "volumes": [], "adapters": [], "sensors": [], "errors": {}}
    for key, action in (("gpus", "gpu"), ("volumes", "disk"), ("adapters", "network"), ("sensors", "sensors")):
        try:
            choices = instances(machine, action, sensors)
        except Exception as e:  # report it, list the rest
            out["errors"][action] = f"{_caption(e)}: {e}"
            continue
        if key == "adapters":
            choices = [c for c in choices if c.id]  # "" (all adapters) is not an adapter
        out[key] = [{"id": c.id, "name": c.name, **({"kind": c.kind} if key == "sensors" else {})} for c in choices]
    return out


def _print_status(data: dict[str, Any], out: TextIO) -> None:
    print(f"System Monitor {data['version']} on {data['platform']}", file=out)
    width = max(len(r["name"]) for r in data["metrics"])
    action = ""
    for r in data["metrics"]:
        if r["action"] != action:
            action = r["action"]
            print(f"\n{action.upper()}  ({data['sources'].get(action, '')})", file=out)
        detail = r["sub"] if r["status"] == "ok" else f"{r['reason']}: {r['sub']}" if r["sub"] else r["reason"]
        print(f"  {r['name']:<{width}}  {r['text']:>12}  {detail}".rstrip(), file=out)


def _print_list(data: dict[str, Any], out: TextIO) -> None:
    for key, title in (("gpus", "GPUs"), ("volumes", "Volumes"), ("adapters", "Network adapters"),
                       ("sensors", "Sensors")):  # fmt: skip
        print(f"{title}:", file=out)
        for item in data[key]:
            kind = f" [{item['kind']}]" if item.get("kind") else ""
            print(f"  {item['id']!s:<40} {item['name']}{kind}", file=out)
        if not data[key]:
            print("  (none)", file=out)
    for source, message in data["errors"].items():
        print(f"{source}: {message}", file=out)


def _expand_simulator(argv: list[str]) -> list[str]:
    """`--simulator` takes an optional scenario: "--simulator status" means scenario "1" and the status command."""
    out: list[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--simulator":
            following = argv[i + 1] if i + 1 < len(argv) else ""
            if following and following not in COMMANDS and not following.startswith("-"):
                out.append(f"--simulator={following}")
                i += 2
                continue
            out.append("--simulator=1")
        else:
            out.append(token)
        i += 1
    return out


MIN_INTERVAL = 0.1  # shorter: most CPUs have not moved a tick, usage and rates are noise
MAX_INTERVAL = (
    MAX_GAP - 5.0
)  # MAX_GAP minus a margin for the passes themselves (a stopped LibreHardwareMonitor costs ~2 s)


def interval(text: str) -> float:
    """`--interval`: the seconds between the two readings of every source, MIN_INTERVAL to MAX_INTERVAL. Each source
    is read again after the interval *and* the rest of both passes, and a gap longer than MAX_GAP restarts usage and
    rates (all N/A); a very short interval measures noise."""
    try:
        seconds = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of seconds: {text!r}") from None
    if not MIN_INTERVAL <= seconds <= MAX_INTERVAL:
        raise argparse.ArgumentTypeError(f"must be {MIN_INTERVAL:g} to {MAX_INTERVAL:g} seconds, not {text}")
    return seconds


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="system-monitor", description="CPU, GPU, memory, disk, network, fans and "
                                "temperatures of this computer, read once (read only).")  # fmt: skip
    p.add_argument("--version", action="version", version=f"system-monitor {VERSION}")
    p.add_argument(
        "--simulator",
        metavar="SCENARIO",
        default=None,
        help=f"use the simulated PC instead of this computer ({', '.join(SCENARIOS)}; default 1)",
    )
    sub = p.add_subparsers(dest="command", required=True)
    for name, text in (("list", "list GPUs, volumes, adapters and sensors"), ("status", "read every metric")):
        c = sub.add_parser(name, help=text)
        c.add_argument("--json", action="store_true", help="print JSON")
        c.add_argument("--lhm", action="store_true", help="read LibreHardwareMonitor's web server (Windows)")
        c.add_argument("--lhm-port", default=str(LHM_DEFAULT_PORT), help="its port (default 8085)")
        if name == "status":
            c.add_argument("--volume", default="", help="the volume to read (default: the system volume)")
            c.add_argument("--gpu", default="", help="the GPU to read (default: the first)")
            c.add_argument("--adapter", default="", help="the network adapter (default: all physical ones)")
            c.add_argument(
                "--interval",
                type=interval,
                default=1.0,
                help=f"seconds between the two readings ({MIN_INTERVAL:g} to {MAX_INTERVAL:g}; default 1)",
            )
    return p  # fmt: skip


def run(
    argv: Sequence[str] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    machine_factory: Callable[[str | None], Machine] | None = None,
) -> None:
    """Run the command line; exits with its status (SystemExit)."""
    if out is None:
        out = sys.stdout
        if hasattr(out, "reconfigure"):  # a console that cannot show a character must not end the command
            out.reconfigure(errors="replace")
    err = err or sys.stderr
    with contextlib.redirect_stderr(err):  # usage errors go where the caller asked for them
        args = parser().parse_args(_expand_simulator(list(sys.argv[1:] if argv is None else argv)))
    open_ = machine_factory or (lambda scenario: open_machine(scenario))
    try:
        machine = open_(args.simulator)
    except SimulatorSetting as e:
        print(f"system-monitor: {e}", file=err)
        raise SystemExit(2) from e
    sensors = SensorOptions(lhm=args.lhm, lhm_port=lhm_port(args.lhm_port))
    try:
        if args.command == "list":
            data = list_choices(machine, sensors)
            printer = _print_list
        else:
            s = snapshot(machine, sensors, args.interval, args.volume, args.gpu, args.adapter)
            data = {"version": VERSION, "platform": machine.platform, "sources": dict(machine.sources),
                    "metrics": status_rows(s)}  # fmt: skip
            printer = _print_status
    except Exception as e:  # pragma: no cover - a bug: say so briefly, exit 1
        print(f"system-monitor: {e!r}", file=err)
        raise SystemExit(1) from e
    if args.json:
        json.dump(data, out, indent=2)
        out.write("\n")
    else:
        printer(data, out)
    raise SystemExit(0)
