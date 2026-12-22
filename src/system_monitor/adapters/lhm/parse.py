"""LibreHardwareMonitor's sensor tree (`data.json`) to a SensorSnapshot of its fans and temperatures.

The tree is computer -> hardware (-> sub-hardware) -> sensor type -> sensors. Since 0.9.x every sensor node has
"SensorId" ("/lpc/nct6798d/0/fan/1"), "Type" ("Fan", "Temperature") and "RawValue" (a number, or "NaN"); hardware
nodes have "HardwareId" ("/intelcpu/0"). Older versions have only "Text" and a formatted "Value" ("1180 RPM",
"45,0 °C" in some locales); the parser reads those too, taking the kind from the type node's name.
"""

from __future__ import annotations

import math
import re
from typing import Any

from ...domain.samples import CPU_TEMPERATURE, FAN, GPU_TEMPERATURE, TEMPERATURE, SensorInfo, SensorSnapshot

_TYPES = {"fan": FAN, "temperature": TEMPERATURE}
_TYPE_NODES = {"fans": FAN, "temperatures": TEMPERATURE}
_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")

# The sensor that stands for the CPU temperature, best first (Intel, AMD, others). AMD CPUs whose Tctl carries an
# offset (Zen and Zen+ X models, Threadripper: up to 27 °C) get a separate "Core (Tdie)", the real temperature.
_CPU_NAMES = (
    "cpu package",
    "core (tctl/tdie)",
    "tctl/tdie",
    "core (tdie)",
    "tdie",
    "core (tctl)",
    "tctl",
    "package",
    "core max",
)
_GPU_NAMES = ("gpu core", "gpu hot spot", "gpu")


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        f = float(value)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(value, str):
        m = _NUMBER.search(value)
        if m:
            number = float(m.group(0).replace(",", "."))
            if "°F" in value:  # a formatted value of a LibreHardwareMonitor set to Fahrenheit (old versions)
                number = (number - 32) * 5 / 9
            return _number(number)
    return None


def _is_cpu(hardware_id: str, image: str) -> bool:
    return hardware_id.startswith(("/intelcpu", "/amdcpu", "/cpu")) or image.endswith("/cpu.png")


def _is_gpu(hardware_id: str, image: str) -> bool:
    return hardware_id.startswith(("/gpu", "/nvidiagpu", "/atigpu")) or "/ati.png" in image or "/nvidia.png" in image


def parse_tree(tree: Any) -> SensorSnapshot:
    sensors: list[SensorInfo] = []
    values: dict[str, float | None] = {}
    cpu_candidates: list[tuple[int, int]] = []  # (preference, index in sensors)
    gpu_candidates: list[tuple[int, int]] = []

    def walk(node: Any, hardware: str, hardware_id: str, hardware_image: str, kind: str | None, path: str) -> None:
        if not isinstance(node, dict):
            return
        text = str(node.get("Text", ""))
        image = str(node.get("ImageURL", ""))
        children = node.get("Children") or []
        if "SensorId" in node or (kind and not children and node.get("Value") not in (None, "")):
            sensor_kind = _TYPES.get(str(node.get("Type", "")).lower(), kind if "Type" not in node else None)
            if sensor_kind is None:
                return
            sid = str(node.get("SensorId") or f"{path}/{text}")
            if sid in values:
                return
            info = SensorInfo(sid, text, sensor_kind, hardware)
            values[sid] = _number(node["RawValue"]) if "RawValue" in node else _number(node.get("Value"))
            sensors.append(info)
            if sensor_kind == TEMPERATURE:
                name = text.lower()
                if _is_cpu(hardware_id, hardware_image):
                    rank = _CPU_NAMES.index(name) if name in _CPU_NAMES else len(_CPU_NAMES)
                    cpu_candidates.append((rank, len(sensors) - 1))
                elif _is_gpu(hardware_id, hardware_image):
                    rank = _GPU_NAMES.index(name) if name in _GPU_NAMES else len(_GPU_NAMES)
                    gpu_candidates.append((rank, len(sensors) - 1))
            return
        if "HardwareId" in node or (image.startswith("images_icon/") and text.lower() not in _TYPE_NODES and path):
            hardware, hardware_id, hardware_image = text, str(node.get("HardwareId", "")), image
        node_kind = _TYPE_NODES.get(text.lower(), kind) if "SensorId" not in node else kind
        for child in children:
            walk(child, hardware, hardware_id, hardware_image, node_kind, f"{path}/{text}")

    walk(tree, "", "", "", None, "")
    for candidates, role in ((cpu_candidates, CPU_TEMPERATURE), (gpu_candidates, GPU_TEMPERATURE)):
        if candidates:
            _, index = min(candidates)
            s = sensors[index]
            sensors[index] = SensorInfo(s.id, s.name, s.kind, s.hardware, role)
    version = tree.get("Version") if isinstance(tree, dict) else None
    source = f"LibreHardwareMonitor {version}" if version else "LibreHardwareMonitor"
    return SensorSnapshot(tuple(sensors), values, source)
