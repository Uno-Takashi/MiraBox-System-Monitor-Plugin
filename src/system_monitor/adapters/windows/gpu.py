"""GPUs on Windows: NVIDIA through NVML, every other adapter through DXGI, PDH and D3DKMT.

- NVIDIA ("nvml:<uuid>"): NvmlGpus. When NVML gives the fan only in percent, D3DKMT's fan rpm is added, matched
  by vendor id when there is exactly one NVIDIA GPU (and one NVIDIA DXGI adapter); otherwise it is left out.
- Others ("dxgi:<vendor>:<device>:<subsystem>:<revision>[:<ordinal>]", stable across restarts: identical cards are
  numbered by PCI bus, device and function from D3DKMT, so moving the main display does not swap them; the
  "luid:<high>_<low>" ids of earlier builds are still accepted while the LUID is the same): the name, LUID and
  dedicated memory from DXGI, from a list read again every 30 s and at once when the counters no longer know the
  cached LUID (it changes at every start of Windows and after a driver reset); usage like Task Manager from
  PDH "GPU Engine(*)\\Utilization Percentage" (per adapter, the instances of each engine type are summed and the
  busiest type counts); memory in use from "GPU Adapter Memory(*)\\Dedicated Usage"; temperature and fan rpm from
  D3DKMT. An NVIDIA adapter is listed this way too when NVML is not there.

"" is the first GPU: NVIDIA first, else the adapter with the most dedicated memory (the discrete one).
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ...application.ports import GpuGateway
from ...domain.errors import NotAvailable, NotFound
from ...domain.samples import GpuInfo, GpuSample
from ..nvidia.nvml import PREFIX as NVML_PREFIX
from ..nvidia.nvml import NvmlGpus
from .d3dkmt import AdapterPerf, D3dkmt, Luid, PciAddress, load_gdi32
from .dxgi import DXGI_PREFIX, LUID_PREFIX, VENDOR_NVIDIA, Dxgi, DxgiAdapter, load_dxgi
from .pdh import Counter, CounterSet, load_pdh

GPU_COUNTERS = (
    Counter("engine", "\\GPU Engine(*)\\Utilization Percentage", rate=True, nocap=True),
    Counter("dedicated", "\\GPU Adapter Memory(*)\\Dedicated Usage"),
)

_ENGINE = re.compile(r"luid_0x([0-9A-Fa-f]+)_0x([0-9A-Fa-f]+)_phys_\d+_eng_\d+_engtype_(.*)$")
_ADAPTER_MEMORY = re.compile(r"luid_0x([0-9A-Fa-f]+)_0x([0-9A-Fa-f]+)")


def by_pci_address(adapters: list[DxgiAdapter], addresses: dict[Luid, PciAddress]) -> list[DxgiAdapter]:
    """Identical cards (same vendor, device, subsystem and revision) numbered by their PCI bus, device and function,
    so their ids do not depend on DXGI's order (the card driving the main display comes first). A group with a card
    whose address is unknown keeps DXGI's numbering."""
    groups: dict[tuple[int, int, int, int], list[DxgiAdapter]] = {}
    for a in adapters:
        groups.setdefault((a.vendor_id, a.device_id, a.subsys_id, a.revision), []).append(a)
    renumbered: dict[Luid, DxgiAdapter] = {}
    for members in groups.values():
        if len(members) > 1 and all(a.luid in addresses for a in members):
            for ordinal, a in enumerate(sorted(members, key=lambda a: addresses[a.luid])):
                renumbered[a.luid] = replace(a, ordinal=ordinal)
    return [renumbered.get(a.luid, a) for a in adapters]


def engine_usage(instances: dict[str, float]) -> dict[Luid, float]:
    """Task Manager's GPU usage per adapter: the instances of each engine type summed, the busiest type taken,
    capped at 100."""
    per_type: dict[tuple[Luid, str], float] = {}
    for name, value in instances.items():
        m = _ENGINE.search(name)
        if m:
            key = ((int(m.group(1), 16), int(m.group(2), 16)), m.group(3))
            per_type[key] = per_type.get(key, 0.0) + value
    usage: dict[Luid, float] = {}
    for (luid, _), total in per_type.items():
        usage[luid] = max(usage.get(luid, 0.0), min(100.0, total))
    return usage


def dedicated_usage(instances: dict[str, float]) -> dict[Luid, int]:
    """Bytes of dedicated memory in use per adapter (summed over its physical parts)."""
    used: dict[Luid, int] = {}
    for name, value in instances.items():
        m = _ADAPTER_MEMORY.search(name)
        if m:
            luid = (int(m.group(1), 16), int(m.group(2), 16))
            used[luid] = used.get(luid, 0) + int(value)
    return used


class WindowsGpus:
    """A GpuGateway over NVML (NVIDIA) and DXGI + PDH + D3DKMT (any vendor). Each part fails soft."""

    cache_seconds = 30.0  # the DXGI adapter list is read again at most this often

    def __init__(
        self,
        nvml: GpuGateway | None = None,
        dxgi: Dxgi | None = None,
        counters: CounterSet | None = None,
        d3dkmt: D3dkmt | None = None,
        clock: Callable[[], float] = time.monotonic,
        pdh_loader: Callable[[], Any] = load_pdh,
        dxgi_loader: Callable[[], Any] = load_dxgi,
        gdi32_loader: Callable[[], Any] = load_gdi32,
    ):
        self._nvml = nvml if nvml is not None else NvmlGpus(clock=clock)
        self._dxgi = dxgi if dxgi is not None else Dxgi(dxgi_loader)
        self._counters = counters if counters is not None else CounterSet(GPU_COUNTERS, pdh_loader, clock)
        self._d3dkmt = d3dkmt if d3dkmt is not None else D3dkmt(gdi32_loader)
        self._clock = clock
        self._lock = threading.Lock()
        self._cache: tuple[float, list[DxgiAdapter]] | None = None

    # --- the parts, each failing soft ---
    def _adapters(self, refresh: bool = False) -> list[DxgiAdapter]:
        """The DXGI adapters, the one with the most dedicated memory first."""
        with self._lock:
            now = self._clock()
            if not refresh and self._cache is not None and now - self._cache[0] < self.cache_seconds:
                return self._cache[1]
            try:
                listed = self._dxgi.adapters()
            except Exception:
                listed = []
            listed = sorted(by_pci_address(listed, self._addresses()), key=lambda a: -a.dedicated_memory)
            self._cache = (now, listed)
            return listed

    def _nvidia(self) -> list[GpuInfo]:
        try:
            return self._nvml.gpus()
        except Exception:
            return []

    def _others(self, nvidia: list[GpuInfo], refresh: bool = False) -> list[DxgiAdapter]:
        """The adapters read through DXGI: all but NVIDIA's when NVML covers those."""
        adapters = self._adapters(refresh)
        return [a for a in adapters if not (nvidia and a.vendor_id == VENDOR_NVIDIA)]

    def _addresses(self) -> dict[Luid, PciAddress]:
        try:
            return self._d3dkmt.addresses()
        except Exception:
            return {}

    def _perf(self) -> dict[Luid, AdapterPerf]:
        try:
            return self._d3dkmt.read()
        except Exception:
            return {}

    # --- the gateway ---
    def gpus(self) -> list[GpuInfo]:
        nvidia = self._nvidia()
        return nvidia + [GpuInfo(a.id, a.name) for a in self._others(nvidia)]

    def read(self, gpu_id: str) -> GpuSample:
        nvidia = self._nvidia()
        if gpu_id.startswith(NVML_PREFIX) or (not gpu_id and nvidia):
            return self._read_nvidia(gpu_id, nvidia)
        if gpu_id and not gpu_id.startswith((DXGI_PREFIX, LUID_PREFIX)):
            raise NotFound(f"GPU {gpu_id} is not there")
        others = self._others(nvidia)
        adapter = self._find(others, gpu_id)
        if adapter is None and gpu_id:
            adapter = self._find(self._others(nvidia, refresh=True), gpu_id)  # it may have just appeared
        if adapter is None:
            if gpu_id:
                raise NotFound(f"GPU {gpu_id} is not there")
            raise NotAvailable("no GPU found")
        sample, stale = self._read_adapter(adapter)
        if stale:  # the counters no longer know this LUID (a driver reset): read the list again, once
            fresh = self._find(self._others(nvidia, refresh=True), gpu_id)
            if fresh is None:
                raise NotFound(f"GPU {gpu_id or adapter.id} is not there")
            if fresh.luid != adapter.luid:
                sample, _ = self._read_adapter(fresh)
        return sample

    @staticmethod
    def _find(adapters: list[DxgiAdapter], gpu_id: str) -> DxgiAdapter | None:
        if not gpu_id:
            return adapters[0] if adapters else None
        return next((a for a in adapters if a.matches(gpu_id)), None)

    def _read_nvidia(self, gpu_id: str, nvidia: list[GpuInfo]) -> GpuSample:
        sample = self._nvml.read(gpu_id)
        if sample.fan_rpm is not None and sample.temperature is not None:
            return sample
        matches = [a for a in self._adapters() if a.vendor_id == VENDOR_NVIDIA]
        if len(nvidia) != 1 or len(matches) != 1:
            return sample  # several NVIDIA GPUs: which adapter is which is not known
        perf = self._perf().get(matches[0].luid)
        if perf is None:
            return sample
        return replace(
            sample,
            fan_rpm=sample.fan_rpm if sample.fan_rpm is not None else perf.fan_rpm,
            temperature=sample.temperature if sample.temperature is not None else perf.temperature,
        )

    def _read_adapter(self, adapter: DxgiAdapter) -> tuple[GpuSample, bool]:
        """The sample, and whether the LUID looks stale: the memory counters or D3DKMT list adapters, none this one."""
        try:
            values = self._counters.read()
        except Exception:  # fail soft
            values = {}
        engines = values.get("engine", {})
        # Engine instances belong to processes: none for this adapter means none uses it (0 %). No instances at
        # all means the counter is not ready (the first read) or PDH failed.
        usage = engine_usage(engines).get(adapter.luid, 0.0) if engines else None
        dedicated = dedicated_usage(values.get("dedicated", {}))
        perfs = self._perf()
        perf = perfs.get(adapter.luid)
        stale = bool(dedicated or perfs) and adapter.luid not in dedicated and perf is None
        sample = GpuSample(
            gpu=GpuInfo(adapter.id, adapter.name),
            usage=usage,
            memory_used=dedicated.get(adapter.luid),
            memory_total=adapter.dedicated_memory or None,
            temperature=perf.temperature if perf else None,
            fan_rpm=perf.fan_rpm if perf else None,
        )
        return sample, stale
