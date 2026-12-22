"""The composition root of the MiraBox Stream Dock plugin: wires the concrete adapters into the application.

Stream Dock starts the plugin as:

SystemMonitor.exe -port <port> -pluginUUID <uuid> -registerEvent <event> -info <json>

The machine is this computer's (Windows: psutil, performance counters, NVML, DXGI, D3DKMT, the storage query and,
when an action turns it on, LibreHardwareMonitor's local web server; macOS: psutil, IOKit and the SMC), or the
simulated one when SYSTEM_MONITOR_SIMULATOR names a scenario (see `library`); with a value that is neither a
scenario nor off, the plugin logs it and does not start.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping, Sequence
from time import sleep  # a name of this module: tests replace it here, not in the shared time module

from .adapters.streamdock.actions import action_factory
from .adapters.streamdock.runtime.logger import Logger
from .adapters.streamdock.runtime.plugin import Plugin
from .application.monitor import SamplerRegistry, start_thread
from .application.ports import Machine
from .library import SimulatorSetting, open_machine

TRACE_ENV = "SYSTEM_MONITOR_TRACE"  # "1": log every reading (a diagnostic; the smoke test checks real values with it)


def _trace(name: str, sample: object) -> None:
    Logger.info(f"reading {name}: {sample!r}")


def tracing(environ: Mapping[str, str] | None = None) -> bool:
    return (os.environ if environ is None else environ).get(TRACE_ENV, "").strip() == "1"


def build_plugin(
    port: int,
    plugin_uuid: str,
    register_event: str,
    machine: Machine | None = None,
    connect: bool = True,
    trace: bool = False,
) -> Plugin:
    """The plugin with everything wired: machine -> sampler registry -> metric actions -> runtime."""
    registry = SamplerRegistry(
        machine or open_machine(), run_in_background=start_thread, log=Logger, trace=_trace if trace else None
    )
    return Plugin(port, plugin_uuid, register_event, action_factory(registry), connect=connect)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="System Monitor plugin for MiraBox Stream Dock")
    parser.add_argument("-port", type=int, required=True, help="Stream Dock's WebSocket port")
    parser.add_argument("-pluginUUID", required=True, help="the plugin's id for this session")
    parser.add_argument("-registerEvent", required=True, help="the event that registers the plugin")
    parser.add_argument("-info", required=True, help="Stream Dock and device information (JSON)")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, startup_delay: float = 1.0) -> None:
    try:
        args = parse_args(argv)
    except SystemExit:
        Logger.error("not starting: Stream Dock's arguments are missing (-port, -pluginUUID, -registerEvent, -info)")
        raise
    Logger.info("plugin start")
    sleep(startup_delay)  # as the SDK does: give Stream Dock a moment before connecting
    try:
        plugin = build_plugin(args.port, args.pluginUUID, args.registerEvent, trace=tracing())
    except SimulatorSetting as e:
        Logger.error(f"not starting: {e}")
        raise SystemExit(2) from e
    plugin.stopped.wait()  # set by the runtime however the connection ends, even before this line runs
    Logger.info("plugin stopped")
