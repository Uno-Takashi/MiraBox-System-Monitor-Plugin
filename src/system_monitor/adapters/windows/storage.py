"""A physical drive's model and temperature through `IOCTL_STORAGE_QUERY_PROPERTY`. Reads only.

`\\\\.\\PhysicalDriveN` is opened with access 0 (no read or write rights: enough for property queries, and it needs
no administrator), then queried for `StorageDeviceProperty` (the product id) and `StorageDeviceTemperatureProperty`
(the drive's temperature sensors). A query takes about 28 ms, so a drive's answer is kept for `cache_seconds`.
Drives behind some USB bridges or RAID controllers do not answer: their temperature is None. kernel32 is loaded on
first use, never at import time; tests pass a fake function table.
"""

from __future__ import annotations

import ctypes
import struct
import threading
import time
from collections.abc import Callable
from ctypes import POINTER, Structure, byref, c_int, c_ubyte, c_uint32, c_void_p, c_wchar_p, sizeof
from dataclasses import dataclass
from typing import Any

IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
STORAGE_DEVICE_PROPERTY = 0
STORAGE_DEVICE_TEMPERATURE_PROPERTY = 52
PROPERTY_STANDARD_QUERY = 0
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = c_void_p(-1).value

_PRODUCT_ID_OFFSET = 16  # in STORAGE_DEVICE_DESCRIPTOR
_TEMPERATURE_HEADER = 24  # STORAGE_TEMPERATURE_DATA_DESCRIPTOR up to TemperatureInfo[0]
_TEMPERATURE_INFO = 16  # sizeof(STORAGE_TEMPERATURE_INFO); Temperature is a signed short at +2


class STORAGE_PROPERTY_QUERY(Structure):
    _fields_ = [("PropertyId", c_int), ("QueryType", c_int), ("AdditionalParameters", c_ubyte * 1)]


def load_kernel32() -> Any:  # pragma: no cover - Windows only (tests/adapters/windows/test_windows_live.py)
    lib = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    lib.CreateFileW.argtypes = [c_wchar_p, c_uint32, c_uint32, c_void_p, c_uint32, c_uint32, c_void_p]
    lib.CreateFileW.restype = c_void_p
    lib.DeviceIoControl.argtypes = [
        c_void_p,
        c_uint32,
        c_void_p,
        c_uint32,
        c_void_p,
        c_uint32,
        POINTER(c_uint32),
        c_void_p,
    ]
    lib.DeviceIoControl.restype = c_int
    lib.CloseHandle.argtypes = [c_void_p]
    lib.CloseHandle.restype = c_int
    return lib


@dataclass(frozen=True)
class DriveInfo:
    product: str = ""  # the model ("Micron_3500_MTFDKBA2T0TGD"), "" when unknown
    temperature: float | None = None  # degC
    warning: float | None = None  # the drive's own warning and critical temperatures, when it reports them
    critical: float | None = None


def _plausible(value: int) -> bool:
    return -60 < value < 200


def parse_product(data: bytes) -> str:
    """The product id of a STORAGE_DEVICE_DESCRIPTOR (an ASCII string at ProductIdOffset; 0 = none)."""
    if len(data) < _PRODUCT_ID_OFFSET + 4:
        return ""
    (offset,) = struct.unpack_from("<I", data, _PRODUCT_ID_OFFSET)
    if not offset or offset >= len(data):
        return ""
    return data[offset:].split(b"\0", 1)[0].decode("ascii", "replace").strip()


def parse_temperature(data: bytes) -> tuple[float | None, float | None, float | None]:
    """(temperature, warning, critical) of a STORAGE_TEMPERATURE_DATA_DESCRIPTOR. The temperature is the first
    sensor's (the composite temperature on NVMe drives, the only sensor on SATA ones), else the highest plausible
    one of the others."""
    if len(data) < _TEMPERATURE_HEADER:
        return None, None, None
    critical, warning, count = struct.unpack_from("<hhH", data, 8)
    readings = []
    for i in range(count):
        offset = _TEMPERATURE_HEADER + i * _TEMPERATURE_INFO
        if offset + _TEMPERATURE_INFO > len(data):
            break
        readings.append(struct.unpack_from("<h", data, offset + 2)[0])
    plausible = [t for t in readings if _plausible(t)]
    if not plausible:
        temperature = None
    elif _plausible(readings[0]):
        temperature = float(readings[0])
    else:
        temperature = float(max(plausible))
    return (
        temperature,
        float(warning) if warning > 0 and _plausible(warning) else None,
        float(critical) if critical > 0 and _plausible(critical) else None,
    )


class StorageQuery:
    """`read(index)` gives PhysicalDrive<index>'s model and temperature. Never raises: a drive that cannot be
    opened or does not answer gives an empty or partial DriveInfo.

    An answer is kept for `cache_seconds`: drive temperatures change slowly, and asking less often keeps the query
    from adding work for a drive that is resting. Each drive has its own lock, so a slow drive (a USB bridge, a disk
    spinning up) does not hold up the others."""

    cache_seconds = 30.0

    def __init__(self, loader: Callable[[], Any] = load_kernel32, clock: Callable[[], float] = time.monotonic):
        self._loader = loader
        self._clock = clock
        self._lib: Any = None
        self._lock = threading.Lock()  # guards the lock table and the library
        self._drive_locks: dict[int, threading.Lock] = {}
        self._cache: dict[int, tuple[float, DriveInfo]] = {}
        self._products: dict[int, str] = {}

    def read(self, index: int) -> DriveInfo:
        with self._lock:
            drive_lock = self._drive_locks.setdefault(index, threading.Lock())
        with drive_lock:
            now = self._clock()
            cached = self._cache.get(index)
            if cached is not None and now - cached[0] < self.cache_seconds:
                return cached[1]
            info = self._query(index)
            self._cache[index] = (now, info)
            return info

    def _query(self, index: int) -> DriveInfo:
        try:
            if self._lib is None:
                self._lib = self._loader()
            lib = self._lib
            handle = lib.CreateFileW(
                f"\\\\.\\PhysicalDrive{index}", 0, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None
            )
        except (OSError, AttributeError):  # not Windows
            return DriveInfo()
        if not handle or handle == INVALID_HANDLE_VALUE:
            self._products.pop(index, None)  # the drive is gone (or another one may take its number)
            return DriveInfo()
        try:
            product = self._products.get(index)
            if product is None:
                data = self._property(lib, handle, STORAGE_DEVICE_PROPERTY, 1024)
                product = parse_product(data) if data is not None else ""
                if product:
                    self._products[index] = product
            data = self._property(lib, handle, STORAGE_DEVICE_TEMPERATURE_PROPERTY, 512)
            temperature, warning, critical = parse_temperature(data) if data is not None else (None, None, None)
        finally:
            lib.CloseHandle(handle)
        return DriveInfo(product, temperature, warning, critical)

    @staticmethod
    def _property(lib: Any, handle: int, property_id: int, size: int) -> bytes | None:
        query = STORAGE_PROPERTY_QUERY(property_id, PROPERTY_STANDARD_QUERY)
        out = ctypes.create_string_buffer(size)
        returned = c_uint32(0)
        ok = lib.DeviceIoControl(
            handle, IOCTL_STORAGE_QUERY_PROPERTY, byref(query), sizeof(query), out, size, byref(returned), None
        )
        if not ok:
            return None
        return out.raw[: returned.value]
