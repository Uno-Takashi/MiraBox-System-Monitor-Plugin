"""Fakes of IOKit, CoreFoundation and the SMC for the tests of adapters/macos, which run on any system.

The fakes take the same ctypes arguments the C functions get (pointers by reference, string buffers, arrays) and
answer the way the frameworks do; the fake SMC reads the 80-byte request and writes the reply at the offsets of the
C struct `SMCKeyData_t`, so the marshalling and the layout are tested too. Not yet tested on a real Mac.

Leak checks: every CoreFoundation object a test creates must be released (`FakeCF.owned` ends empty) and every IOKit
object handed out must be released (`FakeIOKit.objects` ends empty).
"""

from __future__ import annotations

import ctypes
import struct
from typing import Any

from system_monitor.adapters.macos import iokit as iok
from system_monitor.adapters.macos.iokit import IOKit, Libraries

TASK = 0x103  # the fake mach_task_self()
IO_ERROR = 0xE00002BC  # kIOReturnError
NOT_PRIVILEGED = 0xE00002C1  # kIOReturnNotPrivileged


# --- SMC values as the SMC stores them ---
def flt(value: float) -> bytes:
    return struct.pack("<f", value)


def fpe2(value: float) -> bytes:
    return int(value * 4).to_bytes(2, "big")


def sp78(value: float) -> bytes:
    return int(round(value * 256)).to_bytes(2, "big", signed=True)


def ui8(value: int) -> bytes:
    return bytes([value])


def ui16(value: int) -> bytes:
    return value.to_bytes(2, "big")


def ui32(value: int) -> bytes:
    return value.to_bytes(4, "big")


def code(name: str) -> int:
    return int.from_bytes(name.encode("latin-1"), "big")


class FakeCF:
    """CoreFoundation objects as integer handles. Created ones (`owned`) must be released; borrowed ones (the
    entries of a dictionary) must not."""

    STRING, NUMBER, BOOLEAN, DICTIONARY, DATA, OTHER = 7, 22, 21, 18, 20, 99

    def __init__(self) -> None:
        self.objects: dict[int, Any] = {}
        self.owned: set[int] = set()
        self.next = 0x1000
        self.fail_create = False
        self.fail_cstring = False
        self.buffers: list[Any] = []

    def new(self, value: Any, owned: bool = True) -> int:
        self.next += 0x10
        self.objects[self.next] = value
        if owned:
            self.owned.add(self.next)
        return self.next

    def CFStringGetTypeID(self) -> int:
        return self.STRING

    def CFNumberGetTypeID(self) -> int:
        return self.NUMBER

    def CFBooleanGetTypeID(self) -> int:
        return self.BOOLEAN

    def CFDictionaryGetTypeID(self) -> int:
        return self.DICTIONARY

    def CFDataGetTypeID(self) -> int:
        return self.DATA

    def CFGetTypeID(self, ref: int) -> int:
        value = self.objects[ref]
        if isinstance(value, bool):
            return self.BOOLEAN
        if isinstance(value, int | float):
            return self.NUMBER
        if isinstance(value, str):
            return self.STRING
        if isinstance(value, dict):
            return self.DICTIONARY
        if isinstance(value, bytes):
            return self.DATA
        return self.OTHER

    def CFRelease(self, ref: int) -> None:
        assert ref in self.owned, f"CFRelease of an object that is not owned: {ref:#x}"
        self.owned.remove(ref)
        del self.objects[ref]

    def CFStringCreateWithCString(self, allocator: Any, text: bytes, encoding: int) -> int | None:
        assert allocator is None and encoding == iok.UTF8
        return None if self.fail_create else self.new(text.decode("utf-8"))

    def CFStringGetLength(self, ref: int) -> int:
        return len(self.objects[ref])

    def CFStringGetMaximumSizeForEncoding(self, length: int, encoding: int) -> int:
        assert encoding == iok.UTF8
        return length * 4

    def CFStringGetCString(self, ref: int, buffer: Any, size: int, encoding: int) -> int:
        if self.fail_cstring:
            return 0
        data = self.objects[ref].encode("utf-8")
        assert len(data) < size and encoding == iok.UTF8
        buffer.value = data
        return 1

    def CFNumberIsFloatType(self, ref: int) -> int:
        return int(isinstance(self.objects[ref], float))

    def CFNumberGetValue(self, ref: int, kind: int, out: Any) -> int:
        value = self.objects[ref]
        assert kind == (iok.NUMBER_FLOAT64 if isinstance(value, float) else iok.NUMBER_SINT64)
        out._obj.value = value
        return 1

    def CFBooleanGetValue(self, ref: int) -> int:
        return int(self.objects[ref])

    def CFDictionaryGetCount(self, ref: int) -> int:
        return len(self.objects[ref])

    def CFDictionaryGetKeysAndValues(self, ref: int, keys: Any, values: Any) -> None:
        for i, (key, value) in enumerate(self.objects[ref].items()):
            keys[i] = self.new(key, owned=False)
            values[i] = self.new(value, owned=False)

    def CFDataGetLength(self, ref: int) -> int:
        return len(self.objects[ref])

    def CFDataGetBytePtr(self, ref: int) -> int | None:
        data = self.objects[ref]
        if not data:
            return None
        buffer = ctypes.create_string_buffer(data, len(data))
        self.buffers.append(buffer)
        return ctypes.addressof(buffer)


class FakeSmc:
    """SMC keys (name -> (type, value bytes)) in the order the SMC lists them, with `#KEY` first.

    `failing`: keys (or, for the index command, indexes) whose call fails at the IOKit level; `results`:
    (command, key) -> the SMC's result byte instead of the answer.
    """

    def __init__(self, keys: dict[str, tuple[str, bytes]], key_count: bool = True) -> None:
        self.table: dict[str, tuple[str, bytes]] = {}
        if key_count:
            self.table["#KEY"] = ("ui32", ui32(len(keys) + 1))
        self.table.update(keys)
        self.commands: list[tuple[int, Any]] = []
        self.failing: set[Any] = set()
        self.results: dict[tuple[int, Any], int] = {}

    def answer(self, raw: bytes) -> tuple[int, bytes]:
        assert len(raw) == 80
        (key,) = struct.unpack_from("=I", raw, 0)
        size, data_type = struct.unpack_from("=II", raw, 28)
        command = raw[42]
        (index,) = struct.unpack_from("=I", raw, 44)
        assert command in (5, 8, 9), f"the SMC got command {command}, which is not a read"
        subject: Any = index if command == 8 else key.to_bytes(4, "big").decode("latin-1")
        self.commands.append((command, subject))
        if subject in self.failing:
            return IO_ERROR, b""
        out = bytearray(80)
        names = list(self.table)
        if (command, subject) in self.results:
            out[40] = self.results[command, subject]
        elif command == 8:
            if index < len(names):
                struct.pack_into("=I", out, 0, code(names[index]))
            else:
                out[40] = 0x84
        elif subject not in self.table:
            out[40] = 0x84  # kSMCKeyNotFound
        else:
            kind, value = self.table[subject]
            if command == 9:
                struct.pack_into("=IIB", out, 28, len(value), code(kind), 0x80)
            else:
                assert (size, data_type) == (len(value), code(kind)), "read with the wrong key info"
                out[48 : 48 + len(value)] = value
        return 0, bytes(out)

    def count(self, command: int) -> int:
        return sum(1 for c, _ in self.commands if c == command)


class Entry:
    """A registry entry: its name, properties and (for an SMC service) the SMC behind its user client."""

    def __init__(self, name: str, properties: dict[str, Any] | None = None, smc: FakeSmc | None = None) -> None:
        self.name, self.properties, self.smc = name, properties or {}, smc


class FakeIOKit:
    def __init__(self, cf: FakeCF, services: dict[str, list[Entry]] | None = None) -> None:
        self.cf = cf
        self.services = services or {}
        self.objects: dict[int, Any] = {}  # io_object_t -> Entry, or the pending entries of an iterator
        self.connections: dict[int, FakeSmc | None] = {}
        self.next = 0x3000
        self.no_matching = False
        self.match_status = 0
        self.name_status = 0
        self.open_status = 0
        self.call_status = 0
        self.opened: list[str] = []
        self.property_reads: list[tuple[str, str]] = []

    def _new(self, obj: Any) -> int:
        self.next += 4
        self.objects[self.next] = obj
        return self.next

    def IOServiceMatching(self, name: bytes) -> int | None:
        return None if self.no_matching else self.cf.new({"IOProviderClass": name.decode("ascii")})

    def IOServiceGetMatchingServices(self, port: int, matching: int, iterator: Any) -> int:
        assert port == iok.MAIN_PORT_DEFAULT
        class_name = self.cf.objects[matching]["IOProviderClass"]
        self.cf.CFRelease(matching)  # one reference is always consumed
        if self.match_status:
            return self.match_status
        iterator._obj.value = self._new(list(self.services.get(class_name, [])))
        return 0

    def IOIteratorNext(self, iterator: int) -> int:
        pending = self.objects[iterator]
        return self._new(pending.pop(0)) if pending else 0

    def IORegistryEntryGetName(self, entry: int, buffer: Any) -> int:
        if self.name_status:
            return self.name_status
        buffer.value = self.objects[entry].name.encode("utf-8")
        return 0

    def IORegistryEntryCreateCFProperty(self, entry: int, key: int, allocator: Any, options: int) -> int | None:
        assert allocator is None and options == 0
        item = self.objects[entry]
        name = self.cf.objects[key]
        self.property_reads.append((item.name, name))
        value = item.properties.get(name)
        return None if value is None else self.cf.new(value)

    def IOObjectRelease(self, obj: int) -> int:
        del self.objects[obj]  # KeyError: released twice, or never handed out
        return 0

    def IOServiceOpen(self, service: int, task: int, kind: int, connection: Any) -> int:
        assert task == TASK and kind == 0
        if self.open_status:
            return self.open_status
        entry = self.objects[service]
        self.opened.append(entry.name)
        self.next += 4
        self.connections[self.next] = entry.smc
        connection._obj.value = self.next
        return 0

    def IOServiceClose(self, connection: int) -> int:
        del self.connections[connection]
        return 0

    def IOConnectCallStructMethod(
        self, connection: int, selector: int, data: Any, size: int, out: Any, out_size: Any
    ) -> int:
        assert selector == 2 and size == 80 and out_size._obj.value == 80
        smc = self.connections[connection]
        assert smc is not None, "a call on a service that is not the SMC's"
        if self.call_status:
            return self.call_status
        status, answer = smc.answer(ctypes.string_at(ctypes.addressof(data._obj), size))
        if status == 0:
            ctypes.memmove(ctypes.addressof(out._obj), answer, 80)
        return status


def rig(services: dict[str, list[Entry]] | None = None) -> tuple[IOKit, FakeIOKit, FakeCF]:
    cf = FakeCF()
    io = FakeIOKit(cf, services)
    return IOKit(Libraries(io, cf, lambda: TASK)), io, cf


# --- an Apple silicon MacBook Pro (two fans) and an Intel iMac (one fan), as key tables ---
APPLE_KEYS = {
    "F0Ac": ("flt ", flt(1250.0)),
    "F0Mn": ("flt ", flt(1200.0)),
    "F1Ac": ("flt ", flt(0.0)),  # stands still
    "FNum": ("ui8 ", ui8(2)),
    "TC0P": ("flt ", flt(80.0)),  # an Intel name: not read on Apple silicon
    "Te05": ("flt ", flt(40.0)),
    "Tg05": ("flt ", flt(38.0)),
    "Tg0D": ("flt ", flt(42.0)),
    "Tp01": ("flt ", flt(45.0)),
    "Tp05": ("flt ", flt(55.0)),
    "Tp09": ("flt ", flt(0.0)),  # an idle sensor: left out of the mean
    "Tp0b": ("ioft", bytes(8)),  # a type that is not decoded: not listed
    "Ts0P": ("flt ", flt(33.0)),  # another family
}
APPLE_CPU = (40.0 + 45.0 + 55.0) / 3
APPLE_GPU = (38.0 + 42.0) / 2

INTEL_KEYS = {
    "F0Ac": ("fpe2", fpe2(1799.75)),
    "FNum": ("ui8 ", ui8(1)),
    "TC0D": ("sp78", sp78(52.0)),
    "TC0P": ("sp78", sp78(50.5)),
    "TG0P": ("sp78", sp78(45.25)),
    "Tp0P": ("sp78", sp78(30.0)),  # the power board on Intel: not the CPU
}


def apple_smc(keys: dict[str, tuple[str, bytes]] | None = None) -> tuple[FakeSmc, list[Entry]]:
    """Apple silicon lists several AppleSMC services; only the keys endpoint answers."""
    smc = FakeSmc(APPLE_KEYS if keys is None else keys)
    return smc, [Entry("AppleSMC"), Entry("AppleSMCKeysEndpoint", smc=smc)]
