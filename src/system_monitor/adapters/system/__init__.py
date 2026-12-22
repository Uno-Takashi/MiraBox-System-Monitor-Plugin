"""psutil-based gateways shared by every platform: CPU usage, memory, volumes, network rates.

The platform packages (windows, macos, linux) add what psutil cannot read there (Task Manager's CPU utility and
the real clock on Windows, drive activity and temperatures, GPUs, sensors).
"""

from .cpu import PsutilCpu
from .disks import DriveStats, PsutilDisks, PsutilDriveStats
from .memory import PsutilMemory
from .network import PsutilNetwork, is_virtual_adapter

__all__ = [
    "DriveStats",
    "PsutilCpu",
    "PsutilDisks",
    "PsutilDriveStats",
    "PsutilMemory",
    "PsutilNetwork",
    "is_virtual_adapter",
]
