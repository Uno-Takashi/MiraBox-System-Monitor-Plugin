# System Monitor for MiraBox Stream Dock

[![CI](https://github.com/Uno-Takashi/MiraBox-System-Monitor-Plugin/actions/workflows/ci.yml/badge.svg)](https://github.com/Uno-Takashi/MiraBox-System-Monitor-Plugin/actions/workflows/ci.yml)
[![Coverage](https://raw.githubusercontent.com/Uno-Takashi/MiraBox-System-Monitor-Plugin/python-coverage-comment-action-data/badge.svg)](https://github.com/Uno-Takashi/MiraBox-System-Monitor-Plugin/tree/python-coverage-comment-action-data)
[![Release](https://img.shields.io/github/v/release/Uno-Takashi/MiraBox-System-Monitor-Plugin)](https://github.com/Uno-Takashi/MiraBox-System-Monitor-Plugin/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/Uno-Takashi/MiraBox-System-Monitor-Plugin/total)](https://github.com/Uno-Takashi/MiraBox-System-Monitor-Plugin/releases)
![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux%20(CLI)-informational)
![Python](https://img.shields.io/badge/python-3.14-3776AB?logo=python&logoColor=white)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A [MiraBox Stream Dock](https://www.mirabox.com/) plugin that shows your computer's **CPU, GPU, memory, disks,
network, fans and temperatures** on keys and on the N4 Pro's knobs, each with **a graph of the last readings**.
Turn a knob or press a key to step through the metrics. It only reads, and it never needs administrator rights.

**Unofficial**: this project is not affiliated with, endorsed by or supported by MiraBox, LibreHardwareMonitor,
NVIDIA, Microsoft or Apple.

## Features

- **Six actions**, each on a key or a knob: CPU, GPU, Memory, Disk, Network, and Fans & Temperatures.
- **Knob** (control bar, 176 x 112): the value with a history graph (the default) or with a bar; **turn** for the
  next or previous metric (it stops at the first and the last), **press** (or tap the screen above it) to switch
  between graph and bar.
- **Key** (144 x 144): the same picture; **press** for the next metric (after the last it starts again).
- **Warnings**: each metric with sensible levels (CPU 85 / 95 %, C: drive 90 / 95 % full, GPU 80 / 90 °C, ...)
  shows a badge ("HIGH", "HOT", "LOW SPACE"); the levels can be changed per metric.
- **Themes**: white (like Stream Dock's own knobs, the default), white with warnings in amber and red, or cyan.
- **CPU usage like Task Manager** on Windows (or time-based usage, as on macOS), the real clock, the busiest core.
- **GPU**: usage, video memory, temperature, fan, power and clock for NVIDIA cards (NVML, ships with the driver);
  other GPUs through Windows' own counters (usage, memory, temperature and fan where the driver reports them).
- **Disks**: used and free space of any drive, its activity, read and write rates, and its temperature (NVMe and
  SATA, read without administrator rights).
- **Network**: download and upload of one adapter or all physical adapters together, in Mb/s or MB/s. On Windows
  "all adapters" are the ones Windows marks as hardware, so virtual switches (WSL, Hyper-V) and VPN adapters are
  left out (expected for VPN adapters; not tried with one); elsewhere a name filter decides, which cannot recognise
  every VPN adapter. The Adapter menu lists every adapter that is up, so a VPN adapter can also be followed alone.
- **Fans and the CPU temperature**: on macOS from the SMC; on Windows they need a kernel driver, so the plugin
  reads them from [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) when you run
  it yourself and turn the option on (see [below](#fans-and-the-cpu-temperature-on-windows)).
- One reader per source, however many keys show it, and only while one is visible: about 0.3 % of one CPU core at
  the default refresh of one second (the figure of the feasibility probe on the development PC, an i9-14900KF on
  Windows 11, reading everything once a second; not measured on other machines).

### Knob

![Knob pictures: CPU usage, GPU under load, C: almost full, GPU fan stopped, CPU temperature without LibreHardwareMonitor, LibreHardwareMonitor closed, download, the value view](docs/images/knob-states.png)

### Key

![The same pictures on keys](docs/images/key-states.png)

### Themes

![The first three pictures in the white, status and cyan themes](docs/images/themes.png)

## Requirements

| | |
|---|---|
| MiraBox Stream Dock | MiraBox Stream Dock software on Windows 10 / 11 or macOS 11+ (Apple silicon). Knobs need a device with knobs and a control bar, such as the **N4 Pro**; keys work on any device. |
| Windows | Nothing else. NVIDIA GPUs need the NVIDIA driver (it brings NVML). Board fans and the CPU temperature need LibreHardwareMonitor, optional. |
| macOS | Nothing else (Apple silicon). |

| Platform | Status |
|---|---|
| Windows 11, Intel Core i9-14900KF, ASUS PRIME Z790-P, GeForce RTX 4090, NVMe SSD and SATA HDD | every source read on the real PC, unelevated (CPU, memory, GPU through NVML and through Windows' counters, disks with temperatures, network); the binaries built and smoke-tested there; **tried in MiraBox Stream Dock 3.10.206 on an N4 Pro E**: the CPU, GPU, memory and disk actions on the knobs (values, history graphs, turning, pressing, themes); keys not yet tried on the device |
| Windows with an AMD or Intel GPU | expected through Windows' counters; untested |
| Windows with LibreHardwareMonitor | tested against a simulated LibreHardwareMonitor and its published data format only |
| macOS (Apple silicon) | built and smoke-tested by CI only, never run on a Mac: see [docs/testing-macos.md](docs/testing-macos.md) to test it |
| Linux | the command line only (Stream Dock has no Linux version) |

## Install

Every [release](https://github.com/Uno-Takashi/MiraBox-System-Monitor-Plugin/releases/latest) has:

| File | For |
|---|---|
| `com.unotakashi.systemmonitor.sdPlugin.zip` | the MiraBox Stream Dock plugin, for Windows and macOS (one zip for both) |
| `system-monitor-<version>-windows-x86_64.zip` | the [command line](#command-line) on Windows |
| `system-monitor-<version>-macos-arm64.tar.gz` | the command line on macOS (Apple silicon) |
| `system-monitor-<version>-linux-x86_64.tar.gz` | the command line on Linux |
| `SHA256SUMS.txt` | checksums of the files above |

The builds are made by [GitHub Actions](.github/workflows/build.yml) from the tagged commit, with build provenance
attestations (`gh attestation verify <file> --repo Uno-Takashi/MiraBox-System-Monitor-Plugin`).

### The plugin

1. Download `com.unotakashi.systemmonitor.sdPlugin.zip`.
2. Quit MiraBox Stream Dock (Windows: right-click the tray icon, then Exit; macOS: quit it from the menu bar).
3. Unzip it into Stream Dock's plugins folder, so that you get a `com.unotakashi.systemmonitor.sdPlugin` folder
   there:
   - Windows: `%APPDATA%\HotSpot\StreamDock\plugins\`
   - macOS: `~/Library/Application Support/HotSpot/StreamDock/plugins/`
4. Start Stream Dock. The actions are in the **System Monitor** category.

To update, quit Stream Dock and replace the folder (keep a `credentials.env` you created there). To uninstall, quit
Stream Dock and delete the folder.

The binaries are not code-signed. Windows SmartScreen or an antivirus may warn about `SystemMonitor.exe`; on macOS,
if Gatekeeper blocks the plugin, remove the quarantine flag once:
`xattr -dr com.apple.quarantine ~/Library/Application\ Support/HotSpot/StreamDock/plugins/com.unotakashi.systemmonitor.sdPlugin`.

## Usage

Drag an action from the **System Monitor** category onto a key or a knob.

| Action | Metrics (the first is the default) |
|---|---|
| CPU | usage, busiest core, clock, temperature |
| GPU | usage, memory (VRAM), temperature, fan, power, clock |
| Memory | used (%), used (GB), swap / page file |
| Disk | used (%), free space, activity, read, write, temperature |
| Network | download, upload |
| Fans & Temperatures | every fan and temperature the sensor source reports (fans first) |

Settings (the action's settings panel):

| Setting | Choices |
|---|---|
| Shows / Sensor | the metric (Fans & Temperatures: the sensor; by default the first fan, or the first sensor when there is no fan) |
| GPU / Drive / Adapter | GPU, Disk and Network only: which one (default: the first GPU, the system drive, all physical adapters) |
| View | value and history graph (default) / value and bar |
| Theme | white (default) / white with warnings in colour / cyan with warnings in colour |
| Refresh | every 0.5 / 1 (default) / 2 / 5 seconds |
| CPU usage | CPU only: like Task Manager (default; Windows' "% Processor Utility", scaled by the clock, capped at 100 %) / time-based (the share of time not idle, as on macOS and Linux) |
| Unit | Network only: bits (Mb/s, default) / bytes (MB/s) per second |
| Warn at / critical at | the warning levels of the metric shown, in its unit (sizes and free space: the % in use); empty = the default, "off" = no warnings |
| Fans & temps, LHM port | CPU and Fans & Temperatures on Windows: read LibreHardwareMonitor (off by default), and its port (8085) |

| On screen | Meaning |
|---|---|
| `--` | No reading yet (usage and rates need two readings, one refresh apart). |
| `N/A` and `NO ACCESS` | The value needs administrator rights: on Windows, board fans and the CPU temperature without LibreHardwareMonitor. |
| `N/A` and `NO SENSOR` | This computer has no such sensor (no NVIDIA or Windows GPU data, no fan, a drive without a temperature). |
| `N/A` and `NOT FOUND` | The drive, GPU, adapter or sensor chosen in the settings is not there. |
| Grey value and `OFFLINE` | The source stopped answering (LibreHardwareMonitor closed); the last value stays, dimmed. |
| `IDLE` | A fan at 0 rpm (many GPUs stop their fans when idle). |
| A badge: `HIGH`, `HOT`, `LOW SPACE`, `CRITICAL` | Above the warning level of that metric (on a key, the badge shows the secondary value). |
| ⚠ after a key press | Fans & Temperatures before its first reading: nothing to step through yet. |

## Fans and the CPU temperature on Windows

Windows lets no ordinary program read the motherboard's fans or the CPU's temperature: that takes a kernel driver
and administrator rights. The plugin never asks for either, never installs a driver and never starts another
program. It can read those values from **LibreHardwareMonitor**, if you run it yourself:

1. Install [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases) **0.9.5 or
   later** (MPL-2.0). These versions use the signed PawnIO driver instead of WinRing0, which Microsoft Defender
   flags and Microsoft's vulnerable driver blocklist blocks. LibreHardwareMonitor runs as administrator.
2. In LibreHardwareMonitor, turn on its **Remote Web Server** (in the Options menu). Keep it on **this computer
   only**: if your version lets you choose the address it listens on, choose `127.0.0.1`. By default it may listen
   on every network interface without a password, and the same server also accepts requests that change fan
   speeds, so set a **user name and password** if your version offers it, and do not open its port in the firewall.
   (Menu names differ a little between versions.)
3. In the plugin's settings of a CPU or Fans & Temperatures action, set **Fans & temps** to "Read
   LibreHardwareMonitor" (and the port, if you changed it from 8085).
4. If you set a password, give it to the plugin through the environment (`SYSTEM_MONITOR_LHM_USER`,
   `SYSTEM_MONITOR_LHM_PASSWORD`) or a file `credentials.env` next to `SystemMonitor.exe` (or the file
   `SYSTEM_MONITOR_CREDENTIALS_FILE` names):
   ```ini
   SYSTEM_MONITOR_LHM_USER=me
   SYSTEM_MONITOR_LHM_PASSWORD=my password
   ```
   Restart Stream Dock after creating or changing it. The plugin reads only these two lines and never logs them.

The plugin sends exactly one kind of request: `GET http://127.0.0.1:<port>/data.json`, the sensor list (a rule in
`src/system_monitor/domain/safety.py` refuses anything else). It never asks for another address, path or method.

Some anti-cheat systems refuse to start games while a hardware-monitoring driver is loaded (FACEIT blocked PawnIO
versions before 2.1.0 / 2.2.0, for example): close LibreHardwareMonitor before playing such a game, or keep the
option off. HWiNFO and a bundled administrator helper were considered and are not used: see
[docs/feasibility.md](docs/feasibility.md).

## How it works

Everything is read from the operating system and the GPU driver, without administrator rights: psutil on every
system; on Windows the performance counters (Task Manager's CPU utility and clock, drive activity, GPU engines),
NVML for NVIDIA GPUs, DXGI and D3DKMT for the other GPUs' names, memory, temperature and fan, and the storage
driver's temperature query for drives; on macOS IOKit for the GPU and the SMC for temperatures and fans. Every
source, its request and what was verified: [docs/sources.md](docs/sources.md).

## Command line

`system-monitor` prints every metric the plugin can show, read once (twice, a second apart, so usage and rates
cover that second). It only reads. MiraBox Stream Dock is not needed. Download the file for your system from the
[latest release](https://github.com/Uno-Takashi/MiraBox-System-Monitor-Plugin/releases/latest), or run it from a
checkout with `uv run python cli.py`.

```console
$ system-monitor status
System Monitor 0.1.0 on windows

CPU  (psutil + PDH % Processor Utility, % Processor Performance x Processor Frequency)
  Usage                     14 %  5.15 GHz
  Busiest core              88 %  avg 14 %
  Clock                 5.15 GHz  14 %
  Temperature                N/A  NO ACCESS: fans and the CPU temperature need LibreHardwareMonitor: ...
...
$ system-monitor list
$ system-monitor status --json --lhm
```

| Command | What it does |
|---|---|
| `system-monitor status [--json] [--volume ID] [--gpu ID] [--adapter ID] [--interval S] [--lhm] [--lhm-port N]` | every metric with its value, or why it is missing (`--interval`: seconds between the two readings, 0.1 to 10; default 1) |
| `system-monitor list [--json] [--lhm] [--lhm-port N]` | the GPUs, volumes, network adapters and sensors, with the ids the settings use |
| `system-monitor --simulator [1\|busy\|minimal] ...` | the same on a simulated PC (also `SYSTEM_MONITOR_SIMULATOR=1`; `0`, `false`, `no` or `off` mean this computer; any other value is refused) |
| `system-monitor --version` | the version |

Exit codes: `0` done (also when some sources are missing), `1` an unexpected error, `2` usage or a refused
simulator value. On Linux the fans and temperatures come from psutil (hwmon), which needs no extra rights.

### As a Python library

`src/system_monitor/` works on its own (it needs Python 3.14 or later, `psutil`, and `nvidia-ml-py` for NVIDIA GPUs;
put `src` on the Python path):

```python
from system_monitor import METRICS, SensorOptions, open_machine, read, snapshot

machine = open_machine()  # this computer (or SYSTEM_MONITOR_SIMULATOR's scenario)
s = snapshot(machine, SensorOptions(lhm=False))  # every source read twice, one second apart
print(read(METRICS["cpu.usage"], s.samples["cpu"]))  # Reading(number=14.2, text='14', unit='%', sub='5.15 GHz', ...)
print(s.errors)  # {'sensors': NoAccess(...)} without LibreHardwareMonitor
```

## Troubleshooting

- The plugin writes a log to `%APPDATA%\HotSpot\StreamDock\plugins\com.unotakashi.systemmonitor.sdPlugin\logs\plugin.log`.
- `NO ACCESS` on the CPU temperature or the fans (Windows): see
  [Fans and the CPU temperature on Windows](#fans-and-the-cpu-temperature-on-windows).
- `OFFLINE` with LibreHardwareMonitor turned on: LibreHardwareMonitor is not running, its web server is off, or it
  listens on another port. Open `http://127.0.0.1:8085/data.json` in a browser on this computer to check.
- The CPU usage differs from Task Manager: choose "Like Task Manager" in the settings (the default on Windows).
- A GPU shows `NO SENSOR` for its fan or temperature: the driver does not report it to Windows.
- Run `system-monitor status` to see every value and where it comes from.
- To log every reading the plugin takes, start Stream Dock with the environment variable `SYSTEM_MONITOR_TRACE=1`
  (the readings go to the plugin's log; leave it off normally).

## Development

The code is organised in layers (Clean Architecture): a pure `domain` (metrics, formatting, warning levels, the
safety rule), an `application` layer (ports, the shared samplers, use cases), `adapters` (psutil, Windows, macOS,
Linux, NVIDIA, LibreHardwareMonitor, the simulator, pictures, Stream Dock, the command line) and composition roots
that wire them; a test enforces the dependency rule. Tests are organised the same way and run without hardware,
with branch coverage (at least 90 %).

See [docs/development.md](docs/development.md): set-up with [uv](https://docs.astral.sh/uv/), the layer map, tests,
the built-in simulator (`SYSTEM_MONITOR_SIMULATOR=1`, `busy` or `minimal`), building the plugin and the command
line, and releasing. Contributions are welcome: [CONTRIBUTING.md](CONTRIBUTING.md). AI coding agents: read
[AGENTS.md](AGENTS.md).

## Credits

- The plugin runtime is derived from the Python SDK of
  [MiraboxSpace/StreamDock-Plugin-SDK](https://github.com/MiraboxSpace/StreamDock-Plugin-SDK) (MIT).
- The macOS readers follow the techniques of [Stats](https://github.com/exelban/stats),
  [macmon](https://github.com/vladkens/macmon) and [actop](https://github.com/binlecode/actop) (all MIT; no code
  copied).
- Board fans and temperatures on Windows come from [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)
  (MPL-2.0), which you run yourself; it is not bundled.

See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

[MIT](LICENSE). This project is unofficial and not affiliated with or endorsed by MiraBox, LibreHardwareMonitor,
NVIDIA, Microsoft or Apple. Stream Dock, NVIDIA, Windows and macOS are trademarks of their respective owners.
