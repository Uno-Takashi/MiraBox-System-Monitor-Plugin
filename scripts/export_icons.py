"""Render the chosen icons (design/final/<image name>.svg) into the plugin folder at the sizes the manifest uses.

    uv run python scripts/export_icons.py --chrome "/mnt/c/Program Files/Google/Chrome/Application/chrome.exe" \\
        --workdir /mnt/c/Users/<you>/AppData/Local/Temp/system-monitor-icons

The skill's `svg-tools.mjs export` does the same with the optional resvg renderer; this script uses a headless
Chrome instead (any Chrome or Chromium; from WSL the Windows one, with a work folder Windows can reach). Each SVG
is drawn white (`currentColor`) on a transparent background at the exact size: the plugin icon 144x144, the
category icon 56x56, the action icons 72x72 and the key state images 144x144. Images without an SVG keep their
file. Run it after changing an icon and commit the PNGs; CI checks their sizes (tests/test_plugin_folder.py).
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "com.unotakashi.systemmonitor.sdPlugin"
FINAL = ROOT / "design" / "final"


def plan(manifest: dict) -> list[tuple[str, tuple[int, int]]]:
    """(image path without extension, size) for every image the manifest names."""
    jobs: list[tuple[str, tuple[int, int]]] = [(manifest["Icon"], (144, 144)), (manifest["CategoryIcon"], (56, 56))]
    for action in manifest["Actions"]:
        jobs.append((action["Icon"], (72, 72)))
        knob_only = set(action.get("Controllers", ["Keypad"])) == {"Knob"}
        for state in action.get("States", []):
            jobs.append((state["Image"], (176, 112) if knob_only else (144, 144)))
    seen: dict[str, tuple[int, int]] = {}
    for image, size in jobs:
        stem = image[:-4] if image.endswith(".png") else image
        seen.setdefault(stem, size)
    return list(seen.items())


def page(svg: str, size: tuple[int, int]) -> str:
    w, h = size
    body = svg.replace("<svg ", f'<svg width="{w}" height="{h}" ', 1) if "width=" not in svg[:200] else svg
    body = body.replace('width="144" height="144"', f'width="{w}" height="{h}"', 1)
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'><style>html,body{margin:0;padding:0;"
        f"background:transparent;overflow:hidden}}div{{width:{w}px;height:{h}px;color:#fff}}svg{{display:block}}"
        f"</style></head><body><div>{body}</div></body></html>"
    )


def to_browser(path: Path, chrome: str) -> str:
    """A path as the browser sees it: from WSL, a Windows Chrome needs a Windows path."""
    if chrome.startswith("/mnt/") and shutil.which("wslpath"):
        return subprocess.run(["wslpath", "-w", str(path)], capture_output=True, text=True, check=True).stdout.strip()
    return str(path)


def render(chrome: str, workdir: Path, name: str, svg: str, size: tuple[int, int]) -> Path:
    html = workdir / f"{name}.html"
    png = workdir / f"{name}.png"
    html.write_text(page(svg, size), encoding="utf-8")
    if png.exists():
        png.unlink()
    profile = to_browser(workdir / "chrome-profile", chrome)
    url = "file:///" + to_browser(html, chrome).replace("\\", "/").lstrip("/")
    command = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--default-background-color=00000000",
               f"--user-data-dir={profile}", f"--window-size={size[0]},{size[1]}",
               f"--screenshot={to_browser(png, chrome)}", url]  # fmt: skip
    subprocess.run(command, capture_output=True, timeout=120)
    if not png.exists():
        raise SystemExit(f"{name}: Chrome wrote no screenshot")
    return png


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--chrome", required=True, help="the Chrome or Chromium executable")
    parser.add_argument("--workdir", default="", help="a folder the browser can read and write (default: a temp one)")
    args = parser.parse_args(argv)
    manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
    workdir = Path(args.workdir) if args.workdir else Path(tempfile.mkdtemp(prefix="system-monitor-icons-"))
    workdir.mkdir(parents=True, exist_ok=True)
    from PIL import Image

    for stem, size in plan(manifest):
        name = stem.rsplit("/", 1)[-1]
        svg_path = FINAL / f"{name}.svg"
        target = PLUGIN / f"{stem}.png"
        if not svg_path.exists():
            print(f"kept: {target.relative_to(ROOT)} (no {svg_path.relative_to(ROOT)})")
            continue
        shot = render(args.chrome, workdir, name, svg_path.read_text(encoding="utf-8"), size)
        with Image.open(shot) as img:
            img = img.convert("RGBA")
            if img.size != size:
                img = img.crop((0, 0, *size))
            target.parent.mkdir(parents=True, exist_ok=True)
            img.save(target, optimize=True)
        print(f"wrote: {target.relative_to(ROOT)} {size[0]}x{size[1]} from {svg_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
