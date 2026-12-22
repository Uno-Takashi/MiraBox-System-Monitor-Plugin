"""An action's settings, as the property inspector saves them, parsed with defaults for anything missing or odd.

{"metric": "cpu.usage",          # the metric shown (sensors action: a sensor id; "" = the first fan)
 "instance": "",                  # gpu, disk, network: which GPU, volume or adapter ("" = the default one)
 "view": "history" | "value",     # value and graph (default), or value and bar
 "theme": "mono" | "status" | "accent",
 "refresh": "0.5" | "1" | "2" | "5",               # seconds
 "cpuMode": "utility" | "time",   # cpu: Task Manager style (default) or time-based usage
 "unit": "bits" | "bytes",        # network: Mb/s (default) or MB/s
 "lhm": "off" | "on", "lhmPort": "8085",          # Windows: read LibreHardwareMonitor's local web server
 "levels": {"cpu.usage": {"high": "85", "critical": "95"}}}   # warning levels per metric ("" = default)
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ...application.ports import SensorOptions
from ...domain.metrics import CPU_MODES, Options
from ...domain.safety import LHM_DEFAULT_PORT, lhm_port
from ..render import DEFAULT_THEME, DEFAULT_VIEW, THEMES, VIEWS

REFRESH = {"0.5": 0.5, "1": 1.0, "2": 2.0, "5": 5.0}
DEFAULT_REFRESH = 1.0


def _choice(value: Any, allowed: tuple[str, ...], default: str) -> str:
    text = str(value) if value is not None else ""
    return text if text in allowed else default


@dataclass(frozen=True)
class ActionSettings:
    metric: str = ""
    instance: str = ""
    view: str = DEFAULT_VIEW
    theme: str = DEFAULT_THEME
    refresh: float = DEFAULT_REFRESH
    cpu_mode: str = "utility"
    bits: bool = True
    lhm: bool = False
    lhm_port: int = LHM_DEFAULT_PORT
    levels: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def parse(cls, raw: Mapping[str, Any] | None) -> ActionSettings:
        raw = raw or {}
        levels = raw.get("levels")
        refresh = REFRESH.get(str(raw.get("refresh", "")).strip(), DEFAULT_REFRESH)
        return cls(
            metric=str(raw.get("metric") or ""),
            instance=str(raw.get("instance") or ""),
            view=_choice(raw.get("view"), VIEWS, DEFAULT_VIEW),
            theme=_choice(raw.get("theme"), THEMES, DEFAULT_THEME),
            refresh=refresh,
            cpu_mode=_choice(raw.get("cpuMode"), CPU_MODES, "utility"),
            bits=str(raw.get("unit", "bits")) != "bytes",
            lhm=str(raw.get("lhm", "off")).lower() in ("on", "true", "1"),
            lhm_port=lhm_port(raw.get("lhmPort", LHM_DEFAULT_PORT)),
            levels=levels if isinstance(levels, dict) else {},
        )

    def options(self) -> Options:
        return Options(cpu_mode=self.cpu_mode, bits=self.bits)

    def sensor_options(self) -> SensorOptions:
        return SensorOptions(lhm=self.lhm, lhm_port=self.lhm_port)
