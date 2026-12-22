# Development

## Set-up

This is the System Monitor plugin for MiraBox Stream Dock (and its command line and library). The project uses
[uv](https://docs.astral.sh/uv/) and Python 3.12.

```bash
uv sync                 # create .venv with the runtime and dev dependencies
uv run pytest -q        # all tests with branch coverage (fails under 90 %), incl. an end-to-end run
uv run ruff check .     # lint
uv run ruff format .    # format
```

The tests need no hardware and read no real sensor. Every source sits behind a port with a fake: the domain and the
application are tested with in-memory fakes (`tests/application/fakes.py`), the psutil gateways with fake psutil
modules, the Windows bindings (PDH, D3DKMT, DXGI, the storage query) with fake function tables that write the byte
layouts probed on a real PC, NVML with a fake `pynvml`, the macOS bindings with a fake IOKit / CoreFoundation / SMC,
and LibreHardwareMonitor with a fake opener and a real HTTP server on 127.0.0.1. `tests/adapters/windows/
test_windows_live.py` reads the real Windows APIs (read only) and runs only on Windows.

On the development PC something on the system resets or stalls some loopback HTTP connections (seen with the
standard library alone: 15 resets and 1 stall in 80 requests). The LibreHardwareMonitor client tries a reset or a
stalled answer again, but the real-socket tests in `tests/adapters/lhm/test_http.py` can still fail there now and then
on a stalled connect; run them again. They pass on Linux and passed in most Windows runs.

### Dev Container

`.devcontainer/` sets up the same environment in a container (uv, Python, gh, Claude Code, rtk), with the host's
`~/.claude` and `~/.config/gh` mounted. The container has no view of the host's hardware, so it sets
`SYSTEM_MONITOR_SIMULATOR=1`: the plugin and the command line use the simulated PC there.

### Maintenance

`.claude/skills/maintenance/SKILL.md` is the runbook for periodic maintenance (security fixes first, then the Dev
Container, the pinned GitHub Actions, Python and the dependencies, the upstream sources, and an optional patch
release). Claude Code runs it as `/maintenance`; it also works as a checklist by hand.

### Releasing with Claude Code

`.claude/skills/release/SKILL.md` is the runbook for publishing a version (see [Releasing](#releasing)). Claude Code
runs it as `/release` and asks before anything public happens.

## Layers and the dependency rule

The code is split into layers (Clean Architecture). Each layer imports only the layers inside it:

```
        composition roots: system_monitor/__init__.py + library.py (library), main.py (plugin), adapters/cli
                                      |
adapters:  system  windows  macos  linux  nvidia  lhm  simulator  render  streamdock  cli
                                      |
application:   ports   monitor   use_cases                         (what the program does, through ports)
                                      |
domain:   metrics  values  samples  rates  safety  errors          (pure rules, no I/O)
```

- **domain** is pure Python: no I/O, threads or clocks, no psutil, pynvml, ctypes, PIL or websocket. It knows the
  samples each source gives (`samples`), every metric of every action and how it is read, scaled and warned about
  (`metrics`), how numbers are written (`values`: ASCII plus the degree sign, which the built-in font has), rates
  from counters (`rates`), and the one request the plugin may send to another program (`safety`).
- **application** holds the shared samplers (`monitor`: one poller per source and instance, the fastest interval
  any key asked for, a history of 30 readings, the statuses waiting / ok / offline / missing) and the use cases
  (the menus' lists, one reading of everything). It reaches the outside only through the ports in
  `application/ports.py` (`CpuGateway`, `MemoryGateway`, `DiskGateway`, `NetworkGateway`, `GpuGateway`,
  `SensorGateway`, the `Machine` that bundles them, `Scheduler`, `Log`, all `typing.Protocol`, and `TaskRunner`).
- **adapters** implement the ports: `system` (psutil, every platform), `windows` (PDH, D3DKMT, DXGI, the storage
  query, through ctypes), `macos` (IOKit, the SMC, through ctypes), `linux` (psutil's hwmon sensors), `nvidia`
  (NVML), `lhm` (LibreHardwareMonitor's web server), `simulator` (a simulated PC), `render` (Pillow pictures from a
  plain `Picture`), `streamdock` (the runtime, the metric action and its presenter), `cli`.
- **composition roots** wire concrete adapters: the library facade (`system_monitor`, `library.py`, which picks
  the platform's machine lazily), the plugin (`system_monitor/main.py`) and the command line (`adapters/cli/app.py`).
  The root `main.py` and `cli.py` only put `src` on the path; they are the PyInstaller entry points.

`tests/test_architecture.py` reads every module's imports and fails when a layer imports an outer one, when the
domain or the application imports a device, picture or socket library, when `render` imports domain objects, when a
source adapter imports the Stream Dock, render or cli adapters, or when ctypes, pynvml or urllib appear outside the
adapters that own them.

## Layout

```
.
├── main.py, main.spec                    the plugin's entry point and PyInstaller build (SystemMonitor.exe)
├── cli.py, cli.spec                      the command line's entry point and PyInstaller build (system-monitor)
├── src/system_monitor/
│   ├── __init__.py, library.py           the library facade: open_machine(), snapshot(), the simulator switch
│   ├── main.py                           the plugin's composition root
│   ├── domain/                           metrics, values, samples, rates, safety, errors
│   ├── application/                      ports, monitor, use_cases
│   └── adapters/
│       ├── system/                       psutil: cpu, memory, disks (+ drive stats), network
│       ├── windows/                      pdh, d3dkmt, dxgi, storage, cpu, disks, gpu (ctypes, loaded lazily)
│       ├── macos/                        iokit, smc, gpu, sensors (ctypes, loaded lazily)
│       ├── linux.py                      hwmon sensors through psutil, the Linux machine
│       ├── nvidia/                       nvml (nvidia-ml-py, imported lazily)
│       ├── lhm/                          client (HTTP GET), parse (data.json), gateway and factory
│       ├── simulator/                    the simulated PC: scenarios 1, busy, minimal
│       ├── render/                       the pictures (layouts B and A, three themes)
│       ├── streamdock/                   runtime/ (SDK-derived), actions/ (the metric action), presenter, settings
│       └── cli/                          the system-monitor command line
├── com.unotakashi.systemmonitor.sdPlugin/  what goes into Stream Dock's plugins folder (manifest, property inspector, images)
├── design/                               icon and layout sources; design/final/ = the chosen icons
├── scripts/
│   ├── export_icons.py                   renders design/final/*.svg into the plugin folder (headless Chrome)
│   ├── screenshots.py                    draws docs/images through the presenter and renderer
│   ├── exe_smoke.py                      the built plugin against a fake Stream Dock (simulated, then real, read only)
│   ├── cli_smoke.py                      the built command line (simulated, then real, read only)
│   ├── licenses.py                       the full licence texts of what the binaries bundle
│   └── package.py                        the release files (plugin zip, command line archives)
├── tests/                                by layer, plus e2e, architecture, packaging, plugin folder, workflows
└── docs/
```

## Running with the simulated PC

Set `SYSTEM_MONITOR_SIMULATOR=1` and the plugin (and the library, and the command line) reads the simulated PC
(`src/system_monitor/adapters/simulator/`) instead of this computer: an i9-like CPU, an RTX 4090, C:, D: and E:,
an Ethernet adapter and LibreHardwareMonitor-like fans and temperatures, with values that move on every read.
`busy` is the same PC working hard (high load, a hot GPU, C: almost full, to see the warnings) and `minimal` has no
GPU and no sensors (to see `N/A`). Only these names turn the simulator on; unset, `0`, `false`, `no` and `off` mean
this computer, and any other value is refused: the command line exits with 2 and the plugin logs it and does not
start. This works on any OS, also inside Stream Dock, to try the pictures, the menus and the gestures.

## The command line

```bash
uv run python cli.py --simulator status
uv run python cli.py --simulator busy status --json
uv run python cli.py status                 # this computer (read only)
uv run python cli.py list
```

WSL sees its own Linux, not the Windows hardware: to read Windows, use the Windows uv from a Windows clone
(`uv.exe sync`, then `uv.exe run --frozen python cli.py status`). `status` and `list` only read. Never run anything
elevated, and never touch LibreHardwareMonitor beyond reading its `data.json` (`--lhm`).

## Building

PyInstaller cannot cross-compile: build each executable on the system it is for (or let CI do it).

The plugin (Windows and macOS; `CodePathWin` / `CodePathMac` in the manifest name the two binaries):

```bash
uv sync --frozen
uv run --frozen pyinstaller --noconfirm main.spec      # dist/SystemMonitor.exe on Windows, dist/SystemMonitor on macOS
uv run --frozen python scripts/exe_smoke.py              # the end-to-end checks against the binary
uv run --frozen pyinstaller --noconfirm cli.spec       # dist/system-monitor(.exe)
uv run --frozen python scripts/cli_smoke.py
uv run --frozen python scripts/licenses.py --platform windows-x86_64 --build build/cli --build build/main \
    --out dist/THIRD_PARTY_LICENSES-windows-x86_64.txt
uv run --frozen python scripts/package.py plugin --win dist/SystemMonitor.exe \
    --licenses dist/THIRD_PARTY_LICENSES-windows-x86_64.txt   # and/or --mac dist/SystemMonitor with its licences
uv run --frozen python scripts/package.py cli --binary dist/system-monitor.exe --platform windows-x86_64 \
    --licenses dist/THIRD_PARTY_LICENSES-windows-x86_64.txt
```

From WSL, run these with the Windows `uv.exe` in a Windows clone (for example
`C:\Users\<you>\source\MiraBox-System-Monitor-Plugin`). The platform adapters, NVML and the LibreHardwareMonitor
reader are imported lazily, so both specs bundle every module of `LAZY_ADAPTERS` (read from the source tree) as
hidden imports, plus `pynvml` (not on macOS) and Pillow's font module (plugin only). `exe_smoke.py` and
`cli_smoke.py` also read the real computer (read only), which proves the frozen binaries load their native
bindings; `exe_smoke.py` runs two busy loops meanwhile and checks, through the readings the plugin logs with
`SYSTEM_MONITOR_TRACE=1`, that the CPU usage and the busiest core are plausible. `scripts/licenses.py` reads what PyInstaller bundled from its tables of contents and writes the exact
version and full licence text of each part; it fails when anything has none. Nothing bundled carries a source
obligation, so releases attach no source packages.

To try a build in Stream Dock (ask first if it is not your machine): quit Stream Dock, unzip the plugin zip into its
plugins folder (Windows `%APPDATA%\HotSpot\StreamDock\plugins\`, macOS
`~/Library/Application Support/HotSpot/StreamDock/plugins/`), start Stream Dock. New actions and manifest changes
are only read at start-up.

## Images

- The icons (`com.unotakashi.systemmonitor.sdPlugin/static/img`) come from `design/final/*.svg` (the "filled" family
  the user chose). After changing one: `uv run python scripts/export_icons.py --chrome <chrome executable>
  --workdir <a folder Chrome can write>` and commit the PNGs. (The skill's `svg-tools.mjs export` does the same with
  the optional resvg renderer.) `tests/test_plugin_folder.py` checks their sizes and sources.
- `scripts/screenshots.py` draws `docs/images` through the real presenter and renderer from fixed samples. Run it
  after changing `adapters/render` or the presenter and commit the results; CI fails when they differ.
- The design sheets (`docs/design/`) come from `design/` with the skill's `svg-tools.mjs` (see
  [design.md](design.md)).

## Releasing

1. Update the version in `pyproject.toml`, `com.unotakashi.systemmonitor.sdPlugin/manifest.json` **and**
   `src/system_monitor/_version.py` (and `uv lock`; a test checks they agree), and move the `CHANGELOG.md` entries
   into a section `## [x.y.z] - YYYY-MM-DD`.
2. Commit, then tag and push: `git tag vX.Y.Z && git push origin vX.Y.Z`.
3. The release workflow (`release.yml`) runs the same lint, tests and image check as CI on the tagged commit
   (`test.yml`) and (`build.yml`) builds and tests the plugin binaries on Windows and macOS and the command line on
   Windows, macOS and Linux, checks the tag against the versions, assembles the plugin zip, and publishes a GitHub
   release with the files, `SHA256SUMS.txt` and build provenance attestations, using the CHANGELOG section as the
   notes.
4. Check the release: the files are there, `sha256sum -c SHA256SUMS.txt` passes on a download, and
   `gh attestation verify <file> --repo Uno-Takashi/MiraBox-System-Monitor-Plugin` succeeds.

The full checklist is the release skill (`.claude/skills/release/SKILL.md`).
