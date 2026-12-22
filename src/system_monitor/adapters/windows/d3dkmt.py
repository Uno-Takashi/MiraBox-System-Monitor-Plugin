"""GPU temperature, fan speed and power, and the PCI address, through the WDDM kernel thunks (gdi32 `D3DKMT*`).
Reads only.

`D3DKMTEnumAdapters2` lists the adapters (with their LUIDs, the same as DXGI's and the PDH instance names'),
`D3DKMTQueryAdapterInfo(KMTQAITYPE_ADAPTERPERFDATA)` fills a `D3DKMT_ADAPTER_PERFDATA` (WDDM 2.4+, what Task
Manager shows), `D3DKMTQueryAdapterInfo(KMTQAITYPE_ADAPTERADDRESS)` gives each adapter's PCI bus, device and
function (to number identical cards the same way at every start), and `D3DKMTCloseAdapter` closes each handle
again. An adapter whose driver does not answer (the probe's second adapter gave STATUS_INVALID_PARAMETER) has no
reading. gdi32 is loaded on first use, never at import time; tests pass a fake function table.
"""

from __future__ import annotations

import ctypes
from collections.abc import Callable
from ctypes import POINTER, Structure, byref, c_int, c_int32, c_long, c_ubyte, c_uint32, c_uint64, c_void_p, sizeof
from dataclasses import dataclass
from typing import Any

KMTQAITYPE_ADAPTERADDRESS = 6
KMTQAITYPE_ADAPTERPERFDATA = 62
STATUS_SUCCESS = 0

Luid = tuple[int, int]  # (HighPart, LowPart), both as unsigned 32-bit numbers
PciAddress = tuple[int, int, int]  # (bus, device, function)


class LUID(Structure):
    _fields_ = [("LowPart", c_uint32), ("HighPart", c_int32)]


class D3DKMT_ADAPTERINFO(Structure):
    _fields_ = [
        ("hAdapter", c_uint32),
        ("AdapterLuid", LUID),
        ("NumOfSources", c_uint32),
        ("bPrecisePresentRegionsPreferred", c_int),
    ]


class D3DKMT_ENUMADAPTERS2(Structure):
    _fields_ = [("NumAdapters", c_uint32), ("pAdapters", POINTER(D3DKMT_ADAPTERINFO))]


class D3DKMT_QUERYADAPTERINFO(Structure):
    _fields_ = [
        ("hAdapter", c_uint32),
        ("Type", c_int),
        ("pPrivateDriverData", c_void_p),
        ("PrivateDriverDataSize", c_uint32),
    ]


class D3DKMT_ADAPTER_PERFDATA(Structure):
    """64 bytes: FanRPM at offset 48, Power (0.1 % of the limit) at 52, Temperature (0.1 degC) at 56."""

    _fields_ = [
        ("PhysicalAdapterIndex", c_uint32),
        ("MemoryFrequency", c_uint64),
        ("MaxMemoryFrequency", c_uint64),
        ("MaxMemoryFrequencyOC", c_uint64),
        ("MemoryBandwidth", c_uint64),
        ("PCIEBandwidth", c_uint64),
        ("FanRPM", c_uint32),
        ("Power", c_uint32),
        ("Temperature", c_uint32),
        ("PowerStateOverride", c_ubyte),
    ]


class D3DKMT_CLOSEADAPTER(Structure):
    _fields_ = [("hAdapter", c_uint32)]


def load_gdi32() -> Any:  # pragma: no cover - Windows only (tests/adapters/windows/test_windows_live.py)
    lib = ctypes.WinDLL("gdi32")  # type: ignore[attr-defined]
    lib.D3DKMTEnumAdapters2.argtypes = [POINTER(D3DKMT_ENUMADAPTERS2)]
    lib.D3DKMTEnumAdapters2.restype = c_long
    lib.D3DKMTQueryAdapterInfo.argtypes = [POINTER(D3DKMT_QUERYADAPTERINFO)]
    lib.D3DKMTQueryAdapterInfo.restype = c_long
    lib.D3DKMTCloseAdapter.argtypes = [POINTER(D3DKMT_CLOSEADAPTER)]
    lib.D3DKMTCloseAdapter.restype = c_long
    return lib


def luid_of(luid: LUID) -> Luid:
    return (luid.HighPart & 0xFFFFFFFF, luid.LowPart & 0xFFFFFFFF)


@dataclass(frozen=True)
class AdapterPerf:
    luid: Luid
    temperature: float | None = None  # degC
    fan_rpm: float | None = None
    power_percent: float | None = None  # of the board's power limit


def _perf(luid: Luid, data: D3DKMT_ADAPTER_PERFDATA) -> AdapterPerf:
    """A driver that does not fill the structure leaves zeros. No GPU runs at 0 degC, so a zero temperature means
    "not reported", and then a zero fan speed is not a reading either; with a temperature, 0 rpm is a real reading
    (the fans stop at idle)."""
    if not data.Temperature:
        return AdapterPerf(luid, power_percent=data.Power / 10.0 if data.Power else None)
    return AdapterPerf(luid, data.Temperature / 10.0, float(data.FanRPM), data.Power / 10.0)


class D3DKMT_ADAPTERADDRESS(Structure):  # noqa: N801 - the Windows name
    _fields_ = [("BusNumber", c_uint32), ("DeviceNumber", c_uint32), ("FunctionNumber", c_uint32)]


class D3dkmt:
    """Every adapter's performance data (`read()`) and PCI address (`addresses()`) by LUID. Neither raises: no gdi32,
    an old Windows without these functions or a failed listing give {}."""

    def __init__(self, loader: Callable[[], Any] = load_gdi32):
        self._loader = loader
        self._lib: Any = None

    def _query_all(self, kind: int, make: Callable[[], Structure]) -> dict[Luid, Any]:
        """One D3DKMTQueryAdapterInfo of `kind` per adapter: the filled structures by LUID (adapters that refuse are
        left out). Every handle the listing opened is closed again."""
        try:
            if self._lib is None:
                self._lib = self._loader()
            lib = self._lib
            enum, close = lib.D3DKMTEnumAdapters2, lib.D3DKMTCloseAdapter
            query = lib.D3DKMTQueryAdapterInfo
        except (OSError, AttributeError):  # not Windows, or a Windows older than WDDM 2
            return {}
        listing = D3DKMT_ENUMADAPTERS2(0, None)
        if enum(byref(listing)) != STATUS_SUCCESS or not listing.NumAdapters:
            return {}
        adapters = (D3DKMT_ADAPTERINFO * listing.NumAdapters)()
        listing.pAdapters = ctypes.cast(adapters, POINTER(D3DKMT_ADAPTERINFO))
        if enum(byref(listing)) != STATUS_SUCCESS:
            return {}  # an adapter came between the two calls; nothing was opened
        found: dict[Luid, Any] = {}
        opened = [adapters[i] for i in range(min(listing.NumAdapters, len(adapters)))]
        try:
            for adapter in opened:
                data = make()
                request = D3DKMT_QUERYADAPTERINFO(adapter.hAdapter, kind, ctypes.addressof(data), sizeof(data))
                if query(byref(request)) == STATUS_SUCCESS:
                    found[luid_of(adapter.AdapterLuid)] = data
        finally:
            for adapter in opened:
                close(byref(D3DKMT_CLOSEADAPTER(adapter.hAdapter)))
        return found

    def read(self) -> dict[Luid, AdapterPerf]:
        found = self._query_all(KMTQAITYPE_ADAPTERPERFDATA, D3DKMT_ADAPTER_PERFDATA)
        return {luid: _perf(luid, data) for luid, data in found.items()}

    def addresses(self) -> dict[Luid, PciAddress]:
        """PCI addresses by LUID. An adapter that is not on PCI (a display-only or indirect adapter) answers
        0xFFFFFFFF / 0xFFFF and is left out, as on the development PC."""
        found = self._query_all(KMTQAITYPE_ADAPTERADDRESS, D3DKMT_ADAPTERADDRESS)
        return {
            luid: (a.BusNumber, a.DeviceNumber, a.FunctionNumber)
            for luid, a in found.items()
            if a.BusNumber < 256 and a.DeviceNumber < 32 and a.FunctionNumber < 8
        }
