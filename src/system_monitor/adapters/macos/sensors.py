"""Fans and temperatures on macOS, from the SMC (see smc.py). Not tested on a Mac.

The CPU and GPU temperatures are the means of the chip's temperature keys, so there is one "CPU" and one "GPU"
sensor whatever the chip; each fan the SMC reports is "Fan 1", "Fan 2"... A sensor whose keys are missing is left
out (no fans on a MacBook Air); one whose keys are there but read nothing valid this time shows no value.
"""

from __future__ import annotations

from ...domain.errors import NotAvailable
from ...domain.samples import CPU_TEMPERATURE, FAN, GPU_TEMPERATURE, TEMPERATURE, SensorInfo, SensorSnapshot
from .smc import Smc

HARDWARE = "Apple SMC"
SOURCE = "SMC"
CPU_SENSOR = SensorInfo("smc:cpu", "CPU", TEMPERATURE, HARDWARE, CPU_TEMPERATURE)
GPU_SENSOR = SensorInfo("smc:gpu", "GPU", TEMPERATURE, HARDWARE, GPU_TEMPERATURE)


def fan_sensor(key: str) -> SensorInfo:
    """The sensor of a fan key: "F0Ac" is "Fan 1", id "smc:F0Ac"."""
    return SensorInfo(f"smc:{key}", f"Fan {int(key[1:-2]) + 1}", FAN, HARDWARE)


class SmcSensors:
    def __init__(self, smc: Smc | None = None):
        self._smc = smc or Smc()

    def read(self) -> SensorSnapshot:
        reading = self._smc.read()
        sensors: list[SensorInfo] = []
        values: dict[str, float | None] = {}
        if reading.keys.cpu:
            sensors.append(CPU_SENSOR)
            values[CPU_SENSOR.id] = reading.cpu
        if reading.keys.gpu:
            sensors.append(GPU_SENSOR)
            values[GPU_SENSOR.id] = reading.gpu
        for key in reading.keys.fans:
            sensor = fan_sensor(key)
            sensors.append(sensor)
            values[sensor.id] = reading.fans.get(key)
        if not sensors:
            raise NotAvailable("the SMC has no temperature or fan key this plugin knows")
        return SensorSnapshot(tuple(sensors), values, SOURCE)
