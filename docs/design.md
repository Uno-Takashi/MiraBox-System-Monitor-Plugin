# Design decisions

Round 1 candidates, 2026-12-22, and the user's choices (made on 2026-12-22): icon family **filled**, monochrome;
control-bar layout **B "value and history"**; key face **B "value and history"**; themes **mono** (default),
**status** and **accent**, selectable per action. Each sheet's letters are mapped to files in its
`labels.json`; the PNGs were rendered from `sheet.svg` with headless Chrome (the skill's optional resvg renderer
is not installed), and `sheet.html` opens in any browser.

## Icons

Round 1 (monochrome): `docs/design/icons-round-1/sheet.png` (144x144, the key and plugin icon size) and
`docs/design/icons-round-1-72/sheet.png` (72x72, the actions-list size). Both sheets use the same letters. Each
row is one icon, each column one family:

| Icon | filled | framed | meter | outline | rounded |
|---|---|---|---|---|---|
| plugin (gauge; also the category icon) | A | B | C | D | E |
| cpu | F | G | H | I | J |
| gpu | K | L | M | N | O |
| memory | P | Q | R | S | T |
| disk | U | V | W | X | Y |
| network | Z | AA | AB | AC | AD |
| sensors (fan and thermometer) | AE | AF | AG | AH | AI |

| Family | Description |
|---|---|
| filled | solid silhouettes with cut-out details; boldest at 72x72 |
| framed | a small rounded outline glyph inside a rounded-square frame (like the Pulsar plugin's key icon); weakest at 72x72 |
| meter | light outline plus a bold "reading" (bars, an arc, a level) that says "measuring" |
| outline | 8 px strokes, square caps, sharp corners; technical |
| rounded | 9 px round strokes, soft corners; closest to Stream Dock's built-in icons |

Chosen: **filled** (column with A, F, K, P, U, Z, AE) for every action icon, the plugin icon and the category
icon, **monochrome** (white on transparent). Keys show live values (see "Key face" below), so these pictures appear
in the actions list, as the plugin and category icons, and on a key or knob before its first reading. The chosen
SVGs are in `design/final/` under the names of the images they become.

Round 1 (colour): `docs/design/colour-round-1/sheet.png`, on a provisional pick of the **rounded** family (the
treatments work the same on any family; they recolour the parts marked `class="accent"`: the CPU core, the GPU
fan, the gauge needle).

| Labels | Icon | Colours |
|---|---|---|
| A-G | cpu | cyan `#22d3ee` with violet `#a78bfa` |
| H-N | gpu | cyan `#22d3ee` with violet `#a78bfa` |
| O-U | plugin | cyan `#22d3ee` with violet `#a78bfa` |
| V-AB | plugin | green `#34d399` with cyan `#22d3ee` |

Columns in every row: duotone (white with the accent part coloured), flat (accent lines on a dark tile), gradient
(lines painted from the first colour to the second), mono (white on black), neon (glowing accent, second colour on
the accent part), off (dim grey), pastel (pale tile, dark lines).

Chosen: **none**: the icons stay monochrome (white), like the sibling plugins' action icons.

## Control bar

Mockups at 176x112, one sheet per layout: `docs/design/control-bar-round-1-a/sheet.png` to
`control-bar-round-1-d/sheet.png`. In every sheet each row is one state and the columns are the themes mono,
status and accent, so the letters mean the same in all four sheets:

| State | mono | status | accent | Sample |
|---|---|---|---|---|
| normal | A | B | C | CPU 33 %, 4.7 GHz (values read on the development PC) |
| high load | D | E | F | GPU 92 %, 71 °C, VRAM 18.4 GB |
| critical | G | H | I | C: 96 % used, 81 GB free ("LOW SPACE") |
| fan stopped | J | K | L | GPU fan 0 rpm in zero-RPM mode, 37 °C (read on the development PC) |
| missing sensor / no permission | M | N | O | CPU temperature without an elevated source: N/A, "NO ACCESS" |
| offline | P | Q | R | LibreHardwareMonitor closed: last value 1180 rpm dimmed, "OFFLINE" |
| no reading yet | S | T | U | Download `--` |

| Layout | Description |
|---|---|
| A "value and bar" | label top left, secondary value top right, the value large, caption or alert badge right, level bar at the bottom (like the Corsair headset and Pulsar mouse plugins) |
| B "value and history" | label and value on top, secondary value and caption below, a graph of the last 30 readings across the bottom half |
| C "ring gauge" | a 270-degree gauge with the value inside on the left, label, secondary value and caption on the right |
| D "two rows" | two related readings (usage and clock, used and free, download and upload), each with a thin bar; an alert inverts the first value; no caption line, so "OFFLINE" and "NO ACCESS" show only as dimmed values |

| Theme | Description |
|---|---|
| mono | white on black, like Stream Dock's built-in knobs; alerts as a white badge; offline and missing in grey. The default |
| status | mono, plus amber for high and red for critical (value, bar or graph, badge) |
| accent | cyan bars, rings and graphs, plus amber and red for warnings |

Chosen layout: **B "value and history"** (knob press switches to a "value" view drawn like layout A, value and
bar). Default theme: **mono** (the skill's rule). Colour themes offered through the `theme` setting: **status** and
**accent**.

| State | mono | status | accent |
|---|---|---|---|
| normal | white | white | `#22d3ee` |
| high | white badge | `#f5a623` | `#f5a623` |
| critical | white badge | `#ef4444` | `#ef4444` |
| offline, missing | `#5a5a5a` | `#5a5a5a` | `#5a5a5a` |

## Key face

Keys draw the live value too. Mockups at 144x144 with the same states, themes and letters as the control bar:
`docs/design/key-round-1-a/sheet.png` (A "value and bar": label, large value, one line under it, level bar) and
`docs/design/key-round-1-b/sheet.png` (B "value and history": label, value, one line, history graph). On an
alert the line under the value becomes a badge.

Chosen: **B "value and history"** (the `view` setting switches a key to A, "value and bar").

## Regenerating

From the repository root, with `SKILL=<the building-streamdock-integrations skill folder>`:

- Icon sources: `design/icons/<icon>/<family>-<icon>.svg`; lint: `node $SKILL/scripts/svg-tools.mjs check design/icons`
- Icon sheets: `node $SKILL/scripts/svg-tools.mjs sheet --size key --columns 5 --title "Icons round 1 - 144" --out docs/design/icons-round-1 design/icons/plugin design/icons/cpu design/icons/gpu design/icons/memory design/icons/disk design/icons/network design/icons/sensors`
  (and `--size 72x72 --out docs/design/icons-round-1-72`)
- Colour treatments: `node $SKILL/scripts/svg-tools.mjs treat design/icons/cpu/rounded-cpu.svg --treatment all --accent "#22d3ee" --accent2 "#a78bfa" --out design/colour/1-cpu-cyan`
  (plus `--treatment off`), then `sheet --size key --columns 7 --out docs/design/colour-round-1 design/colour`
- States: edit `design/make-states.mjs`, run `node design/make-states.mjs` (writes `design/states.json`)
- Mockups: `node $SKILL/scripts/svg-tools.mjs mockup design/control-bar-a.svg --states design/states.json --out design/knob/mockups-a`
  (b, c, d likewise; keys: `design/key-a.svg`, `design/key-b.svg` into `design/key/mockups-a`, `-b`), then
  `sheet --size knob --columns 3 --out docs/design/control-bar-round-1-a design/knob/mockups-a` (keys: `--size key`)
- PNG of a sheet without the resvg renderer: open `sheet.svg` in headless Chrome at the size in its root element
  and take a screenshot.
- The plugin's icons: `design/final/` holds the chosen SVGs under the image names (`plugin`, `category`,
  `icon-<action>`, `key-<action>`); `uv run python scripts/export_icons.py --chrome <chrome> --workdir <dir>` renders
  them white on transparent at the manifest's sizes (144, 56, 72, 144) with headless Chrome, the same job as the
  skill's `svg-tools.mjs export` without the optional resvg renderer.
- The device pictures are drawn by `src/system_monitor/adapters/render/pictures.py` (Pillow, the built-in Aileron
  font, which has the degree sign) to match the chosen mockups; `scripts/screenshots.py` regenerates
  `docs/images/` from it.

## As implemented

The renderer follows the chosen mockups (knob layout B, its "value" view = layout A; key face B, its "value" view =
key A; the three themes and the state colours above), with these small differences: a dimmed key (offline,
missing) draws its line under the value in grey rather than `#bdbdbd`; while waiting for the first reading a key
shows the metric's caption on that line; captions and labels shrink (down to 60 %) and are cut with an ellipsis when
they do not fit. On a mono key a warning's badge carries the secondary value (as in the mockups), so high and
critical look alike there; the colour themes tell them apart.
