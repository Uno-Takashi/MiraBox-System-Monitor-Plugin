"""The Linux machine (the command line only: MiraBox Stream Dock has no Linux version): psutil for everything,
including the hwmon fans and temperatures, which Linux lets every user read, and NVML for NVIDIA GPUs."""

from __future__ import annotations

from typing import Any

from ..application.ports import Machine, SensorOptions
from ..domain.errors import NotAvailable
from ..domain.samples import CPU_TEMPERATURE, FAN, GPU_TEMPERATURE, TEMPERATURE, SensorInfo, SensorSnapshot
from .system import PsutilCpu, PsutilDisks, PsutilDriveStats, PsutilMemory, PsutilNetwork

SOURCES = {
    "cpu": "psutil",
    "memory": "psutil",
    "gpu": "NVML (NVIDIA)",
    "disk": "psutil",
    "network": "psutil",
    "sensors": "psutil (hwmon)",
}

# hwmon chips and labels that stand for the CPU and the GPU temperature, best first. k10temp reports Tdie only when
# Tctl carries an offset (Zen and Zen+ X models, Threadripper), and then Tdie is the real temperature.
_CPU = (("coretemp", "package id 0"), ("k10temp", "tdie"), ("k10temp", "tctl"), ("zenpower", "tdie"))
_GPU = (("amdgpu", "edge"), ("nouveau", ""), ("i915", ""))


class PsutilSensors:
    """psutil.sensors_temperatures() and sensors_fans() as one snapshot."""

    def __init__(self, ps: Any = None):
        if ps is None:
            import psutil as ps
        self._ps = ps

    def read(self) -> SensorSnapshot:
        temps = getattr(self._ps, "sensors_temperatures", lambda: {})() or {}
        fans = getattr(self._ps, "sensors_fans", lambda: {})() or {}
        sensors: list[SensorInfo] = []
        values: dict[str, float | None] = {}
        for chip, entries in fans.items():
            for i, entry in enumerate(entries):
                sid = f"{chip}/fan{i + 1}"
                sensors.append(SensorInfo(sid, entry.label or f"Fan {i + 1}", FAN, chip))
                values[sid] = float(entry.current)
        roles: dict[str, str] = {}
        for role, wanted in ((CPU_TEMPERATURE, _CPU), (GPU_TEMPERATURE, _GPU)):
            for chip, label in wanted:
                match = next(
                    (i for i, e in enumerate(temps.get(chip, [])) if not label or (e.label or "").lower() == label),
                    None,
                )
                if match is not None:
                    roles[f"{chip}/temp{match + 1}"] = role
                    break
        for chip, entries in temps.items():
            for i, entry in enumerate(entries):
                sid = f"{chip}/temp{i + 1}"
                sensors.append(SensorInfo(sid, entry.label or chip, TEMPERATURE, chip, roles.get(sid, "")))
                values[sid] = float(entry.current)
        if not sensors:
            raise NotAvailable("no hwmon fans or temperatures on this system")
        return SensorSnapshot(tuple(sensors), values, "psutil (hwmon)")


def _gpus() -> Any:
    from .nvidia.nvml import NvmlGpus

    return NvmlGpus()


def linux_machine() -> Machine:
    sensors = PsutilSensors()

    def sensor_source(options: SensorOptions) -> PsutilSensors:
        return sensors

    return Machine(
        platform="linux",
        cpu=PsutilCpu(use_freq=True),
        memory=PsutilMemory(),
        disks=PsutilDisks("linux", drive_stats=PsutilDriveStats()),
        network=PsutilNetwork(),
        gpus=_gpus(),
        sensors=sensor_source,
        sources=dict(SOURCES),
    )
