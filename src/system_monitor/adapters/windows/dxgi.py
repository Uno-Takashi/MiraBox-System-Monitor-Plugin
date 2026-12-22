"""The display adapters through DXGI: names, LUIDs, vendor ids and dedicated memory. Reads only.

`CreateDXGIFactory1`, then `IDXGIFactory1::EnumAdapters1`, `IDXGIAdapter1::GetDesc1` and `Release`, called through
the COM vtables with plain ctypes (no comtypes, no type library). Software adapters ("Microsoft Basic Render
Driver") are left out. dxgi.dll is loaded on first use, never at import time; tests pass a fake factory function
whose objects carry real vtables of ctypes callbacks.
"""

from __future__ import annotations

import ctypes
import uuid
from collections.abc import Callable
from ctypes import POINTER, Structure, byref, c_long, c_size_t, c_ubyte, c_uint, c_uint16, c_uint32, c_ulong, c_void_p
from dataclasses import dataclass
from typing import Any

from .d3dkmt import LUID, Luid, luid_of

DXGI_ERROR_NOT_FOUND = 0x887A0002
DXGI_ADAPTER_FLAG_SOFTWARE = 0x2
VENDOR_NVIDIA = 0x10DE
VENDOR_MICROSOFT = 0x1414
BASIC_RENDER_DRIVER = "Microsoft Basic Render Driver"

# vtable slots: IUnknown 0-2, IDXGIObject 3-6, IDXGIFactory 7-11, IDXGIFactory1 12-13; IDXGIAdapter 7-9,
# IDXGIAdapter1 10.
_RELEASE = 2
_ENUM_ADAPTERS1 = 12
_GET_DESC1 = 10


class GUID(Structure):
    _fields_ = [("Data1", c_uint32), ("Data2", c_uint16), ("Data3", c_uint16), ("Data4", c_ubyte * 8)]

    @classmethod
    def parse(cls, text: str) -> GUID:
        u = uuid.UUID(text)
        return cls(u.time_low, u.time_mid, u.time_hi_version, (c_ubyte * 8)(*u.bytes[8:]))


IID_IDXGIFactory1 = GUID.parse("770aae78-f26f-4dba-a829-253c83d1b387")


class DXGI_ADAPTER_DESC1(Structure):
    _fields_ = [
        ("Description", ctypes.c_wchar * 128),
        ("VendorId", c_uint),
        ("DeviceId", c_uint),
        ("SubSysId", c_uint),
        ("Revision", c_uint),
        ("DedicatedVideoMemory", c_size_t),
        ("DedicatedSystemMemory", c_size_t),
        ("SharedSystemMemory", c_size_t),
        ("AdapterLuid", LUID),
        ("Flags", c_uint),
    ]


def load_dxgi() -> Any:  # pragma: no cover - Windows only (tests/adapters/windows/test_windows_live.py)
    lib = ctypes.WinDLL("dxgi")  # type: ignore[attr-defined]
    lib.CreateDXGIFactory1.argtypes = [POINTER(GUID), POINTER(c_void_p)]
    lib.CreateDXGIFactory1.restype = c_long
    return lib


# COM methods use stdcall on 32-bit Windows; on x64 (and in the tests on Linux) there is one calling convention.
_FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)


def _method(this: int, slot: int, restype: Any, *argtypes: Any) -> Callable[..., Any]:
    """Method `slot` of the COM object at `this`, bound to it."""
    vtable = ctypes.cast(c_void_p(this), POINTER(POINTER(c_void_p)))[0]
    function = _FUNCTYPE(restype, c_void_p, *argtypes)(vtable[slot])
    return lambda *args: function(this, *args)


def _release(this: int) -> None:
    _method(this, _RELEASE, c_ulong)()


def _failed(hr: int) -> bool:
    return hr < 0


DXGI_PREFIX = "dxgi:"
LUID_PREFIX = "luid:"


@dataclass(frozen=True)
class DxgiAdapter:
    name: str
    luid: Luid  # changes at every start of Windows and after a driver reset: never saved
    vendor_id: int
    device_id: int
    dedicated_memory: int  # bytes
    subsys_id: int = 0
    revision: int = 0
    ordinal: int = 0  # among adapters of the same model (two identical cards), in DXGI's order

    @property
    def id(self) -> str:
        """The id a setting stores, stable across restarts: the PCI ids, and an ordinal for identical cards."""
        base = f"{DXGI_PREFIX}{self.vendor_id:04X}:{self.device_id:04X}:{self.subsys_id:08X}:{self.revision:02X}"
        return f"{base}:{self.ordinal}" if self.ordinal else base

    @property
    def luid_id(self) -> str:
        """The id earlier builds stored ("luid:<high>_<low>"); still accepted while the LUID is the same."""
        high, low = self.luid
        return f"{LUID_PREFIX}{high:08X}_{low:08X}"

    def matches(self, gpu_id: str) -> bool:
        return gpu_id in (self.id, self.luid_id)


def is_software(desc: DXGI_ADAPTER_DESC1) -> bool:
    return bool(desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) or desc.Description == BASIC_RENDER_DRIVER


class Dxgi:
    """`adapters()` lists the hardware adapters in DXGI's order. Never raises: no DXGI gives []."""

    max_adapters = 32

    def __init__(self, loader: Callable[[], Any] = load_dxgi):
        self._loader = loader
        self._lib: Any = None

    def adapters(self) -> list[DxgiAdapter]:
        try:
            if self._lib is None:
                self._lib = self._loader()
            create = self._lib.CreateDXGIFactory1
        except (OSError, AttributeError):  # not Windows, or no DXGI 1.1
            return []
        factory = c_void_p()
        if _failed(create(byref(IID_IDXGIFactory1), byref(factory))) or not factory.value:
            return []
        found: list[DxgiAdapter] = []
        models: dict[tuple[int, int, int, int], int] = {}  # how many of each model came before (the ordinal)
        try:
            enum = _method(factory.value, _ENUM_ADAPTERS1, c_long, c_uint, POINTER(c_void_p))
            for index in range(self.max_adapters):
                adapter = c_void_p()
                if _failed(enum(index, byref(adapter))) or not adapter.value:
                    break  # DXGI_ERROR_NOT_FOUND after the last one
                try:
                    desc = DXGI_ADAPTER_DESC1()
                    get_desc = _method(adapter.value, _GET_DESC1, c_long, POINTER(DXGI_ADAPTER_DESC1))
                    if _failed(get_desc(byref(desc))) or is_software(desc):
                        continue
                    model = (desc.VendorId, desc.DeviceId, desc.SubSysId, desc.Revision)
                    ordinal = models.get(model, 0)
                    models[model] = ordinal + 1
                    found.append(
                        DxgiAdapter(
                            name=desc.Description.strip(),
                            luid=luid_of(desc.AdapterLuid),
                            vendor_id=desc.VendorId,
                            device_id=desc.DeviceId,
                            dedicated_memory=int(desc.DedicatedVideoMemory),
                            subsys_id=desc.SubSysId,
                            revision=desc.Revision,
                            ordinal=ordinal,
                        )
                    )
                finally:
                    _release(adapter.value)
        finally:
            _release(factory.value)
        return found
