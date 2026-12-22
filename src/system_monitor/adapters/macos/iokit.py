"""IOKit and CoreFoundation through ctypes: the few calls the macOS adapters need, loaded on first use.

Not tested on a Mac: the signatures follow Apple's headers (IOKit/IOKitLib.h, CoreFoundation/CF*.h,
mach/mach_init.h) and are unit-tested with a fake IOKit and CoreFoundation (tests/adapters/macos). Nothing is
loaded at import; a missing framework (any system but macOS) raises NotAvailable on the first call.

Only reading calls are bound: matching services, registry names and properties, opening a user client and the
struct call the SMC reader uses (which sends read commands only, see smc.py).
"""

from __future__ import annotations

import ctypes
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import (
    POINTER,
    byref,
    c_char_p,
    c_double,
    c_int32,
    c_int64,
    c_long,
    c_size_t,
    c_ubyte,
    c_uint32,
    c_ulong,
    c_void_p,
)
from dataclasses import dataclass
from typing import Any

from ...domain.errors import NotAvailable

IOKIT = "/System/Library/Frameworks/IOKit.framework/IOKit"
CORE_FOUNDATION = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
LIBSYSTEM = "/usr/lib/libSystem.B.dylib"

SUCCESS = 0  # KERN_SUCCESS, kIOReturnSuccess
MAIN_PORT_DEFAULT = 0  # kIOMainPortDefault (MACH_PORT_NULL)
NAME_SIZE = 128  # io_name_t
UTF8 = 0x08000100  # kCFStringEncodingUTF8
NUMBER_SINT64 = 4  # kCFNumberSInt64Type
NUMBER_FLOAT64 = 6  # kCFNumberFloat64Type

_STRING, _NUMBER, _BOOLEAN, _DICTIONARY, _DATA = "string", "number", "boolean", "dictionary", "data"


@dataclass(frozen=True)
class Libraries:
    iokit: Any
    cf: Any
    task_self: Callable[[], int]  # mach_task_self()


def _declare_iokit(io: Any) -> None:
    kern = c_int32  # kern_return_t / IOReturn
    port = c_uint32  # mach_port_t, io_object_t, io_iterator_t, io_connect_t
    io.IOServiceMatching.argtypes = [c_char_p]
    io.IOServiceMatching.restype = c_void_p  # CFMutableDictionaryRef
    io.IOServiceGetMatchingServices.argtypes = [port, c_void_p, POINTER(port)]
    io.IOServiceGetMatchingServices.restype = kern
    io.IOIteratorNext.argtypes = [port]
    io.IOIteratorNext.restype = port
    io.IORegistryEntryGetName.argtypes = [port, c_char_p]
    io.IORegistryEntryGetName.restype = kern
    io.IORegistryEntryCreateCFProperty.argtypes = [port, c_void_p, c_void_p, c_uint32]
    io.IORegistryEntryCreateCFProperty.restype = c_void_p  # CFTypeRef (retained)
    io.IOObjectRelease.argtypes = [port]
    io.IOObjectRelease.restype = kern
    io.IOServiceOpen.argtypes = [port, port, c_uint32, POINTER(port)]
    io.IOServiceOpen.restype = kern
    io.IOServiceClose.argtypes = [port]
    io.IOServiceClose.restype = kern
    io.IOConnectCallStructMethod.argtypes = [port, c_uint32, c_void_p, c_size_t, c_void_p, POINTER(c_size_t)]
    io.IOConnectCallStructMethod.restype = kern


def _declare_cf(cf: Any) -> None:
    type_id, index, boolean = c_ulong, c_long, c_ubyte  # CFTypeID, CFIndex, Boolean
    for name in ("CFStringGetTypeID", "CFNumberGetTypeID", "CFBooleanGetTypeID", "CFDictionaryGetTypeID"):
        getattr(cf, name).argtypes = []
        getattr(cf, name).restype = type_id
    cf.CFDataGetTypeID.argtypes = []
    cf.CFDataGetTypeID.restype = type_id
    cf.CFGetTypeID.argtypes = [c_void_p]
    cf.CFGetTypeID.restype = type_id
    cf.CFRelease.argtypes = [c_void_p]
    cf.CFRelease.restype = None
    cf.CFStringCreateWithCString.argtypes = [c_void_p, c_char_p, c_uint32]
    cf.CFStringCreateWithCString.restype = c_void_p
    cf.CFStringGetLength.argtypes = [c_void_p]
    cf.CFStringGetLength.restype = index
    cf.CFStringGetMaximumSizeForEncoding.argtypes = [index, c_uint32]
    cf.CFStringGetMaximumSizeForEncoding.restype = index
    cf.CFStringGetCString.argtypes = [c_void_p, c_char_p, index, c_uint32]
    cf.CFStringGetCString.restype = boolean
    cf.CFNumberIsFloatType.argtypes = [c_void_p]
    cf.CFNumberIsFloatType.restype = boolean
    cf.CFNumberGetValue.argtypes = [c_void_p, index, c_void_p]  # CFNumberType is a CFIndex
    cf.CFNumberGetValue.restype = boolean
    cf.CFBooleanGetValue.argtypes = [c_void_p]
    cf.CFBooleanGetValue.restype = boolean
    cf.CFDictionaryGetCount.argtypes = [c_void_p]
    cf.CFDictionaryGetCount.restype = index
    cf.CFDictionaryGetKeysAndValues.argtypes = [c_void_p, POINTER(c_void_p), POINTER(c_void_p)]
    cf.CFDictionaryGetKeysAndValues.restype = None
    cf.CFDataGetLength.argtypes = [c_void_p]
    cf.CFDataGetLength.restype = index
    cf.CFDataGetBytePtr.argtypes = [c_void_p]
    cf.CFDataGetBytePtr.restype = c_void_p


def _port_variable(system: Any) -> Any:
    return c_uint32.in_dll(system, "mach_task_self_")


def _task_self(system: Any) -> Callable[[], int]:
    """mach_task_self(): in C a macro that reads the variable `mach_task_self_` (what Stats uses); the function
    of the same name, which actop calls through ctypes, is the fallback."""
    try:
        variable = _port_variable(system)
    except (ValueError, TypeError, AttributeError):  # no such symbol
        function = system.mach_task_self
        function.argtypes = []
        function.restype = c_uint32
        return lambda: int(function())
    return lambda: int(variable.value)


def load_libraries(loader: Callable[[str], Any] = ctypes.CDLL) -> Libraries:
    """IOKit, CoreFoundation and libSystem with the signatures of the calls used here."""
    try:
        io, cf, system = loader(IOKIT), loader(CORE_FOUNDATION), loader(LIBSYSTEM)
    except OSError as e:
        raise NotAvailable(f"IOKit is not available: {e}") from e
    _declare_iokit(io)
    _declare_cf(cf)
    return Libraries(io, cf, _task_self(system))


class IOKit:
    """The calls on top of the libraries, which are loaded on the first one (thread-safe)."""

    def __init__(self, libraries: Libraries | None = None, loader: Callable[[str], Any] = ctypes.CDLL):
        self._libraries = libraries
        self._loader = loader
        self._types: dict[int, str] = {}
        self._lock = threading.Lock()

    @property
    def libs(self) -> Libraries:
        with self._lock:
            if self._libraries is None:
                self._libraries = load_libraries(self._loader)
            if not self._types:
                cf = self._libraries.cf
                self._types = {
                    cf.CFStringGetTypeID(): _STRING,
                    cf.CFNumberGetTypeID(): _NUMBER,
                    cf.CFBooleanGetTypeID(): _BOOLEAN,
                    cf.CFDictionaryGetTypeID(): _DICTIONARY,
                    cf.CFDataGetTypeID(): _DATA,
                }
            return self._libraries

    # --- registry ---
    @contextmanager
    def matching(self, class_name: str) -> Iterator[list[int]]:
        """The services of `class_name` (and its subclasses), released when the block ends."""
        io = self.libs.iokit
        entries = []
        matching = io.IOServiceMatching(class_name.encode("ascii"))
        iterator = c_uint32(0)
        # IOServiceGetMatchingServices consumes the matching dictionary whatever it returns: no CFRelease.
        if matching and io.IOServiceGetMatchingServices(MAIN_PORT_DEFAULT, matching, byref(iterator)) == SUCCESS:
            try:
                while entry := io.IOIteratorNext(iterator.value):
                    entries.append(entry)
            finally:
                io.IOObjectRelease(iterator.value)
        try:
            yield entries
        finally:
            for entry in entries:
                io.IOObjectRelease(entry)

    def name(self, entry: int) -> str:
        """The registry entry's name ("AppleSMCKeysEndpoint"), "" when IOKit does not tell."""
        buffer = ctypes.create_string_buffer(NAME_SIZE)
        if self.libs.iokit.IORegistryEntryGetName(entry, buffer) != SUCCESS:
            return ""
        return buffer.value.decode("utf-8", "replace")

    def read_property(self, entry: int, key: str) -> Any:
        """A property of a registry entry as Python values (dict, str, int, float, bool, bytes), None when the entry
        has no such property."""
        libs = self.libs
        name = libs.cf.CFStringCreateWithCString(None, key.encode("utf-8"), UTF8)
        if not name:
            return None
        try:
            ref = libs.iokit.IORegistryEntryCreateCFProperty(entry, name, None, 0)
        finally:
            libs.cf.CFRelease(name)
        if not ref:
            return None
        try:
            return self.to_python(ref)
        finally:
            libs.cf.CFRelease(ref)

    # --- CoreFoundation values (borrowed: the caller keeps ownership of `ref`) ---
    def to_python(self, ref: int | None) -> Any:
        """A CFString, CFNumber, CFBoolean, CFData or CFDictionary of those as a Python value; anything else
        (arrays, dates) as None."""
        if not ref:
            return None
        cf = self.libs.cf
        kind = self._types.get(cf.CFGetTypeID(ref))
        if kind == _STRING:
            return self._string(ref)
        if kind == _NUMBER:
            if cf.CFNumberIsFloatType(ref):
                real = c_double(0.0)
                cf.CFNumberGetValue(ref, NUMBER_FLOAT64, byref(real))
                return real.value
            whole = c_int64(0)
            cf.CFNumberGetValue(ref, NUMBER_SINT64, byref(whole))  # false (lossy) only past 2**63: keep the value
            return whole.value
        if kind == _BOOLEAN:
            return bool(cf.CFBooleanGetValue(ref))
        if kind == _DATA:
            size = cf.CFDataGetLength(ref)
            pointer = cf.CFDataGetBytePtr(ref)
            return ctypes.string_at(pointer, size) if pointer and size > 0 else b""
        if kind == _DICTIONARY:
            return self._dictionary(ref)
        return None

    def _string(self, ref: int) -> str | None:
        cf = self.libs.cf
        size = cf.CFStringGetMaximumSizeForEncoding(cf.CFStringGetLength(ref), UTF8) + 1
        buffer = ctypes.create_string_buffer(size)
        if not cf.CFStringGetCString(ref, buffer, size, UTF8):
            return None
        return buffer.value.decode("utf-8", "replace")

    def _dictionary(self, ref: int) -> dict[str, Any]:
        cf = self.libs.cf
        count = cf.CFDictionaryGetCount(ref)
        if count <= 0:
            return {}
        keys, values = (c_void_p * count)(), (c_void_p * count)()
        cf.CFDictionaryGetKeysAndValues(ref, keys, values)
        result = {}
        for key, value in zip(keys, values, strict=True):
            name = self.to_python(key)
            if isinstance(name, str):  # registry dictionaries have string keys
                result[name] = self.to_python(value)
        return result

    # --- user clients ---
    def open(self, service: int) -> tuple[int, int]:
        """IOServiceOpen(service, mach_task_self(), 0): (status, connection)."""
        libs = self.libs
        connection = c_uint32(0)
        status = libs.iokit.IOServiceOpen(service, libs.task_self(), 0, byref(connection))
        return status, connection.value

    def close(self, connection: int) -> None:
        self.libs.iokit.IOServiceClose(connection)

    def call_struct(self, connection: int, selector: int, data: Any, out: Any) -> int:
        """IOConnectCallStructMethod with `data` in and `out` back (ctypes structures of the same size): the status."""
        size = c_size_t(ctypes.sizeof(out))
        return self.libs.iokit.IOConnectCallStructMethod(
            connection, selector, byref(data), ctypes.sizeof(data), byref(out), byref(size)
        )
