"""The IOKit and CoreFoundation layer (adapters/macos/iokit.py) on the fakes."""

import ctypes
import sys

import pytest

from system_monitor.adapters.macos import iokit as iok
from system_monitor.adapters.macos.iokit import IOKit, load_libraries
from system_monitor.domain.errors import NotAvailable

from . import IO_ERROR, Entry, rig


class FakeFunction:
    argtypes = None
    restype = None

    def __call__(self):
        return 0x203


class FakeLibrary:
    def __init__(self, path):
        self.path = path
        self.functions = {}

    def __getattr__(self, name):
        return self.functions.setdefault(name, FakeFunction())


def test_load_libraries_declares_the_signatures():
    loaded = []

    def loader(path):
        loaded.append(path)
        return FakeLibrary(path)

    libs = load_libraries(loader)
    assert loaded == [iok.IOKIT, iok.CORE_FOUNDATION, iok.LIBSYSTEM]
    assert len(libs.iokit.IOConnectCallStructMethod.argtypes) == 6
    assert libs.iokit.IOIteratorNext.restype is ctypes.c_uint32
    assert libs.cf.CFRelease.restype is None and libs.cf.CFGetTypeID.restype is ctypes.c_ulong
    assert libs.task_self() == 0x203  # no `mach_task_self_` variable in the fake: the function
    io = IOKit(loader=loader)
    assert io.libs is io.libs and len(loaded) == 6


def test_task_self_reads_the_variable(monkeypatch):
    monkeypatch.setattr(iok, "_port_variable", lambda system: ctypes.c_uint32(0x107))
    assert load_libraries(FakeLibrary).task_self() == 0x107


def test_without_iokit():
    def loader(path):
        raise OSError(f"{path}: cannot open shared object file")

    with pytest.raises(NotAvailable, match="IOKit is not available"):
        IOKit(loader=loader).name(1)


@pytest.mark.skipif(sys.platform == "darwin", reason="IOKit is there on a Mac")
def test_the_real_loader_needs_a_mac():
    with pytest.raises(NotAvailable):
        IOKit().name(1)


def test_matching_lists_the_services_and_releases_them():
    io, fake, cf = rig({"IOAccelerator": [Entry("AGXAcceleratorG14X"), Entry("AGXFirmware")]})
    with io.matching("IOAccelerator") as entries:
        assert [io.name(e) for e in entries] == ["AGXAcceleratorG14X", "AGXFirmware"]
    with io.matching("AppleSMC") as entries:
        assert entries == []
    assert fake.objects == {} and cf.owned == set()


def test_matching_when_iokit_refuses():
    io, fake, cf = rig({"AppleSMC": [Entry("AppleSMC")]})
    fake.no_matching = True
    with io.matching("AppleSMC") as entries:
        assert entries == []
    fake.no_matching, fake.match_status = False, IO_ERROR
    with io.matching("AppleSMC") as entries:
        assert entries == []
    assert fake.objects == {} and cf.owned == set()  # the matching dictionary was consumed, not leaked


def test_name_refused():
    io, fake, _ = rig({"AppleSMC": [Entry("AppleSMC")]})
    fake.name_status = IO_ERROR
    with io.matching("AppleSMC") as entries:
        assert io.name(entries[0]) == ""


STATISTICS = {
    "Device Utilization %": 37,
    "Alloc system memory": 2**40,
    "Average Frame Rate": 59.5,
    "Powered": True,
    "Idle": False,
    "Name": "AGX",
    "Blob": b"\x01\x02",
    "Empty": b"",
    "Clients": [1, 2],  # an array: not converted
    "Nested": {"a": 1, 7: "number key"},  # a key that is not a string: left out
    "Nothing": {},
}


def test_read_property_converts_core_foundation_values():
    io, fake, cf = rig({"IOAccelerator": [Entry("AGX", {"PerformanceStatistics": STATISTICS, "model": "Apple M2"})]})
    with io.matching("IOAccelerator") as (entry,):
        stats = io.read_property(entry, "PerformanceStatistics")
        assert io.read_property(entry, "model") == "Apple M2"
        assert io.read_property(entry, "gpu-core-count") is None
    assert stats == STATISTICS | {"Clients": None, "Nested": {"a": 1}}
    assert type(stats["Device Utilization %"]) is int and stats["Powered"] is True
    assert fake.objects == {} and cf.owned == set()  # the key string and the property released
    assert io.to_python(None) is None


def test_read_property_when_strings_fail():
    io, _, cf = rig({"IOAccelerator": [Entry("AGX", {"model": "Apple M2", "stats": {"x": 1}})]})
    with io.matching("IOAccelerator") as (entry,):
        cf.fail_cstring = True
        assert io.read_property(entry, "model") is None
        assert io.read_property(entry, "stats") == {}  # no key could be read
        cf.fail_cstring, cf.fail_create = False, True
        assert io.read_property(entry, "model") is None
    assert cf.owned == set()
