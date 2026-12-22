"""The pictures (adapters/render/pictures.py): sizes, themes, tones, fitting, the graph, the bar and the data URL."""

import base64
import io

import pytest
from PIL import Image, ImageFont

from system_monitor.adapters.render import (
    DEFAULT_THEME,
    DEFAULT_VIEW,
    KEY_SIZE,
    KNOB_SIZE,
    THEMES,
    VIEWS,
    Picture,
    data_url,
    draw_key,
    draw_knob,
    pictures,
)
from system_monitor.adapters.render.pictures import PALETTES, TONES

DRAWERS = {"knob": (draw_knob, KNOB_SIZE), "key": (draw_key, KEY_SIZE)}
HISTORY = tuple(float(20 + (i * 7) % 50) for i in range(30))
CYAN, AMBER, RED, GREY = (0x22, 0xD3, 0xEE), (0xF5, 0xA6, 0x23), (0xEF, 0x44, 0x44), (0x5A, 0x5A, 0x5A)

BADGES = {"high": "HIGH", "critical": "CRITICAL"}
CAPTIONS = {"normal": "USAGE", "offline": "OFFLINE", "missing": "NO ACCESS"}


def state(tone: str, theme: str, view: str) -> Picture:
    """A picture in each tone, as the presenter makes them."""
    if tone in BADGES:
        return Picture("CPU", "96", "%", "4.71 GHz", BADGES[tone], tone, True, False, 96.0, HISTORY, theme, view)
    if tone == "normal":
        return Picture("CPU", "33", "%", "4.71 GHz", "USAGE", tone, False, False, 33.0, HISTORY, theme, view)
    if tone == "offline":
        return Picture("Fan #1", "1180", "rpm", "", "OFFLINE", tone, False, True, 40.0, HISTORY, theme, view)
    return Picture("CPU", "N/A", "", "", "NO ACCESS", tone, dim=True, theme=theme, view=view)


def colours(img: Image.Image) -> set[tuple[int, int, int]]:
    return {c for _, c in img.getcolors(img.size[0] * img.size[1])}


def near(colour, colours_seen, tolerance=6) -> bool:
    return any(all(abs(a - b) <= tolerance for a, b in zip(colour, c, strict=True)) for c in colours_seen)


def is_grey(rgb) -> bool:
    return max(rgb) - min(rgb) <= 3


def png(url: str) -> Image.Image:
    assert url.startswith("data:image/png;base64,")
    data = base64.b64decode(url.split(",", 1)[1])
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return Image.open(io.BytesIO(data))


@pytest.mark.parametrize("where", DRAWERS)
@pytest.mark.parametrize("view", VIEWS)
@pytest.mark.parametrize("theme", THEMES)
def test_every_tone_in_every_theme_and_view_at_the_exact_size(where, view, theme):
    draw, size = DRAWERS[where]
    images = [draw(state(tone, theme, view)) for tone in TONES]
    assert all(img.size == size and img.mode == "RGB" for img in images)
    assert all(img.getpixel((1, 1)) == (0, 0, 0) for img in images)  # a black face
    distinct = len({img.tobytes() for img in images})
    if where == "key" and theme == "mono":  # the key's badge shows the secondary value, white in both warnings
        assert distinct == len(TONES) - 1 and images[1].tobytes() == images[2].tobytes()
    else:
        assert distinct == len(TONES)  # every tone looks different
    seen = set().union(*(colours(img) for img in images))
    if theme == "mono":
        assert all(is_grey(c) for c in seen)  # white only
    else:
        assert near(AMBER, seen) and near(RED, seen)  # the warnings in colour
    assert near(CYAN, seen) is (theme == "accent")


def test_the_defaults():
    assert (DEFAULT_THEME, DEFAULT_VIEW) == ("mono", "history") and THEMES == ("mono", "status", "accent")
    p = Picture("CPU", "33")
    assert (p.unit, p.sub, p.caption, p.tone, p.badge, p.dim, p.level, p.history) == ("", "", "", "normal", False,
                                                                                     False, None, ())  # fmt: skip
    assert draw_knob(p).size == KNOB_SIZE and draw_key(p).size == KEY_SIZE


@pytest.mark.parametrize("draw", [draw_knob, draw_key])
def test_the_same_picture_gives_the_same_bytes(draw):
    p = state("high", "status", "history")
    assert draw(p).tobytes() == draw(p).tobytes()
    assert data_url(draw(p)) == data_url(draw(p))


@pytest.mark.parametrize("draw", [draw_knob, draw_key])
@pytest.mark.parametrize("view", VIEWS)
def test_an_unknown_theme_or_tone_falls_back(draw, view):
    p = state("normal", "mono", view)
    assert draw(Picture(**{**p.__dict__, "theme": "neon"})).tobytes() == draw(p).tobytes()
    assert draw(Picture(**{**p.__dict__, "tone": "purple"})).tobytes() == draw(p).tobytes()


@pytest.mark.parametrize("view", VIEWS)
def test_a_badge_is_not_a_caption_on_the_knob(view):
    p = state("critical", "status", view)
    as_caption = Picture(**{**p.__dict__, "badge": False})
    assert draw_knob(p).tobytes() != draw_knob(as_caption).tobytes()
    without = Picture(**{**p.__dict__, "caption": "", "badge": True})  # a badge with nothing to say: none
    assert draw_knob(without).tobytes() not in (draw_knob(p).tobytes(), draw_knob(as_caption).tobytes())
    assert draw_knob(Picture(**{**p.__dict__, "caption": "HIGH"})).tobytes() != draw_knob(p).tobytes()


@pytest.mark.parametrize("view", VIEWS)
def test_on_a_key_the_line_under_the_value_becomes_the_badge(view):
    """As in the chosen key mockups: the secondary value ("71°C") in a badge, not the warning word."""
    p = state("critical", "status", view)
    assert draw_key(p).tobytes() != draw_key(Picture(**{**p.__dict__, "badge": False})).tobytes()
    assert draw_key(Picture(**{**p.__dict__, "caption": "HIGH"})).tobytes() == draw_key(p).tobytes()
    no_sub = Picture(**{**p.__dict__, "sub": ""})  # then the badge says the caption
    assert draw_key(Picture(**{**no_sub.__dict__, "caption": "HIGH"})).tobytes() != draw_key(no_sub).tobytes()


def test_the_badge_is_filled_in_the_tone_colour():
    p = state("critical", "status", "value")
    knob = draw_knob(p)
    badge = colours(knob.crop((92, 60, 162, 75)))
    assert near(RED, badge)
    key = draw_key(p)
    assert near(RED, colours(key.crop((28, 96, 116, 112))))


@pytest.mark.parametrize("draw", [draw_knob, draw_key])
@pytest.mark.parametrize("view", VIEWS)
def test_dim_draws_in_grey(draw, view):
    p = state("normal", "accent", view)
    dimmed = draw(Picture(**{**p.__dict__, "dim": True}))
    seen = colours(dimmed)
    assert not near(CYAN, seen) and near(GREY, seen)  # the value, the graph and the bar in grey
    mono = draw(Picture(**{**p.__dict__, "dim": True, "theme": "mono"}))
    assert all(is_grey(c) for c in colours(mono))


def test_long_labels_and_values_shrink_then_get_an_ellipsis():
    c = pictures._Canvas(KNOB_SIZE, PALETTES["mono"])
    assert c.fitted("CPU", 15, 100) == ("CPU", 15)
    text, size = c.fitted("Wireless Network Connection", 15, 100)  # shrinks first
    assert size < 15 and size >= 15 * 0.6
    text, size = c.fitted("A very long label that cannot possibly fit at all", 15, 60)
    assert text.endswith("\u2026") and size <= 15 * 0.6 + 0.5 and c.width_of(text, size) <= 60
    assert c.fitted("ABC", 15, 0)[0] == "\u2026"  # nothing fits: just the ellipsis
    assert c.width_of("", 15) == 0.0


@pytest.mark.parametrize("draw", [draw_knob, draw_key])
@pytest.mark.parametrize("view", VIEWS)
def test_long_texts_are_drawn_inside_the_picture(draw, view):
    long = Picture("Realtek Gaming 2.5GbE Family Controller", "123456789", "kb/s", "UP 999 kb/s and much more",
                   "LOW SPACE", view=view)  # fmt: skip
    short = Picture("Net", "1", "kb/s", "UP 9 kb/s", "DOWN", view=view)
    img = draw(long)
    assert img.size in (KNOB_SIZE, KEY_SIZE) and img.tobytes() != draw(short).tobytes()
    width = img.size[0]
    for x in (0, width - 1):  # nothing touches the left and right edges
        assert all(img.getpixel((x, y)) == (0, 0, 0) for y in range(img.size[1]))


@pytest.mark.parametrize("draw", [draw_knob, draw_key])
def test_the_history_graph_with_gaps_and_lone_points(draw):
    full = Picture("CPU", "33", "%", history=HISTORY)
    with_gaps = HISTORY[:10] + (None,) + HISTORY[11:20] + (None, 40.0, None) + HISTORY[23:]
    gaps = Picture("CPU", "33", "%", history=with_gaps)
    empty = Picture("CPU", "33", "%")
    lone = Picture("CPU", "33", "%", history=(None, 60.0, None))
    out_of_range = Picture("CPU", "33", "%", history=(-20.0, 250.0))
    images = [draw(p).tobytes() for p in (full, gaps, empty, lone, out_of_range)]
    assert len(set(images)) == 5
    longer = Picture("CPU", "33", "%", history=(1.0,) * 10 + HISTORY)  # only the last 30 are drawn
    assert draw(longer).tobytes() == draw(full).tobytes()


def test_the_graph_is_right_aligned_and_filled():
    img = draw_knob(Picture("CPU", "33", "%", history=(50.0, 50.0)))
    graph = img.crop((12, 58, 164, 100))  # above the axis
    assert near((255, 255, 255), colours(graph.crop((140, 0, 152, 42))), 40)  # the two newest readings
    assert not near((255, 255, 255), colours(graph.crop((0, 0, 130, 42))), 80)  # nothing on the old side


@pytest.mark.parametrize("draw", [draw_knob, draw_key])
def test_the_value_bar(draw):
    def bar(level, dim=False):
        return draw(Picture("CPU", "33", "%", level=level, dim=dim, theme="accent", view="value"))

    assert bar(None).tobytes() == bar(0.0).tobytes()  # nothing to fill
    assert len({bar(level).tobytes() for level in (None, 1.0, 50.0, 100.0)}) == 4
    assert bar(150.0).tobytes() == bar(100.0).tobytes() and bar(-5.0).tobytes() == bar(0.1).tobytes()
    assert bar(None, dim=True).tobytes() != bar(40.0, dim=True).tobytes()  # the last level, dimmed
    inside = (20, 89, 150, 93) if draw is draw_knob else (20, 123, 120, 127)  # the full bar's middle
    assert near(CYAN, colours(bar(100.0).crop(inside)))


@pytest.mark.parametrize("draw", [draw_knob, draw_key])
@pytest.mark.parametrize("view", VIEWS)
def test_with_and_without_unit_sub_and_caption(draw, view):
    base = Picture("GPU", "92", "%", "71\u00b0C", "USAGE", view=view)
    variants = [base, Picture(**{**base.__dict__, "unit": ""}), Picture(**{**base.__dict__, "sub": ""}),
                Picture(**{**base.__dict__, "sub": "", "caption": ""})]  # fmt: skip
    if draw is draw_knob:  # a key shows the secondary value or the caption, not both
        variants.append(Picture(**{**base.__dict__, "caption": ""}))
    assert len({draw(p).tobytes() for p in variants}) == len(variants)


def test_the_key_line_says_why_when_dimmed():
    """On a key the line under the value is the caption when it says why there is no value, else the secondary
    value; both on a warning badge."""
    plain = Picture("CPU", "33", "%", "4.71 GHz", "USAGE")
    assert draw_key(plain).tobytes() == draw_key(Picture(**{**plain.__dict__, "caption": "OTHER"})).tobytes()
    no_sub = Picture("CPU", "33", "%", "", "USAGE")
    assert draw_key(no_sub).tobytes() != draw_key(Picture(**{**no_sub.__dict__, "caption": "OTHER"})).tobytes()
    dimmed = Picture("CPU", "33", "%", "4.71 GHz", "OFFLINE", "offline", dim=True)
    assert draw_key(dimmed).tobytes() != draw_key(Picture(**{**dimmed.__dict__, "caption": "GONE"})).tobytes()
    for view in VIEWS:
        nothing = Picture("CPU", "--", "%", view=view)
        assert draw_key(nothing).size == KEY_SIZE


def test_the_degree_sign_is_a_real_glyph_in_the_built_in_font():
    font = ImageFont.load_default(size=40)
    missing = font.getmask("\u2191").getbbox()  # an arrow: not in Aileron, drawn as the "missing" box
    assert font.getmask("\u00b0").getbbox() != missing
    assert font.getmask("\u2026").getbbox() != missing  # the ellipsis of a cut label too
    assert font.getmask("\u3042").getbbox() == missing  # what ascii_text keeps off the pictures


def test_data_url_is_a_png_of_the_picture():
    for draw, size in DRAWERS.values():
        img = png(data_url(draw(state("normal", "mono", "history"))))
        assert img.format == "PNG" and img.size == size


def test_the_canvas_helpers_skip_what_cannot_be_drawn():
    c = pictures._Canvas(KEY_SIZE, PALETTES["mono"])
    before = c.img.tobytes()
    c.rounded((10, 10, 10, 20), 3, (255, 255, 255))  # no width
    c.rounded((10, 10, 20, 10), 3, (255, 255, 255))  # no height
    c.line([(10, 10)], (255, 255, 255), 2)  # one point: no line
    c.text(10, 10, "", 12, (255, 255, 255))  # no text
    assert c.img.tobytes() == before
    c.dashed(0, 10, 5, (255, 255, 255))
    assert c.img.tobytes() != before
    assert pictures._blend((255, 0, 0), (0, 0, 0), 0.5) == (128, 0, 0)
    assert pictures._hex("#22d3ee") == CYAN
