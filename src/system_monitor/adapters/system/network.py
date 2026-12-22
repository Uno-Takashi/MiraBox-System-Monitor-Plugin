"""Network rates through psutil's per-adapter counters.

"All adapters" means the physical ones that are up: loopback, virtual switches (Hyper-V, WSL, Docker, VMware,
VirtualBox) and tunnels are left out, so traffic between Windows and WSL is not counted twice. The menu still lists
every adapter that is up, so a virtual one (a VPN adapter) can be chosen on its own. Adapter names are
psutil's (on Windows the connection name, localised: "イーサネット"); they are shown in the property inspector, and
on the device only when they are plain ASCII.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from ...domain.errors import NotFound
from ...domain.rates import RateMeter
from ...domain.samples import AdapterInfo, NetworkSample

_VIRTUAL = re.compile(
    r"^(lo\d*|loopback.*|vethernet.*|veth.*|docker.*|br-.*|virbr.*|vmnet.*|vboxnet.*|utun\d*|awdl\d*|llw\d*|"
    r"bridge\d*|gif\d*|stf\d*|anpi\d*|ap\d+|tun\d*|tap\d*|wg\d*|tailscale.*|zt.*|isatap.*|teredo.*|"
    r"vmware.*|virtualbox.*|hyper-v.*|.*\(wsl.*|bluetooth.*|npcap.*)$",
    re.IGNORECASE,
)

ALL = ""


def is_virtual_adapter(name: str) -> bool:
    return bool(_VIRTUAL.match(name.strip()))


class PsutilNetwork:
    """`hardware(name)`: the platform's answer to "is this a hardware adapter?" (Windows: GetIfTable2), True, False
    or None (unknown: the name filter decides). Without it, only the name filter decides; it cannot know virtual
    adapters with ordinary names (a VPN tunnel named after its peer, OpenVPN's "Ethernet 2")."""

    def __init__(
        self,
        ps: Any = None,
        clock: Callable[[], float] = time.monotonic,
        hardware: Callable[[str], bool | None] | None = None,
    ):
        if ps is None:
            import psutil as ps
        self._ps = ps
        self._clock = clock
        self._hardware = hardware
        self._rates = RateMeter()
        self._last_names: list[str] | None = None

    def _physical(self, name: str) -> bool:
        flag = self._hardware(name) if self._hardware is not None else None
        return flag if flag is not None else not is_virtual_adapter(name)

    def _up(self) -> dict[str, Any]:
        return {name: s for name, s in self._ps.net_if_stats().items() if s.isup}

    def adapters(self) -> list[AdapterInfo]:
        """Every adapter that is up, virtual ones included (a VPN adapter can be chosen on its own); only the "All
        adapters" sum leaves the virtual ones out."""
        return [AdapterInfo(name, name) for name in sorted(self._up(), key=str.lower)]

    def read(self, adapter_id: str) -> NetworkSample:
        up = self._up()
        counters = self._ps.net_io_counters(pernic=True)
        now = self._clock()
        if adapter_id == ALL:
            names = [n for n in up if n in counters and self._physical(n)]
            adapter = AdapterInfo(ALL, "All adapters")
            link = sum(float(up[n].speed) for n in names if up[n].speed) or None
        else:
            if adapter_id not in counters:
                raise NotFound(f"network adapter {adapter_id} is not there")
            names = [adapter_id]
            adapter = AdapterInfo(adapter_id, adapter_id)
            stat = up.get(adapter_id)
            link = float(stat.speed) if stat is not None and stat.speed else None
        received = sum(counters[n].bytes_recv for n in names)
        sent = sum(counters[n].bytes_sent for n in names)
        key = adapter_id or "*"
        down = self._rates.rate(f"{key}:down", received, now)
        upload = self._rates.rate(f"{key}:up", sent, now)
        if adapter_id == ALL:
            if self._last_names is not None and set(names) != set(self._last_names):
                down = upload = None  # an adapter came or went: the sum jumped, start again
            self._last_names = names
        return NetworkSample(adapter=adapter, down_rate=down, up_rate=upload, link_mbps=link)
