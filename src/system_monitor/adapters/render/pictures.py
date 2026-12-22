"""The pictures the plugin shows, drawn to match the designs the user chose (docs/design.md):

- knob, one N4 Pro control-bar segment, 176 x 112: layout B "value and history" (label and value on top, the
  secondary value and the caption under them, a graph of the last readings across the bottom half), or, in the
  "value" view, layout A "value and bar";
- key face, 144 x 144: key layout B "value and history", or A "value and bar" in the "value" view.

Themes: "mono" (white on black, the default, like MiraBox Stream Dock's own knobs), "status" (warnings in amber
and red) and "accent" (cyan bars and graphs, warnings in amber and red). Drawn at 4x and scaled down for smooth
edges, with Pillow's built-in font (Aileron), so no system font is needed; it has the degree sign but no arrows or
dashes, so the text is ASCII plus "°". Every colour is opaque (Pillow replaces pixels instead of blending): the
graph's translucent fill is pre-blended onto the black background.

The input is a plain view model (`Picture`): strings and numbers, no domain objects.
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass, replace
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

S = 4  # supersampling
KNOB_SIZE = (176, 112)
KEY_SIZE = (144, 144)
HISTORY_SLOTS = 30

THEMES = ("mono", "status", "accent")
DEFAULT_THEME = "mono"
VIEWS = ("history", "value")
DEFAULT_VIEW = "history"
TONES = ("normal", "high", "critical", "offline", "missing")

Colour = tuple[int, int, int]


def _hex(value: str) -> Colour:
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


@dataclass(frozen=True)
class Theme:
    bg: Colour
    fg: Colour
    fg2: Colour  # the secondary line
    track: Colour  # empty bar, graph axes
    faded: Colour  # values that are stale or missing
    tones: dict[str, Colour]  # the bar, graph, caption and badge colour per tone
    values: dict[str, Colour]  # the value colour per tone
    badge_text: Colour


def _theme(fg2: str, track: str, normal: str, high: str, critical: str, warn_values: bool) -> Theme:
    grey = _hex("#5a5a5a")
    tones = {"normal": _hex(normal), "high": _hex(high), "critical": _hex(critical), "offline": grey, "missing": grey}
    white = _hex("#ffffff")
    values = {"normal": white, "high": _hex(high) if warn_values else white, "offline": grey, "missing": grey}
    values["critical"] = _hex(critical) if warn_values else white
    return Theme(_hex("#000000"), white, _hex(fg2), _hex(track), grey, tones, values, _hex("#000000"))


PALETTES: dict[str, Theme] = {
    "mono": _theme("#bdbdbd", "#333333", "#ffffff", "#ffffff", "#ffffff", warn_values=False),
    "status": _theme("#bdbdbd", "#333333", "#ffffff", "#f5a623", "#ef4444", warn_values=True),
    "accent": _theme("#9fdbe6", "#10343b", "#22d3ee", "#f5a623", "#ef4444", warn_values=True),
}

GRAPH_FILL = 0.28  # the share of the tone colour in the graph's area


@dataclass(frozen=True)
class Picture:
    """What one knob segment or key face shows."""

    label: str  # top left: "CPU", "C:", "Fan #1"
    value: str  # "33", "4.71", "--", "N/A"
    unit: str = ""  # "%", "GHz", "°C"
    sub: str = ""  # the secondary value ("4.71 GHz", "736 GB free")
    caption: str = ""  # "USAGE", "OFFLINE", "NO ACCESS"; the badge text when `badge`
    tone: str = "normal"  # one of TONES
    badge: bool = False  # draw the caption as a badge (a warning)
    dim: bool = False  # stale or missing: value and graph in grey
    level: float | None = None  # 0..100: the bar of the value view
    history: tuple[float | None, ...] = ()  # 0..100 levels for the graph, oldest first
    theme: str = DEFAULT_THEME
    view: str = DEFAULT_VIEW


@lru_cache(maxsize=64)
def _font(size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size * S)


def _blend(colour: Colour, background: Colour, share: float) -> Colour:
    return tuple(round(c * share + b * (1 - share)) for c, b in zip(colour, background, strict=True))  # type: ignore[return-value]


class _Canvas:
    def __init__(self, size: tuple[int, int], theme: Theme):
        self.size = size
        self.theme = theme
        self.img = Image.new("RGB", (size[0] * S, size[1] * S), theme.bg)
        self.d = ImageDraw.Draw(self.img)

    def width_of(self, text: str, size: float) -> float:
        return self.d.textlength(text, font=_font(size)) / S if text else 0.0

    def text(self, x: float, y: float, text: str, size: float, fill: Colour, anchor: str = "ls") -> None:
        """Text with its baseline at y (anchor "ls" left, "rs" right, "ms" middle)."""
        if text:
            self.d.text((x * S, y * S), text, font=_font(size), fill=fill, anchor=anchor)

    def fitted(self, text: str, size: float, max_width: float) -> tuple[str, float]:
        """`text` at `size`, shrunk (down to 60 %) until it fits `max_width`, then cut with an ellipsis."""
        s = size
        while s > size * 0.6 and self.width_of(text, s) > max_width:
            s -= 0.5
        while len(text) > 1 and self.width_of(text, s) > max_width:
            text = text[:-2] + "\u2026"
        return text, s

    def rounded(self, box: tuple[float, float, float, float], radius: float, fill: Colour) -> None:
        x0, y0, x1, y1 = box
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            return
        r = min(radius, (x1 - x0) / 2, (y1 - y0) / 2)
        self.d.rounded_rectangle([x0 * S, y0 * S, x1 * S, y1 * S], radius=r * S, fill=fill)

    def line(self, points: list[tuple[float, float]], fill: Colour, width: float) -> None:
        if len(points) >= 2:
            self.d.line([(x * S, y * S) for x, y in points], fill=fill, width=round(width * S), joint="curve")
            r = width / 2  # round caps
            for x, y in (points[0], points[-1]):
                self.d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], fill=fill)

    def dashed(self, x0: float, x1: float, y: float, fill: Colour, dash: float = 3, width: float = 1) -> None:
        x = x0
        while x < x1:
            self.d.line([(x * S, y * S), (min(x + dash, x1) * S, y * S)], fill=fill, width=round(width * S))
            x += dash * 2

    def done(self) -> Image.Image:
        return self.img.resize(self.size, Image.LANCZOS)


def _colours(p: Picture) -> tuple[Theme, Colour, Colour]:
    theme = PALETTES.get(p.theme, PALETTES[DEFAULT_THEME])
    tone = p.tone if p.tone in TONES else "normal"
    accent = theme.tones["offline"] if p.dim else theme.tones[tone]
    value = theme.faded if p.dim else theme.values[tone]
    return theme, accent, value


def _value_and_unit(c: _Canvas, p: Picture, right: float | None, left: float | None, baseline: float,
                    big: float, small: float, gap: float, max_width: float, colour: Colour) -> float:  # fmt: skip
    """The value large and its unit small after it, ending at `right` or starting at `left`; returns its width."""
    unit_w = c.width_of(p.unit, small)
    room = max_width - (unit_w + gap if p.unit else 0)
    value, size = c.fitted(p.value, big, room)
    width = c.width_of(value, size) + (gap + unit_w if p.unit else 0)
    x = left if left is not None else right - width  # type: ignore[operator]
    c.text(x, baseline, value, size, colour)
    if p.unit:
        c.text(x + c.width_of(value, size) + gap, baseline, p.unit, small, colour)
    return width


def _badge_or_caption(c: _Canvas, p: Picture, accent: Colour, theme: Theme, box: tuple[float, float, float, float],
                      caption_at: tuple[float, float, str], size: float, badge_size: float) -> None:  # fmt: skip
    """A warning as a filled badge in `box`, else the caption in the tone colour at `caption_at`."""
    if not p.caption:
        return
    if p.badge:
        x0, y0, x1, y1 = box
        text, s = c.fitted(p.caption, badge_size, x1 - x0 - 6)
        c.rounded(box, 3.5, accent)
        c.text((x0 + x1) / 2, y1 - (y1 - y0 - s * 0.7) / 2, text, s, theme.badge_text, "ms")
    else:
        x, y, anchor = caption_at
        c.text(x, y, p.caption, size, accent, anchor)


def _graph(c: _Canvas, p: Picture, accent: Colour, theme: Theme, x0: float, x1: float, top: float, bottom: float,
           midline: bool) -> None:  # fmt: skip
    """The history: an axis, a dashed half line, the filled area and the line of the last readings."""
    if midline:
        c.dashed(x0, x1, (top + bottom) / 2, theme.track)
    c.d.line([(x0 * S, bottom * S), (x1 * S, bottom * S)], fill=theme.track, width=round(1.5 * S))
    levels = list(p.history)[-HISTORY_SLOTS:]
    step = (x1 - x0) / (HISTORY_SLOTS - 1)
    first = HISTORY_SLOTS - len(levels)
    runs: list[list[tuple[float, float]]] = [[]]
    for i, level in enumerate(levels):
        if level is None:
            runs.append([])  # a gap (no reading at that moment)
            continue
        y = bottom - max(0.0, min(100.0, level)) / 100 * (bottom - top)
        runs[-1].append((x0 + (first + i) * step, y))
    fill = _blend(accent, theme.bg, GRAPH_FILL)
    for run in runs:
        if len(run) >= 2:
            area = [*run, (run[-1][0], bottom), (run[0][0], bottom)]
            c.d.polygon([(x * S, y * S) for x, y in area], fill=fill)
    for run in runs:
        if len(run) >= 2:
            c.line(run, accent, 2.5)
        elif len(run) == 1:
            x, y = run[0]
            c.d.ellipse([(x - 1.5) * S, (y - 1.5) * S, (x + 1.5) * S, (y + 1.5) * S], fill=accent)


def _bar(c: _Canvas, x0: float, y0: float, width: float, height: float, level: float | None, accent: Colour,
         theme: Theme) -> None:  # fmt: skip
    c.rounded((x0, y0, x0 + width, y0 + height), height / 2, theme.track)
    if level:
        span = max(height, width * max(0.0, min(100.0, level)) / 100)
        c.rounded((x0, y0, x0 + span, y0 + height), height / 2, accent)


def draw_knob(p: Picture) -> Image.Image:
    """One control-bar segment (176 x 112): layout B, or layout A in the "value" view."""
    theme, accent, value = _colours(p)
    c = _Canvas(KNOB_SIZE, theme)
    if p.view == "value":
        sub_w = min(c.width_of(p.sub, 14), 60.0)  # the label comes first; the secondary value gets the rest
        label, size = c.fitted(p.label, 15, 162 - 14 - (sub_w + 8 if p.sub else 0))
        c.text(14, 28, label, size, theme.fg)
        if p.sub:
            sub, s = c.fitted(p.sub, 14, 162 - 14 - c.width_of(label, size) - 8)
            c.text(162, 28, sub, s, theme.fg2, "rs")
        caption_w = (74 if p.badge else c.width_of(p.caption, 12)) + 8 if p.caption else 0
        _value_and_unit(c, p, None, 14, 73, 30, 14, 4, 148 - caption_w, value)
        _badge_or_caption(c, p, accent, theme, (90, 58, 164, 77), (162, 72, "rs"), 12, 11)
        _bar(c, 14, 88, 148, 6, None if p.dim and p.level is None else p.level, accent, theme)
        return c.done()
    width = _value_and_unit(c, p, 164, None, 30, 26, 13, 3, 110, value)
    label, size = c.fitted(p.label, 15, 164 - width - 8 - 12)
    c.text(12, 27, label, size, theme.fg)
    caption_w = (66 if p.badge else c.width_of(p.caption, 11)) + 6 if p.caption else 0
    if p.sub:
        sub, s = c.fitted(p.sub, 12, 152 - caption_w)
        c.text(12, 46, sub, s, theme.fg2)
    _badge_or_caption(c, p, accent, theme, (98, 36, 164, 51), (164, 47, "rs"), 11, 10)
    _graph(c, p, accent, theme, 12, 164, 58, 102, midline=True)
    return c.done()


def draw_key(p: Picture) -> Image.Image:
    """A key face (144 x 144): key layout B, or A in the "value" view. The line under the value is the caption
    when it says why there is no value, else the secondary value (or the caption); on a warning it is a badge."""
    theme, accent, value = _colours(p)
    c = _Canvas(KEY_SIZE, theme)
    line = p.caption if p.dim or not p.sub else p.sub
    shown = replace(p, caption=line)
    if p.view == "value":
        label, size = c.fitted(p.label, 16, 116)
        c.text(14, 30, label, size, theme.fg)
        unit_w = c.width_of(p.unit, 15)
        val, vs = c.fitted(p.value, 40, 116 - (unit_w + 3 if p.unit else 0))
        total = c.width_of(val, vs) + (3 + unit_w if p.unit else 0)
        x = (144 - total) / 2
        c.text(x, 84, val, vs, value)
        if p.unit:
            c.text(x + c.width_of(val, vs) + 3, 84, p.unit, 15, value)
        if line:
            if p.badge:
                _badge_or_caption(c, shown, accent, theme, (26, 94, 118, 114), (72, 109, "ms"), 13, 13)
            else:
                text, s = c.fitted(line, 13, 116)
                c.text(72, 109, text, s, theme.fg2 if not p.dim else accent, "ms")
        _bar(c, 14, 122, 116, 6, p.level, accent, theme)
        return c.done()
    label, size = c.fitted(p.label, 15, 116)
    c.text(14, 27, label, size, theme.fg)
    _value_and_unit(c, p, None, 14, 62, 32, 13, 3, 116, value)
    if line:
        if p.badge:
            _badge_or_caption(c, shown, accent, theme, (12, 68, 100, 84), (14, 80, "ls"), 12, 11)
        else:
            text, s = c.fitted(line, 12, 116)
            c.text(14, 80, text, s, theme.fg2 if not p.dim else accent)
    _graph(c, p, accent, theme, 14, 130, 88, 128, midline=False)
    return c.done()


def data_url(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
