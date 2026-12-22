"""The System Management Controller, read through the AppleSMC user client (no root needed to read).

Not tested on a Mac. The protocol is the one the MIT projects Stats (SMC/smc.swift), macmon (src/sources.rs) and
actop (actop/smc.py) use; this is a fresh implementation of it:

- Open the `AppleSMC` service (on Apple silicon the one named `AppleSMCKeysEndpoint`, as macmon and actop pick)
  with IOServiceOpen, then call selector 2 (kSMCHandleYPCEvent) with the 80-byte `SMCKeyData_t` struct in natural
  C alignment, its command in `data8`: 9 reads a key's size and type, 5 its bytes, 8 the key at index `data32`.
  The key count is the `#KEY` key. A `result` of 0x84 means "no such key".
- Only those three read commands are ever sent: never 6 (write), so no fan or other setting can change.
- Value types: `flt ` (float32, little endian on Apple silicon), `fpe2` (unsigned 14.2 fixed point, big endian),
  `sp78` (signed 8.8, big endian), `ui8 `/`ui16`/`ui32` (big endian).
- Temperatures (degrees Celsius, the mean of the keys that read 0 < t < 130):
  Apple silicon: CPU = keys starting `Tp` or `Te`, GPU = keys starting `Tg` (key names change with each chip);
  Intel: CPU = TC0P/TC0D/TC0E/TC0F, GPU = TG0P/TG0D.
- Fans: `FNum` fans, current rpm `F{i}Ac` (fanless Macs such as the MacBook Air have none).

The keys are listed once and cached. Opening fails -> NotAvailable; a call failing once open -> SourceOffline
(the connection is closed and opened again on the next read). One lock guards the connection.
"""

from __future__ import annotations

import ctypes
import math
import platform
import struct
import threading
from collections.abc import Callable
from ctypes import c_ubyte, c_uint16, c_uint32
from dataclasses import dataclass, field

from ...domain.errors import MonitorError, NotAvailable, SourceOffline
from .iokit import SUCCESS, IOKit

SERVICE = "AppleSMC"
KEYS_ENDPOINT = "AppleSMCKeysEndpoint"
SELECTOR = 2  # kSMCHandleYPCEvent
READ_BYTES = 5  # kSMCReadKey
READ_INDEX = 8  # kSMCGetKeyFromIndex
READ_KEY_INFO = 9  # kSMCGetKeyInfo
READ_COMMANDS = (READ_BYTES, READ_INDEX, READ_KEY_INFO)
RESULT_OK = 0
RESULT_NO_KEY = 0x84  # kSMCKeyNotFound
MAX_BYTES = 32
MAX_KEYS = 20000  # a guard against a garbled key count (Macs list a few hundred to a few thousand)

KEY_COUNT = "#KEY"
FAN_COUNT = "FNum"
APPLE_CPU_PREFIXES = ("Tp", "Te")
APPLE_GPU_PREFIXES = ("Tg",)
INTEL_CPU_KEYS = ("TC0P", "TC0D", "TC0E", "TC0F")
INTEL_GPU_KEYS = ("TG0P", "TG0D")
TEMPERATURE_RANGE = (0.0, 130.0)  # exclusive: the rest are idle or broken sensors
FAN_RANGE = (0.0, 20000.0)  # rpm, 0 included (a fan that stands still)


class SmcVersion(ctypes.Structure):
    _fields_ = [
        ("major", c_ubyte),
        ("minor", c_ubyte),
        ("build", c_ubyte),
        ("reserved", c_ubyte),
        ("release", c_uint16),
    ]


class SmcPLimitData(ctypes.Structure):
    _fields_ = [
        ("version", c_uint16),
        ("length", c_uint16),
        ("cpu_p_limit", c_uint32),
        ("gpu_p_limit", c_uint32),
        ("mem_p_limit", c_uint32),
    ]


class SmcKeyInfo(ctypes.Structure):
    _fields_ = [("data_size", c_uint32), ("data_type", c_uint32), ("data_attributes", c_ubyte)]


class SmcKeyData(ctypes.Structure):
    """SMCKeyData_t: 80 bytes; `key` at 0, `key_info` at 28, `result` 40, `data8` 42, `data32` 44, `bytes` 48."""

    _fields_ = [
        ("key", c_uint32),
        ("vers", SmcVersion),
        ("p_limit_data", SmcPLimitData),
        ("key_info", SmcKeyInfo),
        ("result", c_ubyte),
        ("status", c_ubyte),
        ("data8", c_ubyte),
        ("data32", c_uint32),
        ("bytes", c_ubyte * MAX_BYTES),
    ]


def fourcc(code: str) -> int:
    """The key as the SMC's 32-bit number: "TC0P" is 0x54433050."""
    return int.from_bytes(code.encode("latin-1"), "big")


def key_name(value: int) -> str:
    return (value & 0xFFFFFFFF).to_bytes(4, "big").decode("latin-1")


_WIDTH = {"flt ": 4, "fpe2": 2, "sp78": 2, "ui8 ": 1, "ui16": 2, "ui32": 4}


def decode(data_type: str, raw: bytes) -> float | None:
    """A value of one of the types above, None for other types or too few bytes."""
    width = _WIDTH.get(data_type)
    if width is None or len(raw) < width:
        return None
    head = raw[:width]
    if data_type == "flt ":
        value = struct.unpack("<f", head)[0]
        return value if math.isfinite(value) else None
    if data_type == "fpe2":
        return int.from_bytes(head, "big") / 4.0
    if data_type == "sp78":
        return int.from_bytes(head, "big", signed=True) / 256.0
    return float(int.from_bytes(head, "big"))


@dataclass(frozen=True)
class SmcKeys:
    """The keys found when the SMC was first listed."""

    cpu: tuple[str, ...] = ()
    gpu: tuple[str, ...] = ()
    fans: tuple[str, ...] = ()  # "F0Ac", "F1Ac"


@dataclass(frozen=True)
class SmcReading:
    keys: SmcKeys
    cpu: float | None = None  # the mean, None when no key read a valid value this time (or not asked)
    gpu: float | None = None
    fans: dict[str, float | None] = field(default_factory=dict)  # "F0Ac" -> rpm


def _is_apple_silicon() -> bool:
    return platform.machine() == "arm64"


class Smc:
    """The SMC reader. `apple_silicon` picks the key names (default: this process runs on arm64)."""

    def __init__(self, iokit: IOKit | None = None, apple_silicon: bool | None = None):
        self._io = iokit or IOKit()
        self._apple_silicon = _is_apple_silicon() if apple_silicon is None else apple_silicon
        self._lock = threading.Lock()
        self._connection = 0
        self._opened = False  # opened at least once: a later failure to open is the source going offline
        self._info: dict[str, tuple[int, str] | None] = {}  # key -> (size, type), None when unreadable
        self._keys: SmcKeys | None = None

    # --- the public reads ---
    def keys(self) -> SmcKeys:
        return self._locked(self._listed)

    def read(self, cpu: bool = True, gpu: bool = True, fans: bool = True) -> SmcReading:
        """The CPU and GPU temperatures and fan speeds that were asked for."""

        def read() -> SmcReading:
            keys = self._listed()
            return SmcReading(
                keys,
                self._mean(keys.cpu) if cpu else None,
                self._mean(keys.gpu) if gpu else None,
                {key: self._fan(key) for key in keys.fans} if fans else {},
            )

        return self._locked(read)

    def close(self) -> None:
        with self._lock:
            self._drop()

    def _locked[T](self, job: Callable[[], T]) -> T:
        with self._lock:
            try:
                return job()
            except SourceOffline:
                self._drop()  # open again on the next read
                raise

    # --- the connection ---
    def _open(self) -> int:
        if self._connection:
            return self._connection
        error = SourceOffline if self._opened else NotAvailable
        with self._io.matching(SERVICE) as entries:
            if not entries:
                raise error("no AppleSMC service")
            service = next((e for e in entries if self._io.name(e) == KEYS_ENDPOINT), entries[0])
            status, connection = self._io.open(service)
        if status != SUCCESS or not connection:
            raise error(f"the AppleSMC user client did not open (0x{status & 0xFFFFFFFF:08x})")
        self._connection, self._opened = connection, True
        return connection

    def _drop(self) -> None:
        if self._connection:
            self._io.close(self._connection)
            self._connection = 0

    def _call(self, command: int, key: str = "", index: int = 0, info: tuple[int, str] | None = None) -> SmcKeyData:
        if command not in READ_COMMANDS:  # never a write
            raise ValueError(f"SMC command {command} is not a read")
        connection = self._open()
        data, out = SmcKeyData(), SmcKeyData()
        data.data8 = command
        data.key = fourcc(key) if key else 0
        data.data32 = index
        if info is not None:
            data.key_info.data_size, data.key_info.data_type = info[0], fourcc(info[1])
        status = self._io.call_struct(connection, SELECTOR, data, out)
        if status != SUCCESS:
            raise SourceOffline(f"the SMC stopped answering (0x{status & 0xFFFFFFFF:08x})")
        return out

    # --- keys and values ---
    def _key_info(self, key: str) -> tuple[int, str] | None:
        if key not in self._info:
            out = self._call(READ_KEY_INFO, key)
            size = out.key_info.data_size
            ok = out.result == RESULT_OK and 0 < size <= MAX_BYTES
            self._info[key] = (size, key_name(out.key_info.data_type)) if ok else None
        return self._info[key]

    def _value(self, key: str) -> float | None:
        info = self._key_info(key)
        if info is None:
            return None
        out = self._call(READ_BYTES, key, info=info)
        if out.result != RESULT_OK:
            return None
        return decode(info[1], bytes(out.bytes)[: info[0]])

    def _readable(self, key: str) -> bool:
        info = self._key_info(key)
        return info is not None and info[0] >= _WIDTH.get(info[1], MAX_BYTES + 1)

    def _all_keys(self) -> list[str]:
        count = self._value(KEY_COUNT)
        if not count:
            return []
        names, failed = [], 0
        for index in range(min(int(count), MAX_KEYS)):
            try:
                out = self._call(READ_INDEX, index=index)
            except SourceOffline:
                failed += 1  # skip a key the SMC will not name (macmon does the same)
                continue
            if out.result == RESULT_OK:
                names.append(key_name(out.key))
        if not names and failed:
            raise SourceOffline("the SMC did not name any of its keys")
        return names

    def _listed(self) -> SmcKeys:
        if self._keys is None:
            names = self._all_keys()
            if self._apple_silicon:
                cpu = [k for k in names if k.startswith(APPLE_CPU_PREFIXES)]
                gpu = [k for k in names if k.startswith(APPLE_GPU_PREFIXES)]
            else:
                present = set(names)
                cpu = [k for k in INTEL_CPU_KEYS if k in present]
                gpu = [k for k in INTEL_GPU_KEYS if k in present]
            fan_count = int(self._value(FAN_COUNT) or 0)
            fans = [f"F{i}Ac" for i in range(fan_count)]
            self._keys = SmcKeys(
                tuple(k for k in cpu if self._readable(k)),
                tuple(k for k in gpu if self._readable(k)),
                tuple(k for k in fans if self._readable(k)),
            )
        return self._keys

    def _mean(self, keys: tuple[str, ...]) -> float | None:
        low, high = TEMPERATURE_RANGE
        values = [v for k in keys if (v := self._value(k)) is not None and low < v < high]
        return sum(values) / len(values) if values else None

    def _fan(self, key: str) -> float | None:
        low, high = FAN_RANGE
        value = self._value(key)
        return value if value is not None and low <= value < high else None


def gpu_temperature(smc: Smc | None) -> float | None:
    """The SMC's GPU temperature, None when there is no SMC reader or it cannot tell."""
    if smc is None:
        return None
    try:
        return smc.read(cpu=False, fans=False).gpu
    except MonitorError:
        return None
