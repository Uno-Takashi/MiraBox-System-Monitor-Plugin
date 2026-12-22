"""The Windows machine: psutil plus performance counters (PDH), NVML, DXGI, D3DKMT and the storage query.

Nothing here touches a DLL at import time: pdh, gdi32, dxgi and kernel32 are loaded on first use, and each module
takes a loader so the tests pass fake function tables on any system. Every part fails soft: a source that fails
gives None fields, never an error that would hide what psutil read.
"""

from __future__ import annotations

from ...application.ports import Machine, SensorFactory
from ..system import PsutilDisks, PsutilMemory, PsutilNetwork
from .cpu import WindowsCpu
from .disks import WindowsDriveStats
from .gpu import WindowsGpus
from .ifaces import Interfaces

SOURCES = {
    "cpu": "psutil + PDH % Processor Utility, % Processor Performance x Processor Frequency",
    "memory": "psutil",
    "gpu": "NVML (NVIDIA), DXGI/PDH/D3DKMT (others)",
    "disk": "psutil + PDH PhysicalDisk + IOCTL_STORAGE_QUERY_PROPERTY",
    "network": "psutil + GetIfTable2 (hardware adapters)",
    "sensors": "LibreHardwareMonitor (opt-in)",
}


def windows_machine(sensors: SensorFactory) -> Machine:
    return Machine(
        platform="windows",
        cpu=WindowsCpu(),
        memory=PsutilMemory(),
        disks=PsutilDisks("windows", drive_stats=WindowsDriveStats()),
        network=PsutilNetwork(hardware=Interfaces().hardware),
        gpus=WindowsGpus(),
        sensors=sensors,
        sources=dict(SOURCES),
    )


__all__ = ["SOURCES", "WindowsCpu", "WindowsDriveStats", "WindowsGpus", "windows_machine"]
