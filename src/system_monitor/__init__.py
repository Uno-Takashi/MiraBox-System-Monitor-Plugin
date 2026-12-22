"""System metrics for MiraBox Stream Dock: CPU, GPU, memory, disks, network, fans and temperatures, read without
administrator rights (fans and the CPU temperature on Windows through LibreHardwareMonitor, opt-in).

    from system_monitor import open_machine, snapshot, METRICS, read

    machine = open_machine()                  # this computer (or SYSTEM_MONITOR_SIMULATOR's scenario)
    s = snapshot(machine)                     # every source read twice, one second apart
    cpu = s.samples["cpu"]                    # CpuSample(usage=..., utility=..., clock_mhz=...)
    print(read(METRICS["cpu.usage"], cpu))    # Reading(number=33.0, text="33", unit="%", sub="4.71 GHz", ...)

Layers (each imports only the ones before it): `domain` (metrics, samples, formatting, warning levels; pure),
`application` (ports, the shared samplers, use cases), `adapters` (system/psutil, windows, macos, linux, nvidia,
lhm, simulator, render, streamdock, cli). This module and `library` wire them for library users; `main` wires
the MiraBox Stream Dock plugin. See docs/sources.md.
"""

from ._version import VERSION as __version__
from .application.ports import Machine, SensorOptions
from .domain.errors import MonitorError, NoAccess, NotAvailable, NotFound, SourceOffline, UnsafeRequest
from .domain.metrics import ACTION_METRICS, ACTIONS, METRICS, Metric, Options, Reading, read
from .library import SIMULATOR_ENV, SimulatorSetting, open_machine, snapshot

__all__ = [
    "ACTIONS",
    "ACTION_METRICS",
    "METRICS",
    "SIMULATOR_ENV",
    "Machine",
    "Metric",
    "MonitorError",
    "NoAccess",
    "NotAvailable",
    "NotFound",
    "Options",
    "Reading",
    "SensorOptions",
    "SimulatorSetting",
    "SourceOffline",
    "UnsafeRequest",
    "__version__",
    "open_machine",
    "read",
    "snapshot",
]
