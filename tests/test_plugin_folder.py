"""The plugin folder: the manifest's images exist at the sizes MiraBox Stream Dock uses (verified on a device by the
sibling plugins), the chosen icons have their sources, and the property inspector binds exactly the settings the
plugin reads."""

from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image

from system_monitor.adapters.streamdock.actions import ACTIONS
from system_monitor.domain.metrics import ACTIONS as KINDS

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "com.unotakashi.systemmonitor.sdPlugin"
MANIFEST = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
SETTINGS = {"metric", "instance", "view", "theme", "refresh", "cpuMode", "unit", "lhm", "lhmPort"}


def png(path: str) -> Path:
    return PLUGIN / (path if path.endswith(".png") else path + ".png")


def test_every_image_exists_at_its_size():
    expected = {MANIFEST["Icon"]: (144, 144), MANIFEST["CategoryIcon"]: (56, 56)}
    for action in MANIFEST["Actions"]:
        expected[action["Icon"]] = (72, 72)
        for state in action["States"]:
            expected[state["Image"]] = (144, 144)  # actions on keys and knobs: the key size
    for path, size in expected.items():
        with Image.open(png(path)) as img:
            assert img.format == "PNG" and img.size == size, path


def test_every_icon_comes_from_a_chosen_svg():
    for path in [MANIFEST["Icon"], MANIFEST["CategoryIcon"]] + [
        p for a in MANIFEST["Actions"] for p in [a["Icon"]] + [s["Image"] for s in a["States"]]
    ]:
        name = Path(path).stem
        assert (ROOT / "design" / "final" / f"{name}.svg").is_file(), name


def test_the_actions_match_the_controllers():
    assert [a["UUID"].rsplit(".", 1)[-1] for a in MANIFEST["Actions"]] == list(KINDS)
    assert set(ACTIONS) == set(KINDS)
    for action in MANIFEST["Actions"]:
        assert action["UUID"].startswith("com.unotakashi.systemmonitor.")
        assert action["Controllers"] == ["Keypad", "Knob"] and action["UserTitleEnabled"] is False
        assert (PLUGIN / action["PropertyInspectorPath"]).is_file()


def test_the_property_inspector_binds_the_settings_the_plugin_reads():
    html = (PLUGIN / "propertyInspector" / "index.html").read_text(encoding="utf-8")
    bound = set(re.findall(r'data-setting="([^"]+)"', html))
    assert bound == SETTINGS
    settings = (ROOT / "src" / "system_monitor" / "adapters" / "streamdock" / "settings.py").read_text("utf-8")
    for key in SETTINGS | {"levels"}:
        assert f'"{key}"' in settings, key
    defaults = dict(re.findall(r'data-setting="([^"]+)" data-default="([^"]*)"', html))
    assert defaults["view"] == "history" and defaults["theme"] == "mono" and defaults["refresh"] == "1"
    assert defaults["cpuMode"] == "utility" and defaults["lhm"] == "off" and defaults["lhmPort"] == "8085"
    options = set(re.findall(r'<option value="([^"]*)"', html))
    assert {"mono", "status", "accent", "history", "value", "0.5", "1", "2", "5", "utility", "time"} <= options


def test_the_property_inspector_speaks_the_plugins_protocol():
    js = (PLUGIN / "propertyInspector" / "pi.js").read_text(encoding="utf-8")
    assert 'request: "describe"' in js and "payload.describe" in js and "payload.instances" in js
    assert 'event: "setSettings"' in js and "sensorLevels" in js
