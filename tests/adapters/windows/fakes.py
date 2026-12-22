"""Fake Windows function tables for the ctypes adapters, on any system.

Each fake takes the same ctypes arguments as the real DLL function (structures passed with `byref`, buffers,
handles) and writes its answer into them the way Windows does, with the byte layouts probed on the development PC.
The DXGI fake goes further: its COM objects are real vtables of ctypes callbacks, so the vtable calls of
`adapters/windows/dxgi.py` run for real.
"""

from __future__ import annotations

import ctypes
import struct
from ctypes import POINTER, c_long, c_uint, c_ulong, c_void_p, c_wchar, sizeof
from dataclasses import dataclass, field

from system_monitor.adapters.windows import pdh as P
from system_monitor.adapters.windows.d3dkmt import D3DKMT_ADAPTERINFO
from system_monitor.adapters.windows.dxgi import DXGI_ADAPTER_DESC1, DXGI_ERROR_NOT_FOUND
from system_monitor.adapters.windows.storage import (
    INVALID_HANDLE_VALUE,
    IOCTL_STORAGE_QUERY_PROPERTY,
    STORAGE_DEVICE_PROPERTY,
    STORAGE_DEVICE_TEMPERATURE_PROPERTY,
)


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def signed(status: int) -> int:
    """An NTSTATUS or HRESULT as the signed 32-bit number the C function returns."""
    return status - (1 << 32) if status & 0x80000000 else status


# --- PDH ---
PDH_CSTATUS_NO_OBJECT = 0xC0000BB8


class FakePdh:
    """pdh.dll. `values`: English path -> {instance: value} ("" for a single counter; None as an instance name
    gives an item without a name). Tests change `values` between reads."""

    def __init__(self, values: dict[str, dict[str | None, float]]):
        self.values = values
        self.open_status = 0
        self.collect_status = 0
        self.missing: set[str] = set()  # paths this "system" lacks
        self.format_status: dict[str, int] = {}  # path -> status of PdhGetFormattedCounter*
        self.cstatus: dict[str, int] = {}  # single counters: path -> CStatus
        self.invalid: dict[str, set[str]] = {}  # wildcard counters: path -> instances with an invalid CStatus
        self.grow = 0  # times the array grows between the size call and the read
        self.queries: set[int] = set()
        self.closed: list[int] = []
        self.counters: dict[int, str] = {}
        self.formats: dict[str, int] = {}
        self.collections = 0
        self._next = 0x1000
        self._names: list[ctypes.Array] = []

    def _handle(self) -> int:
        self._next += 8
        return self._next

    def PdhOpenQueryW(self, source, user, out) -> int:
        assert source is None and user == 0
        if self.open_status:
            return self.open_status
        out._obj.value = self._handle()
        self.queries.add(out._obj.value)
        return 0

    def PdhAddEnglishCounterW(self, query, path, user, out) -> int:
        assert query.value in self.queries
        if path in self.missing:
            return PDH_CSTATUS_NO_OBJECT
        out._obj.value = self._handle()
        self.counters[out._obj.value] = path
        return 0

    def PdhCollectQueryData(self, query) -> int:
        assert query.value in self.queries
        self.collections += 1
        return self.collect_status

    def PdhCloseQuery(self, query) -> int:
        self.queries.discard(query.value)
        self.closed.append(query.value)
        return 0

    def PdhGetFormattedCounterValue(self, counter, fmt, kind, out) -> int:
        path = self.counters[counter.value]
        self.formats[path] = fmt
        assert kind is None
        if path in self.format_status:
            return self.format_status[path]
        out._obj.CStatus = self.cstatus.get(path, P.PDH_CSTATUS_VALID_DATA)
        out._obj.doubleValue = self.values[path][""]
        return 0

    def PdhGetFormattedCounterArrayW(self, counter, fmt, size, count, items) -> int:
        path = self.counters[counter.value]
        self.formats[path] = fmt
        if path in self.format_status:
            return self.format_status[path]
        entries = list(self.values[path].items())
        if not entries:
            size._obj.value = count._obj.value = 0
            return 0
        item = sizeof(P.PDH_FMT_COUNTERVALUE_ITEM_W)
        needed = len(entries) * item + sum((len(n or "") + 1) * sizeof(c_wchar) for n, _ in entries)
        if items is not None and self.grow > 0:
            self.grow -= 1
            size._obj.value = needed + item  # an instance came: ask again
            return P.PDH_MORE_DATA
        if items is None or size._obj.value < needed:
            size._obj.value = needed
            return P.PDH_MORE_DATA
        assert ctypes.sizeof(items) >= needed
        address = ctypes.addressof(items) + len(entries) * item  # the names follow the items, as in Windows
        for i, (name, value) in enumerate(entries):
            items[i].FmtValue.CStatus = 0xC0000BC6 if name in self.invalid.get(path, set()) else 0
            items[i].FmtValue.doubleValue = value
            if name is not None:
                (c_wchar * (len(name) + 1)).from_address(address).value = name
                items[i].szName = ctypes.cast(address, ctypes.c_wchar_p)
                address += (len(name) + 1) * sizeof(c_wchar)
        count._obj.value = len(entries)
        return 0


# --- gdi32 (D3DKMT) ---
STATUS_INVALID_PARAMETER = 0xC000000D
STATUS_BUFFER_TOO_SMALL = 0xC0000023


def perfdata(fan_rpm: int = 0, power: int = 0, temperature: int = 0) -> bytes:
    """A 64-byte D3DKMT_ADAPTER_PERFDATA: FanRPM at 48, Power (0.1 %) at 52, Temperature (0.1 degC) at 56."""
    data = bytearray(64)
    struct.pack_into("<III", data, 48, fan_rpm, power, temperature)
    return bytes(data)


@dataclass
class KmtAdapter:
    handle: int
    luid: tuple[int, int]  # (high, low) as Windows stores them (high is signed)
    perf: bytes | None = None
    status: int = 0  # D3DKMTQueryAdapterInfo's answer
    address: tuple[int, int, int] | None = None  # PCI bus, device, function (KMTQAITYPE_ADAPTERADDRESS)


@dataclass
class FakeGdi32:
    adapters: list[KmtAdapter]
    enum_status: int = 0
    appears: KmtAdapter | None = None  # an adapter that comes between the two D3DKMTEnumAdapters2 calls
    closed: list[int] = field(default_factory=list)
    opened: list[int] = field(default_factory=list)
    queries: list[tuple[int, int, int, int]] = field(default_factory=list)  # handle, type, size, physical index
    fail_query: Exception | None = None

    def D3DKMTEnumAdapters2(self, arg) -> int:
        listing = arg._obj
        if self.enum_status:
            return signed(self.enum_status)
        if not listing.pAdapters:
            listing.NumAdapters = len(self.adapters)
            if self.appears is not None:
                self.adapters.append(self.appears)
            return 0
        if listing.NumAdapters < len(self.adapters):
            listing.NumAdapters = len(self.adapters)
            return signed(STATUS_BUFFER_TOO_SMALL)
        for i, adapter in enumerate(self.adapters):
            entry: D3DKMT_ADAPTERINFO = listing.pAdapters[i]
            entry.hAdapter = adapter.handle
            entry.AdapterLuid.HighPart, entry.AdapterLuid.LowPart = adapter.luid
            entry.NumOfSources = 1
            self.opened.append(adapter.handle)
        listing.NumAdapters = len(self.adapters)
        return 0

    def D3DKMTQueryAdapterInfo(self, arg) -> int:
        request = arg._obj
        index = ctypes.c_uint32.from_address(request.pPrivateDriverData).value
        self.queries.append((request.hAdapter, request.Type, request.PrivateDriverDataSize, index))
        if self.fail_query is not None:
            raise self.fail_query
        adapter = next(a for a in self.adapters if a.handle == request.hAdapter)
        if adapter.status:
            return signed(adapter.status)
        if request.Type == 6:  # KMTQAITYPE_ADAPTERADDRESS: three UINTs
            if adapter.address is None:
                return signed(STATUS_INVALID_PARAMETER)
            assert request.PrivateDriverDataSize == 12
            ctypes.memmove(request.pPrivateDriverData, struct.pack("<III", *adapter.address), 12)
            return 0
        assert request.Type == 62 and request.PrivateDriverDataSize == 64 and adapter.perf is not None
        ctypes.memmove(request.pPrivateDriverData, adapter.perf, 64)
        return 0

    def D3DKMTCloseAdapter(self, arg) -> int:
        self.closed.append(arg._obj.hAdapter)
        return 0


# --- DXGI: COM objects with real vtables ---
E_FAIL = 0x80004005
_Release = ctypes.CFUNCTYPE(c_ulong, c_void_p)
_EnumAdapters1 = ctypes.CFUNCTYPE(c_long, c_void_p, c_uint, POINTER(c_void_p))
_GetDesc1 = ctypes.CFUNCTYPE(c_long, c_void_p, POINTER(DXGI_ADAPTER_DESC1))


class ComObject:
    """An object whose first field points to a vtable of ctypes callbacks, like a COM interface pointer."""

    def __init__(self, methods: dict[int, object], slots: int = 14):
        self.refs = 1
        self.this_seen: list[int] = []
        self._callbacks = methods
        self._vtable = (c_void_p * slots)()
        for slot, callback in methods.items():
            self._vtable[slot] = ctypes.cast(callback, c_void_p).value
        self._body = (c_void_p * 1)(ctypes.addressof(self._vtable))

    @property
    def address(self) -> int:
        return ctypes.addressof(self._body)

    def _release(self, this) -> int:
        self.this_seen.append(this)
        self.refs -= 1
        return self.refs


@dataclass
class AdapterDesc:
    name: str
    vendor: int
    device: int
    memory: int
    luid: tuple[int, int]  # (high, low)
    flags: int = 0
    desc_status: int = 0
    subsys: int = 0
    revision: int = 0


class FakeAdapter(ComObject):
    def __init__(self, desc: AdapterDesc):
        self.desc = desc
        super().__init__({2: _Release(self._release), 10: _GetDesc1(self._get_desc1)}, slots=11)

    def _get_desc1(self, this, out) -> int:
        self.this_seen.append(this)
        if self.desc.desc_status:
            return signed(self.desc.desc_status)
        d = out.contents
        d.Description = self.desc.name
        d.VendorId, d.DeviceId = self.desc.vendor, self.desc.device
        d.SubSysId, d.Revision = self.desc.subsys, self.desc.revision
        d.DedicatedVideoMemory = self.desc.memory
        d.SharedSystemMemory = 64 << 30
        d.AdapterLuid.HighPart, d.AdapterLuid.LowPart = self.desc.luid
        d.Flags = self.desc.flags
        return 0


class FakeFactory(ComObject):
    def __init__(self, adapters: list[FakeAdapter], endless: bool = False, null_at: int | None = None):
        self.adapters, self.endless, self.null_at = adapters, endless, null_at
        super().__init__({2: _Release(self._release), 12: _EnumAdapters1(self._enum)})

    def _enum(self, this, index, out) -> int:
        self.this_seen.append(this)
        if index == self.null_at:
            out[0] = None
            return 0
        if self.endless:
            index = index % len(self.adapters)
        elif index >= len(self.adapters):
            return signed(DXGI_ERROR_NOT_FOUND)
        adapter = self.adapters[index]
        adapter.refs += 1
        out[0] = adapter.address
        return 0


class FakeDxgi:
    """dxgi.dll: CreateDXGIFactory1 hands out `factory`."""

    def __init__(self, factory: FakeFactory | None, status: int = 0):
        self.factory, self.status = factory, status
        self.iids: list[bytes] = []

    def CreateDXGIFactory1(self, iid, out) -> int:
        self.iids.append(bytes(iid._obj))
        if self.status:
            return signed(self.status)
        out._obj.value = self.factory.address if self.factory is not None else None
        return 0


# --- kernel32 (storage queries) ---
def device_descriptor(product: str | None, vendor: str = "") -> bytes:
    """A STORAGE_DEVICE_DESCRIPTOR with the vendor and product ids after the 36-byte header (offset 0 = none)."""
    strings = b""
    offsets = []
    for text in (vendor, product):
        if text is None or text == "":
            offsets.append(0)
            continue
        offsets.append(36 + len(strings))
        strings += text.encode("ascii") + b"\0"
    header = bytearray(36)
    struct.pack_into("<II", header, 0, 36, 36 + len(strings))
    struct.pack_into("<II", header, 12, offsets[0], offsets[1])
    struct.pack_into("<I", header, 28, 17)  # BusTypeNvme
    return bytes(header) + strings


def temperature_descriptor(temperatures: list[int], warning: int = 0, critical: int = 0) -> bytes:
    """A STORAGE_TEMPERATURE_DATA_DESCRIPTOR: a 24-byte header (InfoCount at 12), then 16 bytes per sensor
    (Temperature, a signed short, at +2)."""
    data = bytearray(24 + 16 * len(temperatures))
    struct.pack_into("<IIhhH", data, 0, 2, len(data), critical, warning, len(temperatures))
    for i, t in enumerate(temperatures):
        struct.pack_into("<Hhhh", data, 24 + 16 * i, i, t, warning, 0)
    return bytes(data)


@dataclass
class Drive:
    device: bytes | None  # the StorageDeviceProperty answer (None: the query fails)
    temperature: bytes | None  # the StorageDeviceTemperatureProperty answer


@dataclass
class FakeKernel32:
    drives: dict[int, Drive]
    null_handle: bool = False
    opened: list[tuple] = field(default_factory=list)
    closed: list[int] = field(default_factory=list)
    queries: list[tuple[int, int]] = field(default_factory=list)  # (drive, property id)
    _handles: dict[int, int] = field(default_factory=dict)

    def CreateFileW(self, path, access, share, security, disposition, flags, template):
        self.opened.append((path, access, share, security, disposition, flags, template))
        index = int(path.removeprefix("\\\\.\\PhysicalDrive"))
        if index not in self.drives:
            return INVALID_HANDLE_VALUE
        if self.null_handle:
            return None
        handle = 0x200 + index * 4
        self._handles[handle] = index
        return handle

    def DeviceIoControl(self, handle, code, inbuf, insize, outbuf, outsize, returned, overlapped) -> int:
        assert code == IOCTL_STORAGE_QUERY_PROPERTY and overlapped is None
        query = inbuf._obj
        assert insize == sizeof(query) and query.QueryType == 0
        index = self._handles[handle]
        self.queries.append((index, query.PropertyId))
        drive = self.drives[index]
        answer = {STORAGE_DEVICE_PROPERTY: drive.device, STORAGE_DEVICE_TEMPERATURE_PROPERTY: drive.temperature}
        data = answer[query.PropertyId]
        if data is None:
            return 0
        data = data[:outsize]
        ctypes.memmove(outbuf, data, len(data))
        returned._obj.value = len(data)
        return 1

    def CloseHandle(self, handle) -> int:
        self.closed.append(handle)
        return 1
