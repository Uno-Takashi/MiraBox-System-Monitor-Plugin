"""The macOS machine: psutil for CPU, memory, volumes and network; IOKit for the GPU; the SMC for temperatures and fans.

Not tested on a Mac: the IOKit and SMC readers follow Apple's headers and the open-source readers named in their
modules, and are unit-tested with fakes (tests/adapters/macos). Everything here only reads, without root; nothing
is loaded until the first reading.
"""

from __future__ import annotations

from ...application.ports import Machine, SensorGateway, SensorOptions
from ..system import PsutilCpu, PsutilDisks, PsutilDriveStats, PsutilMemory, PsutilNetwork
from .gpu import MacGpus
from .iokit import IOKit
from .sensors import SmcSensors
from .smc import Smc

SOURCES = {
    "cpu": "psutil (time-based usage of every logical CPU)",
    "memory": "psutil",
    "gpu": "IOKit: IOAccelerator PerformanceStatistics (usage); SMC (temperature)",
    "disk": "psutil (space; read and write rates; activity estimated from read and write time)",
    "network": "psutil",
    "sensors": "Apple SMC through IOKit (CPU and GPU temperatures, fans)",
}


def macos_machine(iokit: IOKit | None = None) -> Machine:
    io = iokit or IOKit()
    smc = Smc(io)
    sensors = SmcSensors(smc)

    def sensor_source(options: SensorOptions) -> SensorGateway:  # the SMC needs no option
        return sensors

    return Machine(
        platform="macos",
        cpu=PsutilCpu(use_freq=False),  # psutil reports a fixed nominal clock on Apple silicon
        memory=PsutilMemory(),
        disks=PsutilDisks("macos", drive_stats=PsutilDriveStats()),
        network=PsutilNetwork(),
        gpus=MacGpus(io, smc),
        sensors=sensor_source,
        sources=dict(SOURCES),
    )


__all__ = ["IOKit", "MacGpus", "Smc", "SmcSensors", "macos_machine"]
