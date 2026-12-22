"""Windows performance counters (PDH) through ctypes. Reads only.

Counters are added by their English paths (`PdhAddEnglishCounterW`), because the localised names differ (this
development PC is Japanese). A `CounterSet` opens one query, adds its counters once and collects them on each read.
Rate counters ("% Processor Utility", "Disk Read Bytes/sec") compare two collections, so the first read gives
nothing for them. pdh.dll is loaded on first use, never at import time, so the module imports on any system; tests
pass a fake function table instead of the DLL.
"""

from __future__ import annotations

import ctypes
import threading
import time
from collections.abc import Callable, Iterable
from ctypes import POINTER, Structure, byref, c_double, c_size_t, c_uint32, c_void_p, c_wchar_p, sizeof
from dataclasses import dataclass
from typing import Any

from ...domain.rates import MAX_GAP

ERROR_SUCCESS = 0
PDH_MORE_DATA = 0x800007D2
PDH_NO_DATA = 0x800007D5
PDH_INVALID_DATA = 0xC0000BC6
PDH_CSTATUS_VALID_DATA = 0x0
PDH_CSTATUS_NEW_DATA = 0x1
PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000

_VALID = (PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA)


class PDH_FMT_COUNTERVALUE(Structure):
    """CStatus and the double member of the value union (8-byte aligned: 16 bytes on x64)."""

    _fields_ = [("CStatus", c_uint32), ("doubleValue", c_double)]


class PDH_FMT_COUNTERVALUE_ITEM_W(Structure):
    _fields_ = [("szName", c_wchar_p), ("FmtValue", PDH_FMT_COUNTERVALUE)]


class PdhError(OSError):
    def __init__(self, function: str, status: int):
        super().__init__(f"{function} failed: 0x{status & 0xFFFFFFFF:08X}")
        self.status = status & 0xFFFFFFFF


def load_pdh() -> Any:  # pragma: no cover - Windows only (tests/adapters/windows/test_windows_live.py)
    """pdh.dll with the prototypes this module uses (a private instance: other code's prototypes stay as they are)."""
    lib = ctypes.WinDLL("pdh")  # type: ignore[attr-defined]
    status = c_uint32
    lib.PdhOpenQueryW.argtypes = [c_wchar_p, c_size_t, POINTER(c_void_p)]
    lib.PdhOpenQueryW.restype = status
    lib.PdhAddEnglishCounterW.argtypes = [c_void_p, c_wchar_p, c_size_t, POINTER(c_void_p)]
    lib.PdhAddEnglishCounterW.restype = status
    lib.PdhCollectQueryData.argtypes = [c_void_p]
    lib.PdhCollectQueryData.restype = status
    lib.PdhGetFormattedCounterValue.argtypes = [c_void_p, c_uint32, POINTER(c_uint32), POINTER(PDH_FMT_COUNTERVALUE)]
    lib.PdhGetFormattedCounterValue.restype = status
    lib.PdhGetFormattedCounterArrayW.argtypes = [
        c_void_p,
        c_uint32,
        POINTER(c_uint32),
        POINTER(c_uint32),
        POINTER(PDH_FMT_COUNTERVALUE_ITEM_W),
    ]
    lib.PdhGetFormattedCounterArrayW.restype = status
    lib.PdhCloseQuery.argtypes = [c_void_p]
    lib.PdhCloseQuery.restype = status
    return lib


@dataclass(frozen=True)
class Counter:
    """One counter of a set. `path` is the English path; "(*)" in it makes a wildcard counter (one value per
    instance). `rate`: the counter compares two collections. `nocap`: the value may exceed 100 (PDH caps
    percentages at 100 unless told not to)."""

    name: str
    path: str
    rate: bool = False
    nocap: bool = False

    @property
    def wildcard(self) -> bool:
        return "(*)" in self.path

    @property
    def format(self) -> int:
        return PDH_FMT_DOUBLE | (PDH_FMT_NOCAP100 if self.nocap else 0)


Values = dict[str, dict[str, float]]  # counter name -> {instance ("" for a single counter): value}


class CounterSet:
    """A PDH query with fixed counters. `read()` gives every counter's values; a counter without a value (not
    there on this system, not ready yet, a failed collection) gives an empty dict. Never raises for PDH failures.

    Several samplers may share a set: a read within `min_interval` seconds of the last collection returns that
    collection again (a rate over a few milliseconds would be noise). When the query cannot be opened, it is tried
    again after `retry_seconds`.
    """

    min_interval = 0.25
    retry_seconds = 30.0
    max_gap = MAX_GAP  # a longer pause since the last collection: rates wait for the next one (not an average)

    def __init__(
        self,
        counters: Iterable[Counter],
        loader: Callable[[], Any] = load_pdh,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.counters = tuple(counters)
        self._loader = loader
        self._clock = clock
        self._lock = threading.Lock()
        self._lib: Any = None
        self._query: c_void_p | None = None
        self._handles: dict[str, c_void_p] = {}
        self._collections = 0
        self._last: tuple[float, Values] | None = None
        self._failed_at: float | None = None

    def _empty(self) -> Values:
        return {c.name: {} for c in self.counters}

    # --- the query ---
    def _open(self) -> bool:
        if self._query is not None:
            return True
        now = self._clock()
        if self._failed_at is not None and now - self._failed_at < self.retry_seconds:
            return False
        try:
            lib = self._lib if self._lib is not None else self._loader()
            self._lib = lib
            query = c_void_p()
            status = lib.PdhOpenQueryW(None, 0, byref(query))
            if status != ERROR_SUCCESS:
                raise PdhError("PdhOpenQueryW", status)
        except (OSError, AttributeError):  # no pdh.dll (not Windows) or the query refused
            self._failed_at = now
            return False
        self._query, self._failed_at, self._collections = query, None, 0
        self._handles = {}
        for counter in self.counters:
            handle = c_void_p()
            if lib.PdhAddEnglishCounterW(query, counter.path, 0, byref(handle)) == ERROR_SUCCESS:
                self._handles[counter.name] = handle  # a counter this system lacks stays out
        return True

    def close(self) -> None:
        with self._lock:
            if self._query is not None:
                self._lib.PdhCloseQuery(self._query)
                self._query, self._handles, self._last = None, {}, None

    # --- reading ---
    def read(self) -> Values:
        with self._lock:
            now = self._clock()
            if self._last is not None and now - self._last[0] < self.min_interval:
                return self._last[1]
            if not self._open():
                return self._empty()
            status = self._lib.PdhCollectQueryData(self._query)
            if status != ERROR_SUCCESS:  # PDH_NO_DATA: no counter has an instance right now
                return self._empty()
            if self._last is not None and now - self._last[0] > self.max_gap:
                self._collections = 0
            self._collections += 1
            values = self._empty()
            for counter in self.counters:
                handle = self._handles.get(counter.name)
                if handle is None or (counter.rate and self._collections < 2):
                    continue
                read = self._array if counter.wildcard else self._single
                values[counter.name] = read(handle, counter)
            self._last = (now, values)
            return values

    def _single(self, handle: c_void_p, counter: Counter) -> dict[str, float]:
        value = PDH_FMT_COUNTERVALUE()
        status = self._lib.PdhGetFormattedCounterValue(handle, counter.format, None, byref(value))
        if status != ERROR_SUCCESS or value.CStatus not in _VALID:
            return {}
        return {"": value.doubleValue}

    def _array(self, handle: c_void_p, counter: Counter) -> dict[str, float]:
        size, count = c_uint32(0), c_uint32(0)
        status = self._lib.PdhGetFormattedCounterArrayW(handle, counter.format, byref(size), byref(count), None)
        for _ in range(3):  # the size can grow between the calls (instances come and go)
            if status != PDH_MORE_DATA:
                return {}
            items = (PDH_FMT_COUNTERVALUE_ITEM_W * (size.value // sizeof(PDH_FMT_COUNTERVALUE_ITEM_W) + 1))()
            status = self._lib.PdhGetFormattedCounterArrayW(handle, counter.format, byref(size), byref(count), items)
            if status == ERROR_SUCCESS:
                return {
                    items[i].szName: items[i].FmtValue.doubleValue
                    for i in range(count.value)
                    if items[i].szName is not None and items[i].FmtValue.CStatus in _VALID
                }
        return {}
