# AGENTS.md

Guidance for AI coding agents (Claude Code, Codex, Copilot and others) working on this repository.
Humans: see [README.md](README.md) and [docs/development.md](docs/development.md).

## What this is

A MiraBox Stream Dock plugin written in Python and packaged with PyInstaller as `SystemMonitor.exe` (Windows) and
`SystemMonitor` (macOS), plus a command line (`system-monitor`, also on Linux) and a Python library
(`system_monitor`). It shows CPU, GPU, memory, disk, network, fan and temperature metrics on keys (144x144) and on
N4 Pro knobs (the control bar, 176x112), with a history graph; a key press steps to the next metric (wraps), a knob
turn steps through them (stops at the ends), a knob press toggles the view (history / value). Six actions (cpu,
gpu, memory, disk, network, sensors), each on keys and knobs. Everything only reads, without administrator rights;
on Windows, board fans and the CPU temperature come from LibreHardwareMonitor's local web server when the user runs
it and turns the option on. Unofficial; not affiliated with MiraBox, LibreHardwareMonitor, NVIDIA, Microsoft or
Apple.

## Commands

```bash
uv sync                          # set up
uv run pytest -q                 # tests with branch coverage (fails under 90 %; it is at 100 %); no hardware needed
uv run ruff check . && uv run ruff format --check .
uv run python cli.py --simulator status     # the command line on the simulated PC (1, busy, minimal)
uv run python cli.py status                 # this computer, read only (WSL sees Linux, not Windows)
uv run python scripts/screenshots.py        # after changing adapters/render or the presenter (CI checks docs/images)
uv run python scripts/export_icons.py --chrome <chrome> --workdir <dir>   # after changing design/final/*.svg
```

Building: `uv run pyinstaller --noconfirm main.spec` (the plugin, on Windows or macOS; then `scripts/exe_smoke.py`)
and `uv run pyinstaller --noconfirm cli.spec` (the command line; then `scripts/cli_smoke.py`); then
`scripts/licenses.py` (the full licence texts of what the binaries bundle) and `scripts/package.py plugin|cli`. CI
(`ci.yml`) runs the checks (`test.yml`) and builds everything (`build.yml`) on every push to `main` and on every pull
request; a `v*` tag runs both again and publishes a release (`release.yml`). From WSL, build and read Windows with the Windows `uv.exe` in a
Windows clone.

Environment: `.devcontainer/` (the simulated PC, no hardware in the container). Periodic maintenance:
`.claude/skills/maintenance/SKILL.md` (`/maintenance`). Publishing a version: `.claude/skills/release/SKILL.md`
(`/release`).

## Layers (Clean Architecture)

`src/system_monitor/`, with the dependency rule enforced by `tests/test_architecture.py`:

```
domain  <-  application  <-  adapters  <-  composition roots
```

- `domain/` - pure Python, no I/O, threads or clocks; only `__future__`, `collections`, `dataclasses`, `enum`,
  `math`, `re`, `typing`. `samples` (what each source gives; `SensorSnapshot` with roles), `metrics` (every metric
  of every action: how it is read, its caption, warning levels and badge, `scaled`, `parse_levels`, `tone`, `step`),
  `values` (formatting: ASCII plus the degree sign), `rates` (`RateMeter`), `safety` (the one allowed request to
  LibreHardwareMonitor), `errors` (`NotAvailable`, `NoAccess`, `NotFound`, `SourceOffline`, `UnsafeRequest`).
- `application/` - imports only the domain (and `threading`). `ports` (`CpuGateway`, `MemoryGateway`,
  `DiskGateway`, `NetworkGateway`, `GpuGateway`, `SensorGateway`, `SensorOptions`, the `Machine` bundle, `Scheduler`,
  `Log`, `TaskRunner`), `monitor` (`Sampler`: one poller per source and instance at the fastest interval asked for,
  30 readings of history, statuses waiting / ok / offline / missing; `SamplerRegistry`, `Subscription`),
  `use_cases` (the menus' choices, `read_all` for the command line).
- `adapters/`:
  - `system/` - psutil gateways for every platform (`PsutilCpu`, `PsutilMemory`, `PsutilDisks` with a
    `DriveStats`, `PsutilDriveStats`, `PsutilNetwork` with the virtual-adapter filter).
  - `windows/` - ctypes bindings loaded lazily: `pdh` (English counter names), `d3dkmt`, `dxgi` (stable
    `dxgi:` GPU ids, matched to the current LUID), `storage` (`IOCTL_STORAGE_QUERY_PROPERTY`), `ifaces`
    (`GetIfTable2`'s hardware flag), and `cpu`, `disks`, `gpu` composing them; `windows_machine(sensors)`.
  - `macos/` - ctypes bindings loaded lazily: `iokit`, `smc` (commands 5, 8, 9 only), `gpu`, `sensors`;
    `macos_machine()`. Not tested on a Mac.
  - `linux.py` - hwmon sensors through psutil, `linux_machine()` (the command line only).
  - `nvidia/` - `NvmlGpus` (nvidia-ml-py, imported lazily, one lock around NVML).
  - `lhm/` - LibreHardwareMonitor: `client` (one GET, no proxy, timeout, basic auth from the environment or
    `credentials.env`), `parse` (the `data.json` tree, new and old formats, CPU and GPU roles), `gateway`
    (`LhmSensors`, `LhmFactory`: NoAccess unless the action turned it on).
  - `simulator/` - the simulated PC (`simulated_machine("1" | "busy" | "minimal")`).
  - `render/` - the pictures from a plain `Picture` view model (imports no domain or application).
  - `streamdock/` - `runtime/` (WebSocket, dispatch incl. touchTap, `Action`, `Timer`, `Logger`; derived from the
    MiraboxSpace SDK), `actions/` (`MetricAction` for all six UUID suffixes; `action_factory(registry)`),
    `presenter` (SourceView + settings -> Picture), `settings` (`ActionSettings.parse`).
  - `cli/` - `system-monitor` (`list`, `status`), a second composition root.
- Composition roots: `system_monitor/__init__.py` + `library.py` (`open_machine`, `snapshot`, the simulator switch
  `SYSTEM_MONITOR_SIMULATOR`, the platform machines imported lazily), `main.py` (the plugin), `adapters/cli/app.py`.
  The root `main.py` and `cli.py` only put `src` on the path (PyInstaller entry points).
- `com.unotakashi.systemmonitor.sdPlugin/`: manifest (six actions, Controllers Keypad and Knob), the property
  inspector (`index.html`, `pi.js`: binds `data-setting` fields, asks the plugin `{"request": "describe"}`, gets
  `{"describe": ...}` and `{"instances": ...}`), the icons exported from `design/final/`.
- `docs/sources.md`: every source and call, with what was verified. `docs/feasibility.md`, `docs/plan.md`,
  `docs/design.md`: the research and the user's decisions.

## Rules

- **Read only.** Nothing in this project writes to hardware, changes a setting or controls a fan. No driver, no
  service, no elevation, no install. New sources must read only and go behind a port.
- **LibreHardwareMonitor.** The only request is `GET http://127.0.0.1:<port>/data.json`, built by
  `domain.safety.lhm_url` and checked by `check_lhm_request` before every request. Never call `/Sensor`, `Set`,
  `ResetMinMax`, `ResetAllMinMax` or another host; never start, stop or configure LibreHardwareMonitor. Its use is
  opt-in per action (`lhm` setting).
- **Never touch** the ASUS WMI class `ASUSManagement` (it carries SMBus writes, fan curves and BIOS settings),
  Armoury Crate, iCUE or HWiNFO. The macOS SMC reader sends only commands 5, 8 and 9.
- **MiraBox Stream Dock.** Do not copy into its plugins folder, quit it or restart it unless the user asks.
- **Secrets.** Never read, print or copy any `.env` file or the user's `credentials.env`; credentials come from the
  environment in tests.
- **Dependency rule.** Inner layers never import outer ones; new domain code is pure; wire concrete adapters only in
  a composition root. ctypes only in `adapters/windows` and `adapters/macos`, pynvml only in `adapters/nvidia`,
  urllib only in `adapters/lhm`. Native libraries load lazily (never at import time), so every module imports on
  Linux for the tests.
- **Language.** Code, comments, docstrings, docs, commit messages and UI strings are in English. Write "MiraBox
  Stream Dock" in prose.
- **Style.** Python 3.12, ruff (line length 120). Keep modules small and typed. Explicit registration (actions in
  `adapters/streamdock/actions/__init__.py`; lazily imported adapters listed in `LAZY_ADAPTERS` of both specs).
- **Tests.** By layer (`tests/domain`, `tests/application` with `fakes.py`, `tests/adapters/*` with fake psutil,
  fake ctypes tables, fake NVML / IOKit, a local HTTP server for LibreHardwareMonitor, `tests/e2e`). Every behaviour
  change comes with tests that run without hardware. Never replace `time.sleep` itself (background timers would
  spin): patch the module's own name (`library.sleep`, `main.sleep`); `tests/conftest.py` fails a test that does.
  `tests/adapters/windows/test_windows_live.py` reads the real Windows APIs, on Windows only.
- **Pictures.** Change drawing only in `adapters/render`, the content only in the presenter; keep the chosen designs
  (knob layout B, key face B, value view = layout A; themes mono (default), status, accent) and ASCII text plus the
  degree sign (Pillow's built-in font lacks arrows and dashes). Regenerate `docs/images` with the script.
- **Versions.** `pyproject.toml`, `manifest.json` and `src/system_monitor/_version.py` carry the same version (a
  test checks it); the release workflow checks it against the tag. Add a `CHANGELOG.md` entry for user-visible
  changes. Never rename an action UUID or a setting key (placed keys would lose their settings).
- **Threads.** Reads happen only in the samplers' background jobs (and the menus' list jobs), never on the WebSocket
  thread. `MetricAction.show` always draws from the subscription's latest view.

## Gotchas

- WSL sees Linux, not the Windows hardware: read Windows with the Windows `uv.exe` from a Windows clone.
- PDH counter names are localised: always `PdhAddEnglishCounterW`. Rate counters (and psutil's CPU usage) need two
  readings: the first shows `--`.
- Windows' CPU "% Processor Utility" (Task Manager) is scaled by the clock and exceeds 100 % in turbo; the domain
  caps it. psutil's `cpu_freq()` on Windows gives only the base clock: the clock comes from PDH.
- psutil's `disk_io_counters().busy_time` is 0 on Windows: activity comes from PDH `% Idle Time`.
- Adapter names are localised ("イーサネット"): pictures show only ASCII names (`values.ascii_text`).
- The ACPI thermal zone is a fixed value on desktop boards: never use it as the CPU temperature.
- Many GPUs stop their fans at idle: 0 rpm is real ("IDLE"), not missing.
- Stream Dock must be quit before replacing `SystemMonitor.exe`, and reads the manifest only at start-up.
- The packaged Windows plugin has no console (`console=False`); logs go to `logs/plugin.log` next to the executable.
- `setImage` has no state field: the actions resend the whole picture when anything changes (and skip identical
  ones).
