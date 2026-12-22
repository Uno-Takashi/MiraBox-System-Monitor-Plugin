"""The library facade: `open_machine()` wired to this computer (or the simulator), and `snapshot()`.

This is a composition root for library users and the command line: it picks the platform's gateways (Windows,
macOS, Linux) or the simulated computer when the SYSTEM_MONITOR_SIMULATOR environment variable names a scenario.
The platform packages are imported lazily, so each system loads only its own native bindings.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from time import sleep  # a name of this module: tests replace it here, not in the shared time module

from .application.ports import Machine, SensorOptions
from .application.use_cases import Snapshot, read_all

# "1" = a PC like the developer's, "busy" = the same working hard, "minimal" = no GPU and no sensors (see
# adapters.simulator). Unset, "", "0", "false", "no" or "off" mean this computer; anything else is refused (a typo
# must not silently read, or be mistaken for, the real system).
SIMULATOR_ENV = "SYSTEM_MONITOR_SIMULATOR"
SCENARIOS = ("1", "busy", "minimal")
REAL = ("", "0", "false", "no", "off")


class SimulatorSetting(ValueError):
    """SYSTEM_MONITOR_SIMULATOR names no scenario and does not say "off"."""


def scenario(environ: Mapping[str, str] | None = None) -> str:
    """The simulator scenario asked for, or "" for this computer. Raises SimulatorSetting for anything else."""
    value = (os.environ if environ is None else environ).get(SIMULATOR_ENV, "").strip().lower()
    if value in REAL:
        return ""
    if value not in SCENARIOS:
        raise SimulatorSetting(
            f"{SIMULATOR_ENV}={value!r} is neither a simulator scenario ({', '.join(SCENARIOS)}) "
            f"nor off ({', '.join(REAL[1:])})"
        )
    return value


def platform_name(platform: str | None = None) -> str:
    p = platform or sys.platform
    return "windows" if p == "win32" else "macos" if p == "darwin" else "linux"


def system_machine(platform: str | None = None, environ: Mapping[str, str] | None = None) -> Machine:
    """This computer's gateways."""
    name = platform_name(platform)
    if name == "windows":
        from .adapters.lhm import LhmFactory
        from .adapters.windows import windows_machine

        return windows_machine(LhmFactory(environ))
    if name == "macos":
        from .adapters.macos import macos_machine

        return macos_machine()
    from .adapters.linux import linux_machine

    return linux_machine()


def open_machine(
    simulator: str | None = None, environ: Mapping[str, str] | None = None, platform: str | None = None
) -> Machine:
    """This computer, or the simulated one: `simulator` names a scenario, else SYSTEM_MONITOR_SIMULATOR decides
    (SimulatorSetting for a value that is neither a scenario nor off)."""
    chosen = simulator if simulator is not None else scenario(environ)
    if chosen:
        if chosen not in SCENARIOS:
            raise SimulatorSetting(f"unknown simulator scenario {chosen!r}; use one of {', '.join(SCENARIOS)}")
        from .adapters.simulator import simulated_machine

        return simulated_machine(chosen)
    return system_machine(platform, environ)


def snapshot(
    machine: Machine | None = None,
    sensors: SensorOptions | None = None,
    interval: float = 1.0,
    volume: str = "",
    gpu: str = "",
    adapter: str = "",
) -> Snapshot:
    """Every source read twice, `interval` seconds apart (so usage and rates cover that interval)."""
    m = machine or open_machine()
    return read_all(m, sensors or SensorOptions(), sleep, interval, volume, gpu, adapter)
