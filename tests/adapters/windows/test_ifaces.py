"""Which adapters are hardware (adapters/windows/ifaces.py), over a fake iphlpapi that lays out MIB_IF_TABLE2 as
Windows does; and how PsutilNetwork uses the answer."""

from collections import namedtuple
from ctypes import addressof, c_ubyte, c_uint32, sizeof

import pytest

from system_monitor.adapters.system import PsutilNetwork
from system_monitor.adapters.windows import ifaces as I
from system_monitor.adapters.windows.ifaces import MIB_IF_ROW2, Interfaces

snicstats = namedtuple("snicstats", "isup duplex speed mtu flags")
snetio = namedtuple("snetio", "bytes_sent bytes_recv packets_sent packets_recv errin errout dropin dropout")


class FakeIphlpapi:
    """GetIfTable2 hands out a table it built (count, padding, rows); FreeMibTable records what was freed."""

    def __init__(self, rows: list[tuple[str, int]], status: int = 0, null: bool = False, count: int | None = None):
        size = I.TABLE_ROWS_OFFSET + max(1, len(rows)) * sizeof(MIB_IF_ROW2)
        self.buffer = (c_ubyte * size)()
        c_uint32.from_buffer(self.buffer, 0).value = len(rows) if count is None else count
        for i, (alias, flags) in enumerate(rows):
            row = MIB_IF_ROW2.from_buffer(self.buffer, I.TABLE_ROWS_OFFSET + i * sizeof(MIB_IF_ROW2))
            units = alias.encode("utf-16-le")
            for j in range(0, len(units), 2):
                row.Alias[j // 2] = units[j] | (units[j + 1] << 8)
            row.InterfaceAndOperStatusFlags = flags
        self.status, self.null = status, null
        self.calls, self.freed = 0, []

    def GetIfTable2(self, out) -> int:
        self.calls += 1
        out._obj.value = None if self.null else addressof(self.buffer)
        return self.status

    def FreeMibTable(self, table) -> None:
        self.freed.append(table.value)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


# Illustrative rows, not a recording: wired and Wi-Fi are hardware; WSL's and Hyper-V's switches and loopback are not
# (as read on the developer's PC); "office" (a WireGuard tunnel named after its peer) and "Ethernet 2" (an OpenVPN TAP
# adapter) stand for VPN adapters, assumed to be reported as not hardware (not verified: the developer's PC has no
# VPN; its "イーサネット 2" is Apple Mobile Device Ethernet, which Windows does mark as hardware). A filter row shares
# nothing with its adapter.
ROWS = [
    ("イーサネット", 0x01 | 0x04),
    ("Wi-Fi", 0x01),
    ("vEthernet (WSL (Hyper-V firewall))", 0x00),
    ("Loopback Pseudo-Interface 1", 0x00),
    ("office", 0x00),
    ("Ethernet 2", 0x00),
    ("イーサネット-WFP Native MAC Layer LightWeight Filter-0000", 0x02),
    ("", 0x01),
]


def test_the_row_has_its_windows_size_and_layout():
    assert sizeof(MIB_IF_ROW2) == 1352
    assert MIB_IF_ROW2.Alias.offset == 28 and MIB_IF_ROW2.InterfaceAndOperStatusFlags.offset == 1152
    assert MIB_IF_ROW2.TransmitLinkSpeed.offset == 1192 and MIB_IF_ROW2.OutQLen.offset == 1344


def test_hardware_by_alias_and_the_table_freed():
    lib = FakeIphlpapi(ROWS)
    interfaces = Interfaces(lambda: lib, Clock())
    assert interfaces.hardware("イーサネット") is True and interfaces.hardware("Wi-Fi") is True
    for virtual in ("vEthernet (WSL (Hyper-V firewall))", "Loopback Pseudo-Interface 1", "office", "Ethernet 2"):
        assert interfaces.hardware(virtual) is False
    assert interfaces.hardware("not listed") is None
    assert lib.freed == [addressof(lib.buffer)] and lib.calls == 1  # read once, freed once


def test_an_alias_is_hardware_when_any_of_its_rows_is():
    lib = FakeIphlpapi([("Ethernet", 0x00), ("Ethernet", 0x01), ("Ethernet", 0x00)])
    assert Interfaces(lambda: lib, Clock()).hardware("Ethernet") is True


def test_the_table_is_read_again_after_a_while():
    lib, clock = FakeIphlpapi(ROWS), Clock()
    interfaces = Interfaces(lambda: lib, clock)
    interfaces.hardware("Wi-Fi")
    clock.now = Interfaces.cache_seconds - 1
    interfaces.hardware("Wi-Fi")
    assert lib.calls == 1
    clock.now = Interfaces.cache_seconds
    interfaces.hardware("Wi-Fi")
    assert lib.calls == 2


@pytest.mark.parametrize("lib", [FakeIphlpapi(ROWS, status=87), FakeIphlpapi(ROWS, null=True)], ids=["error", "null"])
def test_a_failing_call_says_nothing(lib):
    assert Interfaces(lambda: lib, Clock()).hardware("Wi-Fi") is None
    assert lib.freed == []  # nothing was handed out


@pytest.mark.parametrize("error", [OSError("no iphlpapi"), AttributeError("WinDLL")])
def test_no_iphlpapi_says_nothing(error):
    def loader():
        raise error

    assert Interfaces(loader, Clock()).hardware("Wi-Fi") is None


def test_a_garbled_count_is_bounded():
    lib = FakeIphlpapi([("Wi-Fi", 0x01)], count=10**9)
    interfaces = Interfaces(lambda: lib, Clock())
    interfaces.max_rows = 1
    assert interfaces.hardware("Wi-Fi") is True


def test_text_stops_at_the_first_nul():
    row = MIB_IF_ROW2()
    for i, ch in enumerate("ab"):
        row.Alias[i] = ord(ch)
    row.Alias[3] = ord("z")
    assert I.text(row.Alias) == "ab"


class FakePsutil:
    def __init__(self, stats, counters):
        self.stats, self.counters = stats, counters

    def net_if_stats(self):
        return dict(self.stats)

    def net_io_counters(self, pernic=False):
        return dict(self.counters)


def test_all_adapters_follow_windows_hardware_flag_and_fall_back_to_the_name_filter():
    """A WireGuard tunnel named after its peer and OpenVPN's "Ethernet 2" pass the name filter, but Windows says
    they are virtual: left out of "All adapters". An adapter Windows does not report falls back to the filter."""
    names = ["イーサネット", "office", "Ethernet 2", "vEthernet (Default Switch)", "Unknown NIC"]
    stats = {n: snicstats(True, 2, 1000, 1500, "") for n in names}
    counters = {n: snetio(0, 0, 0, 0, 0, 0, 0, 0) for n in names}
    counters = {n: snetio(1000, 1000 * (i + 1), 0, 0, 0, 0, 0, 0) for i, n in enumerate(names)}
    later = {n: snetio(2000, 1000 * (i + 1) * 2, 0, 0, 0, 0, 0, 0) for i, n in enumerate(names)}
    interfaces = Interfaces(lambda: FakeIphlpapi(ROWS), Clock())

    def sum_of(hardware):
        ps, now = FakePsutil(stats, counters), [0.0]
        network = PsutilNetwork(ps, lambda: now[0], hardware=hardware)
        network.read("")
        ps.counters, now[0] = later, 1.0
        return network.read("").down_rate, network

    down, network = sum_of(interfaces.hardware)
    assert down == 1000 * (1 + 5)  # イーサネット and Unknown NIC (no flag: the name filter keeps it)
    assert {a.id for a in network.adapters()} == set(names)  # the menu still offers every adapter
    down, _ = sum_of(None)
    assert down == 1000 * (1 + 2 + 3 + 5)  # the name filter alone counts "office" and "Ethernet 2" too


def test_an_alias_not_in_the_table_reads_it_again_at_most_once_a_second():
    """A tunnel started a moment ago is not in the cached table: read it again at once, not after 10 s."""
    lib, clock = FakeIphlpapi(ROWS), Clock()
    interfaces = Interfaces(lambda: lib, clock)
    assert interfaces.hardware("Wi-Fi") is True and lib.calls == 1
    assert interfaces.hardware("new tunnel") is None and lib.calls == 1  # just read: not again within a second
    clock.now = Interfaces.miss_seconds
    assert interfaces.hardware("new tunnel") is None and lib.calls == 2  # a miss after a second: read again
    assert interfaces.hardware("Wi-Fi") is True and lib.calls == 2  # a hit does not
    clock.now += Interfaces.miss_seconds / 2
    interfaces.hardware("new tunnel")
    assert lib.calls == 2
