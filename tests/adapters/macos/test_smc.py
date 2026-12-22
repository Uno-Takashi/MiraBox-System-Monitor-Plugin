"""The SMC reader (adapters/macos/smc.py) on a fake SMC that answers the 80-byte struct by its C offsets."""

import ctypes
import math

import pytest

from system_monitor.adapters.macos import smc as smc_module
from system_monitor.adapters.macos.iokit import IOKit
from system_monitor.adapters.macos.smc import Smc, SmcKeyData, SmcKeys, decode, fourcc, gpu_temperature, key_name
from system_monitor.domain.errors import NotAvailable, SourceOffline

from . import (
    APPLE_CPU,
    APPLE_GPU,
    INTEL_KEYS,
    IO_ERROR,
    NOT_PRIVILEGED,
    Entry,
    FakeSmc,
    apple_smc,
    flt,
    fpe2,
    rig,
    sp78,
    ui8,
    ui16,
    ui32,
)


def apple(keys=None):
    smc, entries = apple_smc(keys)
    io, fake, cf = rig({"AppleSMC": entries})
    return Smc(io, apple_silicon=True), smc, fake


def intel(keys=None):
    smc = FakeSmc(INTEL_KEYS if keys is None else keys)
    io, fake, _ = rig({"AppleSMC": [Entry("AppleSMC", smc=smc)]})
    return Smc(io, apple_silicon=False), smc, fake


def test_the_struct_has_the_c_layout():
    assert ctypes.sizeof(SmcKeyData) == 80
    offsets = {name: getattr(SmcKeyData, name).offset for name, _ in SmcKeyData._fields_}
    assert offsets == {
        "key": 0,
        "vers": 4,
        "p_limit_data": 12,
        "key_info": 28,
        "result": 40,
        "status": 41,
        "data8": 42,
        "data32": 44,
        "bytes": 48,
    }


def test_key_codes():
    assert fourcc("TC0P") == 0x54433050 and key_name(0x54433050) == "TC0P"
    assert key_name(fourcc("flt ")) == "flt "


def test_decode():
    assert decode("flt ", flt(45.5) + b"\xff") == 45.5  # little endian on Apple silicon
    assert decode("fpe2", fpe2(1799.75)) == 1799.75
    assert decode("sp78", sp78(50.5)) == 50.5
    assert decode("sp78", sp78(-2.0)) == -2.0
    assert decode("ui8 ", ui8(3)) == 3.0
    assert decode("ui16", ui16(0x1234)) == 0x1234
    assert decode("ui32", ui32(1500)) == 1500.0
    assert decode("ui32", ui32(1500)[:2]) is None  # too short
    assert decode("ioft", bytes(8)) is None  # not a type read here
    assert decode("flt ", flt(math.nan)) is None


def test_apple_silicon():
    smc, fake_smc, io = apple()
    reading = smc.read()
    assert reading.keys == SmcKeys(("Te05", "Tp01", "Tp05", "Tp09"), ("Tg05", "Tg0D"), ("F0Ac", "F1Ac"))
    assert reading.cpu == pytest.approx(APPLE_CPU) and reading.gpu == pytest.approx(APPLE_GPU)
    assert reading.fans == {"F0Ac": 1250.0, "F1Ac": 0.0}
    assert io.opened == ["AppleSMCKeysEndpoint"]  # not the first AppleSMC service
    assert io.objects == {}  # the services were released once the user client was open
    smc.close()
    smc.close()
    assert io.connections == {}


def test_keys_are_listed_once():
    smc, fake_smc, _ = apple()
    smc.read()
    listed, infos = fake_smc.count(8), fake_smc.count(9)
    assert listed == len(fake_smc.table)
    assert smc.keys() == smc.read().keys
    assert (fake_smc.count(8), fake_smc.count(9)) == (listed, infos)  # no new listing, key info cached


def test_only_what_was_asked_for():
    smc, fake_smc, _ = apple()
    reading = smc.read(cpu=False, fans=False)
    assert reading.cpu is None and reading.fans == {} and reading.gpu == pytest.approx(APPLE_GPU)
    read = [key for command, key in fake_smc.commands if command == 5]
    assert "Tp01" not in read and "F0Ac" not in read


def test_intel():
    smc, _, io = intel()
    reading = smc.read()
    assert reading.keys == SmcKeys(("TC0P", "TC0D"), ("TG0P",), ("F0Ac",))
    assert reading.cpu == pytest.approx((50.5 + 52.0) / 2) and reading.gpu == 45.25
    assert reading.fans == {"F0Ac": 1799.75}
    assert io.opened == ["AppleSMC"]


def test_default_architecture(monkeypatch):
    monkeypatch.setattr(smc_module.platform, "machine", lambda: "arm64")
    _, entries = apple_smc()
    io, _, _ = rig({"AppleSMC": entries})
    assert Smc(io).read().cpu == pytest.approx(APPLE_CPU)
    monkeypatch.setattr(smc_module.platform, "machine", lambda: "x86_64")
    _, entries = apple_smc()
    io, _, _ = rig({"AppleSMC": entries})
    assert Smc(io).read().keys.cpu == ("TC0P",)  # Intel names


def test_fanless_and_out_of_range():
    keys = {
        "Tp01": ("flt ", flt(131.0)),  # out of range
        "Tg05": ("flt ", flt(-1.0)),
        "FNum": ("ui8 ", ui8(1)),
        "F0Ac": ("flt ", flt(25000.0)),
    }
    smc, _, _ = apple(keys)
    reading = smc.read()
    assert reading.keys == SmcKeys(("Tp01",), ("Tg05",), ("F0Ac",))
    assert (reading.cpu, reading.gpu, reading.fans) == (None, None, {"F0Ac": None})
    air, _, _ = apple({"Tp01": ("flt ", flt(41.0))})  # a MacBook Air: no FNum
    assert air.read().keys == SmcKeys(("Tp01",), (), ())


def test_keys_that_cannot_be_read():
    keys = {
        "Tp01": ("flt ", flt(50.0)),
        "Tp03": ("flt ", b""),  # size 0
        "Tp04": ("flt ", bytes(40)),  # more than 32 bytes
        "Tp05": ("ui32", ui16(7)),  # fewer bytes than its type needs
        "Tp06": ("flt ", flt(70.0)),
        "Tp07": ("flt ", flt(80.0)),
        "Tp08": ("flt ", flt(90.0)),
        "FNum": ("ui8 ", ui8(2)),
        "F0Ac": ("flt ", flt(1000.0)),  # F1Ac missing
    }
    smc, fake_smc, _ = apple(keys)
    fake_smc.results[9, "Tp06"] = 0x85  # key info refused
    fake_smc.results[8, 6] = 0x84  # the SMC does not name index 6 ("Tp07")
    fake_smc.failing.add(7)  # nor index 7 ("Tp08"), at the IOKit level
    reading = smc.read()
    assert reading.keys == SmcKeys(("Tp01",), (), ("F0Ac",))
    assert reading.cpu == 50.0


def test_value_refused_after_listing():
    smc, fake_smc, _ = apple({"Tp01": ("flt ", flt(50.0)), "Tp02": ("flt ", flt(60.0))})
    smc.keys()
    fake_smc.results[5, "Tp02"] = 0x85
    assert smc.read().cpu == 50.0


def test_without_a_key_count():
    bare = FakeSmc({"TC0P": ("sp78", sp78(50.0))}, key_count=False)
    io, _, _ = rig({"AppleSMC": [Entry("AppleSMC", smc=bare)]})
    assert Smc(io, apple_silicon=False).read().keys == SmcKeys()


def test_opening_fails():
    io, _, _ = rig({})
    with pytest.raises(NotAvailable, match="no AppleSMC service"):
        Smc(io, apple_silicon=True).read()
    smc, _, fake = apple()
    fake.open_status = NOT_PRIVILEGED
    with pytest.raises(NotAvailable, match="did not open \\(0xe00002c1\\)"):
        smc.read()

    def loader(path):
        raise OSError("no IOKit")

    with pytest.raises(NotAvailable):
        Smc(IOKit(loader=loader), apple_silicon=True).read()


def test_offline_once_open():
    smc, fake_smc, fake = apple()
    assert smc.read().cpu == pytest.approx(APPLE_CPU)
    fake.call_status = IO_ERROR
    with pytest.raises(SourceOffline, match="stopped answering"):
        smc.read()
    assert fake.connections == {}  # dropped, to be opened again
    fake.call_status, fake.open_status = 0, IO_ERROR
    with pytest.raises(SourceOffline, match="did not open"):
        smc.read()
    fake.services["AppleSMC"] = []
    with pytest.raises(SourceOffline, match="no AppleSMC service"):
        smc.read()
    fake.open_status = 0
    _, fake.services["AppleSMC"] = apple_smc()
    assert smc.read().gpu == pytest.approx(APPLE_GPU)


def test_listing_fails_when_no_key_is_named():
    smc, fake_smc, fake = apple({"Tp01": ("flt ", flt(50.0))})
    fake_smc.failing.update({0, 1})
    with pytest.raises(SourceOffline, match="did not name any"):
        smc.read()
    assert fake.connections == {}
    fake_smc.failing.clear()
    assert smc.read().cpu == 50.0  # listed now (nothing was cached)


def test_a_garbled_key_count_is_capped(monkeypatch):
    monkeypatch.setattr(smc_module, "MAX_KEYS", 3)
    smc, fake_smc, _ = apple()
    fake_smc.table["#KEY"] = ("ui32", ui32(0xFFFFFFFF))
    smc.keys()
    assert fake_smc.count(8) == 3


def test_key_count_offline():
    smc, fake_smc, _ = apple()
    fake_smc.failing.add("#KEY")
    with pytest.raises(SourceOffline):
        smc.keys()


def test_never_writes():
    smc, _, _ = apple()
    with pytest.raises(ValueError, match="not a read"):
        smc._call(6, "F0Tg")


def test_gpu_temperature():
    assert gpu_temperature(None) is None
    smc, _, fake = apple()
    assert gpu_temperature(smc) == pytest.approx(APPLE_GPU)
    smc.close()
    fake.open_status = IO_ERROR
    assert gpu_temperature(smc) is None
