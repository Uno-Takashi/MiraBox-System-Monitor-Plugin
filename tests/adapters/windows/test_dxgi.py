"""The DXGI adapter list (adapters/windows/dxgi.py) over fake COM objects with real vtables."""

import uuid

import pytest

from system_monitor.adapters.windows.dxgi import (
    BASIC_RENDER_DRIVER,
    DXGI_ADAPTER_FLAG_SOFTWARE,
    GUID,
    VENDOR_MICROSOFT,
    VENDOR_NVIDIA,
    Dxgi,
    DxgiAdapter,
    IID_IDXGIFactory1,
)

from .fakes import E_FAIL, AdapterDesc, FakeAdapter, FakeDxgi, FakeFactory

GIB = 1 << 30
RTX = AdapterDesc("NVIDIA GeForce RTX 4090", VENDOR_NVIDIA, 0x2684, 24 * GIB, (0, 0x15F14))
IGPU = AdapterDesc("Intel(R) UHD Graphics 770 ", 0x8086, 0xA780, 128 << 20, (0, 0x16A00))
BASIC = AdapterDesc(BASIC_RENDER_DRIVER, VENDOR_MICROSOFT, 0x8C, 0, (0, 0x18DA9), flags=DXGI_ADAPTER_FLAG_SOFTWARE)
BASIC_NO_FLAG = AdapterDesc(BASIC_RENDER_DRIVER, VENDOR_MICROSOFT, 0x8C, 0, (0, 0x18DAA))


def setup(*descs: AdapterDesc, **factory_options) -> tuple[Dxgi, FakeDxgi, FakeFactory]:
    factory = FakeFactory([FakeAdapter(d) for d in descs], **factory_options)
    lib = FakeDxgi(factory)
    return Dxgi(lambda: lib), lib, factory


def test_lists_the_hardware_adapters_and_releases_everything():
    dxgi, lib, factory = setup(RTX, BASIC, IGPU, BASIC_NO_FLAG)
    assert dxgi.adapters() == [
        DxgiAdapter("NVIDIA GeForce RTX 4090", (0, 0x15F14), VENDOR_NVIDIA, 0x2684, 24 * GIB),
        DxgiAdapter("Intel(R) UHD Graphics 770", (0, 0x16A00), 0x8086, 0xA780, 128 << 20),
    ]
    assert lib.iids == [bytes(IID_IDXGIFactory1)]
    assert factory.refs == 0 and all(a.refs == 1 for a in factory.adapters)  # each one released after use
    assert set(factory.this_seen) == {factory.address}
    assert all(set(a.this_seen) == {a.address} for a in factory.adapters)


def test_a_failing_description_is_skipped():
    dxgi, _, factory = setup(AdapterDesc("broken", 1, 2, 3, (0, 1), desc_status=E_FAIL), RTX)
    assert [a.name for a in dxgi.adapters()] == [RTX.name]
    assert all(a.refs == 1 for a in factory.adapters)


def test_a_null_adapter_ends_the_list():
    dxgi, _, _ = setup(RTX, IGPU, null_at=1)
    assert [a.name for a in dxgi.adapters()] == [RTX.name]


def test_the_list_is_bounded():
    dxgi, _, factory = setup(RTX, endless=True)
    dxgi.max_adapters = 3
    assert len(dxgi.adapters()) == 3
    assert factory.refs == 0


def test_no_factory_gives_nothing():
    assert Dxgi(lambda: FakeDxgi(None, status=E_FAIL)).adapters() == []
    assert Dxgi(lambda: FakeDxgi(None)).adapters() == []  # S_OK but no object


@pytest.mark.parametrize("loader", [lambda: (_ for _ in ()).throw(OSError("dxgi.dll")), lambda: object()])
def test_no_dxgi_gives_nothing(loader):
    assert Dxgi(loader).adapters() == []


def test_the_library_is_loaded_once():
    loads = []
    factory = FakeFactory([FakeAdapter(RTX)])

    def loader():
        loads.append(1)
        return FakeDxgi(factory)

    dxgi = Dxgi(loader)
    dxgi.adapters()
    dxgi.adapters()
    assert loads == [1]


def test_ids_and_guids():
    """The saved id is the PCI identity (stable across restarts); the LUID id of earlier builds still matches."""
    rtx = DxgiAdapter("x", (0, 0x15F14), 0x10DE, 0x2684, 3, subsys_id=0x51001462, revision=0xA1)
    assert rtx.id == "dxgi:10DE:2684:51001462:A1"
    assert rtx.luid_id == "luid:00000000_00015F14"
    assert rtx.matches(rtx.id) and rtx.matches("luid:00000000_00015F14") and not rtx.matches("luid:00000000_00000001")
    assert DxgiAdapter("x", (0xFFFFFFFF, 1), 1, 2, 3).luid_id == "luid:FFFFFFFF_00000001"
    assert DxgiAdapter("x", (0, 1), 1, 2, 3, ordinal=1).id == "dxgi:0001:0002:00000000:00:1"
    text = "770aae78-f26f-4dba-a829-253c83d1b387"
    assert bytes(GUID.parse(text)) == uuid.UUID(text).bytes_le


def test_identical_cards_get_ordinals_in_dxgi_order():
    first = AdapterDesc("Radeon", 0x1002, 0x744C, 1 << 30, (0, 0x100), subsys=0x0E3A1002, revision=0xC8)
    second = AdapterDesc("Radeon", 0x1002, 0x744C, 1 << 30, (0, 0x200), subsys=0x0E3A1002, revision=0xC8)
    other = AdapterDesc("Radeon", 0x1002, 0x744C, 1 << 30, (0, 0x300), subsys=0x12345678, revision=0xC8)
    dxgi, _, _ = setup(first, other, second)
    assert [a.id for a in dxgi.adapters()] == [
        "dxgi:1002:744C:0E3A1002:C8",
        "dxgi:1002:744C:12345678:C8",
        "dxgi:1002:744C:0E3A1002:C8:1",
    ]
