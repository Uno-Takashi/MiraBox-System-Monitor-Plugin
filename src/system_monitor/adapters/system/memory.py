"""Memory through psutil."""

from __future__ import annotations

from typing import Any

from ...domain.samples import MemorySample


class PsutilMemory:
    def __init__(self, ps: Any = None):
        if ps is None:
            import psutil as ps
        self._ps = ps

    def read(self) -> MemorySample:
        vm = self._ps.virtual_memory()
        try:
            swap = float(self._ps.swap_memory().percent)
        except Exception:  # no swap or page file information
            swap = None
        used = int(vm.total - vm.available)  # what Task Manager and Activity Monitor call "in use"
        return MemorySample(total=int(vm.total), used=used, percent=float(vm.percent), swap_percent=swap)
