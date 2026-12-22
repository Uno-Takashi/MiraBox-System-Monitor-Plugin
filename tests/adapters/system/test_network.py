"""PsutilNetwork and is_virtual_adapter (adapters/system/network.py): which adapters count, their rates and link
speed, with a fake psutil and a fake clock."""

from collections import namedtuple

import psutil
import pytest

from system_monitor.adapters.system import PsutilNetwork, is_virtual_adapter
from system_monitor.domain.errors import NotFound
from system_monitor.domain.samples import AdapterInfo, NetworkSample

MB = 10**6
snicstats = namedtuple("snicstats", "isup duplex speed mtu flags")  # psutil's net_if_stats() values
snetio = namedtuple("snetio", "bytes_sent bytes_recv packets_sent packets_recv errin errout dropin dropout")


def up(speed: int) -> snicstats:
    return snicstats(True, 2, speed, 1500, "up,broadcast,running,multicast")


def down() -> snicstats:
    return snicstats(False, 0, 0, 1500, "broadcast,multicast")


def io(sent: float, received: float) -> snetio:
    return snetio(sent, received, 0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize(
    "name",
    [
        # Windows (connection names, some localised)
        "vEthernet (WSL (Hyper-V firewall))",
        "vEthernet (Default Switch)",
        "vEthernet (External)",
        "Loopback Pseudo-Interface 1",
        "VMware Network Adapter VMnet8",
        "VirtualBox Host-Only Network",
        "Hyper-V Virtual Ethernet Adapter",
        "Bluetooth ネットワーク接続",
        "Bluetooth Network Connection",
        "Npcap Loopback Adapter",
        "isatap.{8D3A5A3C-0E43-4C6A-9E2C-4F1A3C8E1B2D}",
        "Teredo Tunneling Pseudo-Interface",
        "Tailscale",
        "Ethernet (WSL)",
        # macOS
        "lo0",
        "utun0",
        "utun12",
        "awdl0",
        "llw0",
        "bridge0",
        "gif0",
        "stf0",
        "anpi1",
        "ap1",
        # Linux
        "lo",
        "docker0",
        "br-3f2a6c1d9e8b",
        "veth1a2b3c4",
        "virbr0",
        "vmnet1",
        "vboxnet0",
        "tun0",
        "tap0",
        "wg0",
        "tailscale0",
        "ztr2qsmswx",  # ZeroTier
        " lo ",  # names are compared without surrounding blanks
    ],
)
def test_virtual_adapters(name):
    assert is_virtual_adapter(name)


@pytest.mark.parametrize(
    "name",
    [
        "Ethernet",
        "Ethernet 2",
        "イーサネット",
        "Wi-Fi",
        "Wi-Fi 2",
        "en0",
        "en7",
        "eth0",
        "enp3s0",
        "eno1",
        "wlan0",
        "wlp2s0",
    ],
)
def test_physical_adapters(name):
    assert not is_virtual_adapter(name)


class FakePsutil:
    def __init__(self, stats: dict[str, snicstats], counters: dict[str, snetio]):
        self.stats, self.counters = stats, counters
        self.pernic: list[bool] = []

    def net_if_stats(self) -> dict[str, snicstats]:
        return dict(self.stats)

    def net_io_counters(self, pernic: bool = False) -> dict[str, snetio]:
        self.pernic.append(pernic)
        return dict(self.counters)


class Clock:
    def __init__(self, now: float = 10.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


# A Windows PC: wired and Wi-Fi up, WSL's and Hyper-V's switches, loopback, a disconnected second port.
STATS = {
    "イーサネット": up(1000),
    "Wi-Fi": up(866),
    "vEthernet (WSL (Hyper-V firewall))": up(10000),
    "vEthernet (Default Switch)": up(10000),
    "Loopback Pseudo-Interface 1": up(1073),
    "Bluetooth ネットワーク接続": down(),
    "イーサネット 2": down(),
}
COUNTERS = {
    "イーサネット": io(1 * MB, 10 * MB),
    "Wi-Fi": io(0, 0),
    "vEthernet (WSL (Hyper-V firewall))": io(500 * MB, 500 * MB),
    "vEthernet (Default Switch)": io(0, 0),
    "Loopback Pseudo-Interface 1": io(0, 0),
    "Bluetooth ネットワーク接続": io(0, 0),
    "イーサネット 2": io(5 * MB, 5 * MB),
}


def make(stats=None, counters=None) -> tuple[PsutilNetwork, FakePsutil, Clock]:
    ps, clock = FakePsutil(dict(stats or STATS), dict(counters or COUNTERS)), Clock()
    return PsutilNetwork(ps, clock), ps, clock


def test_the_menu_lists_every_adapter_that_is_up_by_name():
    """Virtual adapters can be chosen on their own (a VPN adapter); only "All adapters" leaves them out."""
    network, _, _ = make()
    assert [a.id for a in network.adapters()] == [
        "Loopback Pseudo-Interface 1",
        "vEthernet (Default Switch)",
        "vEthernet (WSL (Hyper-V firewall))",
        "Wi-Fi",
        "イーサネット",
    ]


def test_all_adapters_sum_the_physical_ones():
    network, ps, clock = make()
    first = network.read("")
    assert first == NetworkSample(AdapterInfo("", "All adapters"), None, None, link_mbps=1000.0 + 866.0)
    assert ps.pernic == [True]
    ps.counters |= {
        "イーサネット": io(3 * MB, 40 * MB),
        "Wi-Fi": io(1 * MB, 2 * MB),
        "vEthernet (WSL (Hyper-V firewall))": io(900 * MB, 900 * MB),  # WSL's traffic is counted once, physically
        "イーサネット 2": io(50 * MB, 50 * MB),  # down: not counted
    }
    clock.now += 2.0
    assert network.read("") == NetworkSample(AdapterInfo("", "All adapters"), 16 * MB, 1.5 * MB, 1866.0)


def test_all_adapters_without_a_link_speed():
    network, _, _ = make({"en0": up(0), "utun3": up(0)}, {"en0": io(0, 0), "utun3": io(0, 0)})
    assert network.read("").link_mbps is None


def test_all_adapters_when_none_is_up():
    network, ps, clock = make({"lo0": up(0)}, {"lo0": io(0, 0)})
    network.read("")
    clock.now += 1.0
    assert network.read("") == NetworkSample(AdapterInfo("", "All adapters"), 0.0, 0.0, None)


def test_an_adapter_without_counters_is_left_out_of_the_sum():
    stats = {"eth0": up(1000), "eth1": up(100)}
    network, ps, clock = make(stats, {"eth0": io(0, 0)})
    assert network.read("").link_mbps == 1000.0


def test_one_adapter():
    network, ps, clock = make()
    assert network.read("Wi-Fi") == NetworkSample(AdapterInfo("Wi-Fi", "Wi-Fi"), None, None, 866.0)
    ps.counters["Wi-Fi"] = io(4 * MB, 8 * MB)
    clock.now += 4.0
    assert network.read("Wi-Fi") == NetworkSample(AdapterInfo("Wi-Fi", "Wi-Fi"), 2 * MB, 1 * MB, 866.0)


def test_one_adapter_and_all_adapters_have_their_own_rates():
    network, ps, clock = make()
    network.read("")
    network.read("イーサネット")
    ps.counters["イーサネット"] = io(2 * MB, 20 * MB)
    clock.now += 1.0
    assert network.read("イーサネット").down_rate == 10 * MB
    assert network.read("").down_rate == 10 * MB


def test_an_adapter_that_is_down_can_still_be_followed_without_a_link_speed_and_a_virtual_one_with_it():
    network, ps, clock = make()
    assert network.read("イーサネット 2").link_mbps is None
    wsl = "vEthernet (WSL (Hyper-V firewall))"
    assert network.read(wsl) == NetworkSample(AdapterInfo(wsl, wsl), None, None, 10000.0)


def test_an_adapter_with_a_zero_link_speed():
    network, _, _ = make({"en0": up(0)}, {"en0": io(0, 0)})
    assert network.read("en0").link_mbps is None


def test_an_adapter_that_is_not_there():
    network, _, _ = make()
    with pytest.raises(NotFound, match="Ethernet 3"):
        network.read("Ethernet 3")


def test_all_adapters_start_again_when_an_adapter_comes_or_goes():
    network, ps, clock = make()
    network.read("")
    clock.now += 1.0
    assert network.read("").down_rate == 0.0
    ps.stats["USB Ethernet"] = up(1000)  # plugged in with a counter that already ran
    ps.counters["USB Ethernet"] = io(700 * MB, 900 * MB)
    clock.now += 1.0
    assert network.read("") == NetworkSample(AdapterInfo("", "All adapters"), None, None, 2866.0)
    ps.counters["USB Ethernet"] = io(701 * MB, 903 * MB)
    clock.now += 1.0
    assert network.read("") == NetworkSample(AdapterInfo("", "All adapters"), 3 * MB, 1 * MB, 2866.0)
    ps.stats["Wi-Fi"] = down()  # disconnected
    clock.now += 1.0
    assert network.read("") == NetworkSample(AdapterInfo("", "All adapters"), None, None, 2000.0)
    clock.now += 1.0
    assert network.read("") == NetworkSample(AdapterInfo("", "All adapters"), 0.0, 0.0, 2000.0)


def test_a_counter_that_went_backwards_restarts_the_rates():
    network, ps, clock = make()
    network.read("イーサネット")
    ps.counters["イーサネット"] = io(0, 0)  # the adapter was reset
    clock.now += 1.0
    assert network.read("イーサネット").down_rate is None


def test_the_real_psutil_by_default():
    assert PsutilNetwork()._ps is psutil


def test_all_adapters_in_another_order_is_the_same_set():
    """psutil may list the same adapters in another order: the rates go on."""
    network, ps, clock = make()
    network.read("")
    ps.stats = dict(reversed(list(ps.stats.items())))
    ps.counters = {name: snetio(c.bytes_sent + 1000, c.bytes_recv + 2000, *c[2:]) for name, c in ps.counters.items()}
    clock.now += 1
    sample = network.read("")
    assert sample.down_rate is not None and sample.up_rate is not None
