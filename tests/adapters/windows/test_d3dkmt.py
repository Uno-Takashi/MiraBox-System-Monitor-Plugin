"""The D3DKMT adapter performance data (adapters/windows/d3dkmt.py) over a fake gdi32, with the probed layout."""

from ctypes import sizeof

import pytest

from system_monitor.adapters.windows.d3dkmt import (
    D3DKMT_ADAPTER_PERFDATA,
    D3DKMT_ADAPTERINFO,
    KMTQAITYPE_ADAPTERPERFDATA,
    LUID,
    AdapterPerf,
    D3dkmt,
    luid_of,
)

from .fakes import STATUS_INVALID_PARAMETER, FakeGdi32, KmtAdapter, perfdata

RTX = (0, 0x15F14)
SECOND = (0, 0x18DA9)


def probed() -> FakeGdi32:
    """The development PC: the RTX 4090 at idle (36.4 degC, fans stopped, 4.6 % power) and a second adapter that
    answered STATUS_INVALID_PARAMETER."""
    return FakeGdi32(
        [
            KmtAdapter(0x40000000, RTX, perfdata(fan_rpm=0, power=46, temperature=364)),
            KmtAdapter(0x40000040, SECOND, status=STATUS_INVALID_PARAMETER),
        ]
    )


def test_layout():
    assert sizeof(D3DKMT_ADAPTER_PERFDATA) == 64
    assert D3DKMT_ADAPTER_PERFDATA.FanRPM.offset == 48
    assert D3DKMT_ADAPTER_PERFDATA.Power.offset == 52
    assert D3DKMT_ADAPTER_PERFDATA.Temperature.offset == 56
    assert sizeof(D3DKMT_ADAPTERINFO) == 20


def test_reads_the_probed_values_and_closes_every_adapter():
    gdi = probed()
    assert D3dkmt(lambda: gdi).read() == {RTX: AdapterPerf(RTX, 36.4, 0.0, 4.6)}
    assert sorted(gdi.closed) == sorted(gdi.opened) == [0x40000000, 0x40000040]
    assert [(h, t, size, index) for h, t, size, index in gdi.queries] == [
        (0x40000000, KMTQAITYPE_ADAPTERPERFDATA, 64, 0),
        (0x40000040, KMTQAITYPE_ADAPTERPERFDATA, 64, 0),
    ]


def test_a_spinning_fan_and_a_driver_that_fills_nothing():
    gdi = FakeGdi32(
        [
            KmtAdapter(1, RTX, perfdata(fan_rpm=1450, power=812, temperature=671)),
            KmtAdapter(2, SECOND, perfdata(power=120)),  # no temperature: the fan's 0 is no reading either
            KmtAdapter(3, (0, 7), perfdata()),
        ]
    )
    assert D3dkmt(lambda: gdi).read() == {
        RTX: AdapterPerf(RTX, 67.1, 1450.0, 81.2),
        SECOND: AdapterPerf(SECOND, None, None, 12.0),
        (0, 7): AdapterPerf((0, 7)),
    }


def test_listing_failures_give_nothing():
    gdi = probed()
    gdi.enum_status = STATUS_INVALID_PARAMETER
    assert D3dkmt(lambda: gdi).read() == {}
    assert D3dkmt(lambda: FakeGdi32([])).read() == {}


def test_an_adapter_that_comes_between_the_calls():
    gdi = probed()
    gdi.appears = KmtAdapter(9, (0, 9), perfdata(temperature=300))
    assert D3dkmt(lambda: gdi).read() == {}
    assert gdi.opened == gdi.closed == []


def test_handles_are_closed_when_a_query_raises():
    gdi = probed()
    gdi.fail_query = RuntimeError("driver")
    with pytest.raises(RuntimeError):
        D3dkmt(lambda: gdi).read()
    assert sorted(gdi.closed) == [0x40000000, 0x40000040]


def test_no_gdi32_or_an_old_windows_gives_nothing():
    def missing():
        raise OSError("gdi32")

    assert D3dkmt(missing).read() == {}
    assert D3dkmt(lambda: object()).read() == {}  # no D3DKMTEnumAdapters2 before WDDM 2


def test_the_library_is_loaded_once():
    loads = []
    gdi = probed()

    def loader():
        loads.append(1)
        return gdi

    d3dkmt = D3dkmt(loader)
    d3dkmt.read()
    d3dkmt.read()
    assert loads == [1]


def test_luid_as_unsigned_numbers():
    assert luid_of(LUID(0x15F14, -1)) == (0xFFFFFFFF, 0x15F14)


def test_pci_addresses_and_every_adapter_closed():
    """KMTQAITYPE_ADAPTERADDRESS fills three UINTs (bus, device, function); an adapter that refuses is left out."""
    from system_monitor.adapters.windows.d3dkmt import D3DKMT_ADAPTERADDRESS, KMTQAITYPE_ADAPTERADDRESS

    assert sizeof(D3DKMT_ADAPTERADDRESS) == 12 and KMTQAITYPE_ADAPTERADDRESS == 6
    gdi = FakeGdi32(
        [
            KmtAdapter(1, RTX, perfdata(temperature=364), address=(1, 0, 0)),
            KmtAdapter(2, SECOND, perfdata()),  # no address: refused
            KmtAdapter(3, (0, 7), status=STATUS_INVALID_PARAMETER),
            # not on PCI: the development PC's second adapter answered like this
            KmtAdapter(4, (0, 0x18DA9), perfdata(), address=(0xFFFFFFFF, 0xFFFF, 0xFFFF)),
        ]
    )
    assert D3dkmt(lambda: gdi).addresses() == {RTX: (1, 0, 0)}
    assert [(h, t, size) for h, t, size, _ in gdi.queries] == [(1, 6, 12), (2, 6, 12), (3, 6, 12), (4, 6, 12)]
    assert sorted(gdi.closed) == [1, 2, 3, 4]
    assert D3dkmt(lambda: FakeGdi32([], enum_status=0xC0000001)).addresses() == {}
