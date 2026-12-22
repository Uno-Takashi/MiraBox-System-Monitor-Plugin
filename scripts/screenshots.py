"""Regenerate docs/images: the pictures the plugin draws, through the real presenter and renderer, from fixed samples.

    uv run python scripts/screenshots.py

Writes knob-states.png, key-states.png, themes.png and icons.png. The output is the same on every run (no clock,
no randomness, the built-in font), so CI regenerates them and fails when the committed files differ.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from system_monitor.adapters.render import draw_key, draw_knob  # noqa: E402
from system_monitor.adapters.streamdock.presenter import picture  # noqa: E402
from system_monitor.adapters.streamdock.settings import ActionSettings  # noqa: E402
from system_monitor.application.monitor import MISSING, OFFLINE, OK, SourceView  # noqa: E402
from system_monitor.domain.samples import (  # noqa: E402
    CPU_TEMPERATURE,
    FAN,
    TEMPERATURE,
    AdapterInfo,
    CpuSample,
    DiskSample,
    GpuInfo,
    GpuSample,
    NetworkSample,
    SensorInfo,
    SensorSnapshot,
    VolumeInfo,
)

OUT = ROOT / "docs" / "images"
PLUGIN = ROOT / "com.unotakashi.systemmonitor.sdPlugin"
BG = (32, 33, 36)
TEXT = (200, 200, 205)

LOAD = [
    22,
    25,
    31,
    28,
    24,
    30,
    41,
    38,
    29,
    27,
    26,
    33,
    45,
    40,
    31,
    28,
    30,
    35,
    32,
    29,
    27,
    31,
    38,
    44,
    36,
    30,
    29,
    34,
    31,
    33,
]
BUSY = [
    8,
    6,
    9,
    12,
    10,
    35,
    62,
    78,
    85,
    88,
    90,
    87,
    91,
    93,
    89,
    92,
    94,
    90,
    88,
    91,
    95,
    93,
    90,
    92,
    94,
    91,
    89,
    93,
    92,
    92,
]
GPU = GpuInfo("nvml:GPU-0", "NVIDIA GeForce RTX 4090")
C = VolumeInfo("C:\\", "C:", True)
FAN_1 = SensorInfo("/lpc/nct6798d/0/fan/1", "Fan #1", FAN, "Nuvoton NCT6798D")
CPU_PKG = SensorInfo("/intelcpu/0/temperature/0", "CPU Package", TEMPERATURE, "Intel Core i9-14900KF", CPU_TEMPERATURE)
TB = 1024**4
GB = 1024**3


def ok(samples: list) -> SourceView:
    return SourceView(OK, samples[-1], tuple(samples))


def cpu() -> SourceView:
    return ok([CpuSample(usage=u * 0.6, utility=u, core_max=min(100, u * 1.7), clock_mhz=4710, cores=32) for u in LOAD])


def gpu_busy() -> SourceView:
    return ok([GpuSample(GPU, u, int(18.4 * GB), 24 * GB, 71, 1650, 52, 380, 450, 2730) for u in BUSY])


def disk_full() -> SourceView:
    return ok([DiskSample(C, int(1.86 * TB), int(81.2 * GB) + i, 95.7, 3, 2e6, 1e6, 38, "NVMe") for i in range(30)])


def gpu_idle() -> SourceView:
    fans = [12, 10, 6, 3] + [0] * 26
    return ok([GpuSample(GPU, 2, int(2.7 * GB), 24 * GB, 37, f * 100, f, 21, 450, 210) for f in fans])


def network() -> SourceView:
    rates = [r * 15_000 for r in LOAD]
    return ok([NetworkSample(AdapterInfo("", "All adapters"), r, r / 9, 1000) for r in rates])


def fans_offline() -> SourceView:
    snaps = [SensorSnapshot((FAN_1, CPU_PKG), {FAN_1.id: 1150 + i * 3, CPU_PKG.id: 45}) for i in range(20)]
    return SourceView(OFFLINE, snaps[-1], tuple(snaps), "OFFLINE")


STATES: list[tuple[str, str, Callable[[], SourceView], dict]] = [
    ("CPU usage", "cpu", cpu, {}),
    ("GPU under load", "gpu", gpu_busy, {}),
    ("C: almost full", "disk", disk_full, {"metric": "disk.used"}),
    ("GPU fan stopped", "gpu", gpu_idle, {"metric": "gpu.fan"}),
    ("CPU temp, no LHM", "cpu", lambda: SourceView(MISSING, reason="NO ACCESS"), {"metric": "cpu.temperature"}),
    ("LHM closed", "sensors", fans_offline, {"metric": FAN_1.id}),
    ("Download", "network", network, {}),
    ("Value view", "cpu", cpu, {"view": "value"}),
]


def caption(draw: ImageDraw.ImageDraw, x: float, y: float, width: float, text: str) -> None:
    font = ImageFont.load_default(size=13)
    w = draw.textlength(text, font=font)
    draw.text((x + (width - w) / 2, y), text, font=font, fill=TEXT)


def grid(cells: list[tuple[Image.Image, str]], columns: int, cell: tuple[int, int]) -> Image.Image:
    pad, label_h = 16, 22
    rows = (len(cells) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * (cell[0] + pad) + pad, rows * (cell[1] + label_h + pad) + pad), BG)
    d = ImageDraw.Draw(sheet)
    for i, (img, text) in enumerate(cells):
        x = pad + (i % columns) * (cell[0] + pad)
        y = pad + (i // columns) * (cell[1] + label_h + pad)
        sheet.paste(img, (x + (cell[0] - img.width) // 2, y + (cell[1] - img.height) // 2))
        caption(d, x, y + cell[1] + 4, cell[0], text)
    return sheet


def render(theme: str, draw: Callable, which: list[int] | None = None) -> list[tuple[Image.Image, str]]:
    cells = []
    for i, (title, action, view, settings) in enumerate(STATES):
        if which is not None and i not in which:
            continue
        s = ActionSettings.parse({"theme": theme, **settings})
        cells.append((draw(picture(action, s, view())), title))
    return cells


def icons() -> Image.Image:
    names = ["plugin", "icon-cpu", "icon-gpu", "icon-memory", "icon-disk", "icon-network", "icon-sensors"]
    cells = []
    for name in names:
        with Image.open(PLUGIN / "static" / "img" / f"{name}.png") as img:
            icon = img.convert("RGBA")
        tile = Image.new("RGB", (144, 144), (0, 0, 0))
        icon = icon if icon.size == (144, 144) else icon.resize((72, 72))
        tile.paste(icon, ((144 - icon.width) // 2, (144 - icon.height) // 2), icon)
        cells.append((tile, name.replace("icon-", "")))
    return grid(cells, len(cells), (144, 144))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    grid(render("mono", draw_knob), 4, (176, 112)).save(OUT / "knob-states.png", optimize=True)
    grid(render("mono", draw_key), 4, (144, 144)).save(OUT / "key-states.png", optimize=True)
    themed = []
    for theme in ("mono", "status", "accent"):
        themed += [(img, f"{title} ({theme})") for img, title in render(theme, draw_knob, [0, 1, 2])]
    grid(themed, 3, (176, 112)).save(OUT / "themes.png", optimize=True)
    icons().save(OUT / "icons.png", optimize=True)
    for name in ("knob-states", "key-states", "themes", "icons"):
        print(f"wrote {OUT.relative_to(ROOT) / name}.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
