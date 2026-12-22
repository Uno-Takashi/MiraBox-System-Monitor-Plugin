"""Which network adapters are hardware, from iphlpapi's `GetIfTable2` (read only).

"All adapters" must count only physical adapters, or traffic through a virtual one is counted twice (Hyper-V and WSL
switches, and VPN adapters, which can have any name). The switches and loopback were seen as not hardware on the
developer's PC; that VPN adapters (WireGuard, OpenVPN's TAP, ZeroTier) are reported as not hardware is expected but
not verified (no VPN there). A USB device's network adapter (Apple Mobile Device Ethernet) is hardware, and counted.
A name filter cannot know those names; Windows can: each `MIB_IF_ROW2` carries `InterfaceAndOperStatusFlags`, whose
lowest bit is `HardwareInterface`. psutil names adapters by the row's `Alias`, so the flag is looked up by alias.
Adapters Windows does not report, or a failing call, give None and the name filter decides (`PsutilNetwork`).

Nothing touches iphlpapi.dll at import time; the loader is injectable for tests. Strings are read as UTF-16 code
units (c_uint16), so the structure has its Windows size (1352 bytes) on every system.
"""

from __future__ import annotations

import ctypes
import threading
import time
from collections.abc import Callable
from ctypes import POINTER, Structure, byref, c_ubyte, c_uint16, c_uint32, c_uint64, c_void_p, sizeof
from typing import Any

NO_ERROR = 0
HARDWARE_INTERFACE = 0x01  # InterfaceAndOperStatusFlags: bit 0
_COUNTERS = (
    "InOctets InUcastPkts InNUcastPkts InDiscards InErrors InUnknownProtos InUcastOctets InMulticastOctets "
    "InBroadcastOctets OutOctets OutUcastPkts OutNUcastPkts OutDiscards OutErrors OutUcastOctets OutMulticastOctets "
    "OutBroadcastOctets OutQLen"
).split()


class MIB_IF_ROW2(Structure):  # noqa: N801 - the Windows name
    _fields_ = [
        ("InterfaceLuid", c_uint64),
        ("InterfaceIndex", c_uint32),
        ("InterfaceGuid", c_ubyte * 16),
        ("Alias", c_uint16 * 257),
        ("Description", c_uint16 * 257),
        ("PhysicalAddressLength", c_uint32),
        ("PhysicalAddress", c_ubyte * 32),
        ("PermanentPhysicalAddress", c_ubyte * 32),
        ("Mtu", c_uint32),
        ("Type", c_uint32),
        ("TunnelType", c_uint32),
        ("MediaType", c_uint32),
        ("PhysicalMediumType", c_uint32),
        ("AccessType", c_uint32),
        ("DirectionType", c_uint32),
        ("InterfaceAndOperStatusFlags", c_ubyte),
        ("OperStatus", c_uint32),
        ("AdminStatus", c_uint32),
        ("MediaConnectState", c_uint32),
        ("NetworkGuid", c_ubyte * 16),
        ("ConnectionType", c_uint32),
        ("TransmitLinkSpeed", c_uint64),
        ("ReceiveLinkSpeed", c_uint64),
        *((name, c_uint64) for name in _COUNTERS),
    ]


TABLE_ROWS_OFFSET = 8  # MIB_IF_TABLE2: ULONG NumEntries, then the rows (aligned to 8)


def text(units: Any) -> str:
    """A WCHAR array (c_uint16 units, little endian as on every Windows) as text, up to its first NUL."""
    return bytes(units).decode("utf-16-le", "replace").split("\0", 1)[0]


def load_iphlpapi() -> Any:  # pragma: no cover - Windows only (tests/adapters/windows/test_windows_live.py)
    lib = ctypes.WinDLL("iphlpapi")  # type: ignore[attr-defined]
    lib.GetIfTable2.argtypes = [POINTER(c_void_p)]
    lib.GetIfTable2.restype = c_uint32
    lib.FreeMibTable.argtypes = [c_void_p]
    lib.FreeMibTable.restype = None
    return lib


class Interfaces:
    """`hardware(alias)`: True for a hardware adapter, False for a virtual one, None when Windows does not say.
    The table is read again every `cache_seconds`, and at once (at most every `miss_seconds`) for an alias it does not
    have yet: a tunnel started a moment ago must not fall back to the name filter until the cache expires. Never
    raises."""

    cache_seconds = 10.0
    miss_seconds = 1.0
    max_rows = 4096  # a garbled count must not walk off the table

    def __init__(self, loader: Callable[[], Any] = load_iphlpapi, clock: Callable[[], float] = time.monotonic):
        self._loader = loader
        self._clock = clock
        self._lib: Any = None
        self._lock = threading.Lock()
        self._cache: tuple[float, dict[str, bool]] | None = None

    def _table(self) -> dict[str, bool]:
        try:
            if self._lib is None:
                self._lib = self._loader()
            lib = self._lib
            table = c_void_p()
            if lib.GetIfTable2(byref(table)) != NO_ERROR or not table.value:
                return {}
        except (OSError, AttributeError):  # not Windows
            return {}
        flags: dict[str, bool] = {}
        try:
            count = min(c_uint32.from_address(table.value).value, self.max_rows)
            for i in range(count):
                row = MIB_IF_ROW2.from_address(table.value + TABLE_ROWS_OFFSET + i * sizeof(MIB_IF_ROW2))
                alias = text(row.Alias)
                if alias:  # an alias that is hardware in any of its rows counts as hardware
                    flags[alias] = flags.get(alias, False) or bool(row.InterfaceAndOperStatusFlags & HARDWARE_INTERFACE)
        finally:
            lib.FreeMibTable(table)
        return flags

    def hardware(self, alias: str) -> bool | None:
        with self._lock:
            now = self._clock()
            age = None if self._cache is None else now - self._cache[0]
            missing = self._cache is not None and alias not in self._cache[1]
            if age is None or age >= self.cache_seconds or (missing and age >= self.miss_seconds):
                self._cache = (now, self._table())
            return self._cache[1].get(alias)
