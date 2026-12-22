"""NVIDIA GPUs through NVML: usage, memory, temperature, fan, power and clock. Reads only.

`pynvml` (nvidia-ml-py) is imported on first use, so importing this module needs neither the package nor a driver.
NVML is initialised once; the devices are listed then and kept. Every field is read on its own: a field the card
or driver does not support (an NVMLError) is None, the others still come back. An error that means the whole
device or driver is gone (a driver restart, "GPU is lost") gives SourceOffline, and the next read initialises
NVML again. One lock serialises every NVML call, because the samplers read from several threads.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ...domain.errors import NotAvailable, NotFound, SourceOffline
from ...domain.samples import GpuInfo, GpuSample

PREFIX = "nvml:"

# NVML return codes (nvml.h) that mean the device or the driver as a whole is unusable, not just one field.
_UNINITIALIZED = 1
_DRIVER_NOT_LOADED = 9
_GPU_IS_LOST = 15
_RESET_REQUIRED = 16
_LIB_RM_VERSION_MISMATCH = 18
LOST = frozenset({_UNINITIALIZED, _DRIVER_NOT_LOADED, _GPU_IS_LOST, _RESET_REQUIRED, _LIB_RM_VERSION_MISMATCH})

_TEMPERATURE_GPU = 0  # NVML_TEMPERATURE_GPU
_CLOCK_GRAPHICS = 0  # NVML_CLOCK_GRAPHICS


class _Lost(Exception):
    """A field read failed because the whole device is gone."""


def _text(value: Any) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


@dataclass(frozen=True)
class _Device:
    info: GpuInfo
    handle: Any


class NvmlGpus:
    """The NVIDIA GPUs NVML sees, ids "nvml:<uuid>" ("" = the first).

    `nvml`: the pynvml module (a fake in tests); imported lazily when None. When NVML cannot be loaded or sees no
    GPU, that answer is kept for `retry_seconds` before trying again (cheap on PCs without NVIDIA).
    """

    retry_seconds = 60.0

    def __init__(self, nvml: Any = None, clock: Callable[[], float] = time.monotonic):
        self._nvml = nvml
        self._clock = clock
        self._lock = threading.Lock()
        self._initialized = False
        self._devices: list[_Device] | None = None
        self._was_online = False  # NVML answered once: a later failure is "offline", not "no GPU"
        self._failed: tuple[float, str] | None = None

    # --- loading ---
    def _module(self) -> Any:
        if self._nvml is None:
            try:
                import pynvml
            except ImportError as e:  # nvidia-ml-py is not installed (macOS builds)
                raise NotAvailable(f"NVML is not installed: {e}") from e
            self._nvml = pynvml
        return self._nvml

    def _shutdown(self, nvml: Any) -> None:
        self._devices = None
        if self._initialized:
            self._initialized = False
            try:
                nvml.nvmlShutdown()
            except nvml.NVMLError:
                pass

    def _fail(self, message: str) -> NotAvailable | SourceOffline:
        if self._was_online:
            return SourceOffline(message)
        self._failed = (self._clock(), message)
        return NotAvailable(message)

    def _ensure(self) -> list[_Device]:
        """The devices, initialising NVML first if needed. Call with the lock held."""
        if self._devices is not None:
            return self._devices
        if self._failed is not None and not self._was_online:
            since, message = self._failed
            if self._clock() - since < self.retry_seconds:
                raise NotAvailable(message)
        nvml = self._module()
        try:
            nvml.nvmlInit()
            self._initialized = True
            devices = []
            for index in range(nvml.nvmlDeviceGetCount()):
                handle = nvml.nvmlDeviceGetHandleByIndex(index)
                uuid = _text(nvml.nvmlDeviceGetUUID(handle))
                name = _text(nvml.nvmlDeviceGetName(handle))
                devices.append(_Device(GpuInfo(PREFIX + uuid, name), handle))
        except nvml.NVMLError as e:
            self._shutdown(nvml)
            raise self._fail(f"NVML: {e}") from e
        if not devices:
            self._shutdown(nvml)
            raise self._fail("NVML sees no NVIDIA GPU")
        self._devices, self._was_online, self._failed = devices, True, None
        return devices

    # --- the gateway ---
    def gpus(self) -> list[GpuInfo]:
        """The NVIDIA GPUs, or none when NVML is not there or not answering."""
        with self._lock:
            try:
                return [d.info for d in self._ensure()]
            except (NotAvailable, SourceOffline):
                return []

    def read(self, gpu_id: str) -> GpuSample:
        with self._lock:
            devices = self._ensure()
            device = self._find(devices, gpu_id)
            nvml = self._module()
            try:
                return self._sample(nvml, device)
            except _Lost as e:
                self._shutdown(nvml)
                raise SourceOffline(f"NVML: {e.__cause__}") from e.__cause__

    @staticmethod
    def _find(devices: list[_Device], gpu_id: str) -> _Device:
        if not gpu_id:
            return devices[0]
        for device in devices:
            if device.info.id == gpu_id:
                return device
        raise NotFound(f"GPU {gpu_id} is not there")

    def _sample(self, nvml: Any, device: _Device) -> GpuSample:
        h = device.handle

        def field(read: Callable[[], Any]) -> Any:
            try:
                return read()
            except nvml.NVMLError as e:
                if getattr(e, "value", None) in LOST:
                    raise _Lost() from e
                return None

        utilization = field(lambda: nvml.nvmlDeviceGetUtilizationRates(h))
        memory = field(lambda: nvml.nvmlDeviceGetMemoryInfo(h))
        temperature = field(lambda: nvml.nvmlDeviceGetTemperature(h, _TEMPERATURE_GPU))
        fan = field(lambda: nvml.nvmlDeviceGetFanSpeed(h))
        power = field(lambda: nvml.nvmlDeviceGetPowerUsage(h))
        limit = field(lambda: nvml.nvmlDeviceGetEnforcedPowerLimit(h))
        clock = field(lambda: nvml.nvmlDeviceGetClockInfo(h, _CLOCK_GRAPHICS))
        return GpuSample(
            gpu=device.info,
            usage=None if utilization is None else float(utilization.gpu),
            memory_used=None if memory is None else int(memory.used),
            memory_total=None if memory is None else int(memory.total),
            temperature=None if temperature is None else float(temperature),
            fan_percent=None if fan is None else float(fan),
            power_w=None if power is None else power / 1000.0,
            power_limit_w=None if limit is None else limit / 1000.0,
            clock_mhz=None if clock is None else float(clock),
        )
