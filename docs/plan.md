# Integration plan: System Monitor

Confirmed by the user on 2026-12-22 (the choices are at the end). The feasibility check behind it is
[feasibility.md](feasibility.md), the designs are in [design.md](design.md).

## Goal

Show the PC's common hardware metrics on MiraBox Stream Dock: CPU and GPU load, memory, fan speeds, SSD/HDD
usage, free space and activity, temperatures and network throughput, on the N4 Pro's control bar (one metric
per knob segment) and on keys. Read only: the plugin never changes anything on the PC.

## Environment

- Source: the local PC through operating-system and driver APIs (no cloud service, no account). Development PC:
  Windows 11 Pro, ASUS PRIME Z790-P, Core i9-14900KF, GeForce RTX 4090, NVMe SSD + SATA HDD.
- Stream Dock device: N4 Pro (keys 144x144, knob segment 176x112), Stream Dock 3.10.206.1211.
- Operating systems: Windows 10/11 x64 (developed and tested here); macOS on Apple silicon (built and smoke-tested
  by CI only, test procedure in [testing-macos.md](testing-macos.md)), if the user keeps it in scope.
- Plugin id: `com.unotakashi.systemmonitor`; name "System Monitor"; language Python 3.12 (the skill's default
  stack, like the sibling plugins), PyInstaller per OS in CI. Like the siblings, also a command line
  (`system-monitor status`) that prints every metric and its source: handy for bug reports and the macOS test.

## Actions

Six actions, one per kind of hardware. Each works on a key and on a knob, and each has a list of metrics
(the first is the default). The user chooses the metric (and the drive, GPU or adapter) in the property
inspector; turning a knob or pressing a key steps through that action's metrics.

| UUID suffix | Controller | Shows (metrics, default first) | Key press | Knob turn | Knob press | Settings |
|---|---|---|---|---|---|---|
| `cpu` | Keypad, Knob | usage %, busiest core %, clock GHz, temperature (external source only) | next metric (wraps) | next / previous metric | switch view (value / history) | metric, view, theme, warning levels |
| `gpu` | Keypad, Knob | usage %, VRAM used, temperature, fan rpm / %, power W, clock | same | same | same | GPU (if several), metric, view, theme, warning levels |
| `memory` | Keypad, Knob | used %, used / total GB, swap / commit % | same | same | same | metric, view, theme, warning levels |
| `disk` | Keypad, Knob | used %, free space, activity %, read / write MB/s, temperature | same | same | same | drive (C:, D:...), metric, view, theme, warning levels |
| `network` | Keypad, Knob | download, upload, both (two rows) | same | same | same | adapter (default: all physical adapters), unit (bit/s or byte/s), view, theme |
| `sensors` | Keypad, Knob | one fan rpm or temperature chosen by name | same | next / previous sensor | same | source (LibreHardwareMonitor on Windows, SMC on macOS), sensor, view, theme, warning levels |

Gesture defaults from the skill: act on key release (`keyUp`) and knob release (`dialUp`). The skill's default
for a knob is to stop at its ends; for a list of metrics wrapping around may feel more natural (decision 5).

## Service calls

Every read is local. One shared sampler per source serves all controls that show it, and runs only while at
least one such control is visible.

| Gesture or timer | Call | Read / write | Expected latency |
|---|---|---|---|
| every 1 s while visible (CPU, memory, network, disk activity) | psutil; PDH query (`% Processor Utility`, `% Processor Performance`, `PhysicalDisk % Idle Time`) | read | 5-16 ms for one full cycle (measured) |
| every 1 s while visible (GPU) | NVML (usage, memory, temperature, fan, power, clock); PDH `GPU Engine` and D3DKMT for other vendors | read | under 1 ms per NVML call; PDH 1.6 ms (measured) |
| every 2 s while visible (temperatures, fans) | `IOCTL_STORAGE_QUERY_PROPERTY` (disk temperature), D3DKMT (GPU temperature, fan), `GET http://127.0.0.1:8085/data.json` (LibreHardwareMonitor, opt-in) | read | storage 56 ms for both drives (measured); HTTP: 1 s timeout |
| every 30 s while visible (free space) | `psutil.disk_usage` | read | < 1 ms |
| key press, knob turn or press | nothing: the next metric comes from the sampler's cache | - | redraw only |

Polling budget: no quota (local). Measured load of a 1 s poll of everything: 0.3 % of one CPU core, 52 MB.
Refresh interval as a setting (0.5 / 1 / 2 / 5 s), 1 s by default.

### As implemented (differences from this plan)

- **Python** is 3.14 since the maintenance of 2027-01-02 (this plan said 3.12).
- **Network** has two metrics, download and upload; each shows the other direction on its second line. There is
  no "both (two rows)" metric (the chosen layout B has one value and its graph).
- **Polling**: every source is read at the action's refresh (0.5 / 1 / 2 / 5 s, 1 s by default; the fastest of the
  keys and knobs that share a source), not at fixed per-family intervals. The drive temperature query is cached for
  30 s inside the Windows adapter, the volume list for 10 s, the hardware-adapter table for 10 s.
- **LibreHardwareMonitor**: polled at the action's refresh with a 1.5 s timeout; a connection reset or a stalled
  answer is tried again (three attempts), a connect timeout is not, and redirects are never followed.
- **GPU ids**: NVIDIA GPUs are saved as `nvml:<uuid>`, others as stable `dxgi:<vendor>:<device>:<subsystem>:<revision>`
  ids (LUIDs change at every start of Windows).
- **CPU usage** (time-based) is computed from `psutil.cpu_times` kept in the gateway (psutil's own `cpu_percent`
  keeps its state per thread, and every reading runs on a new thread).
- **"All adapters"** on Windows are the adapters `GetIfTable2` marks as hardware (the table read again at once, at
  most every second, for a name it does not have yet); the name filter is the fallback. The Adapter menu lists every
  adapter that is up, virtual ones included.
- **Command line**: `status --interval` takes 0.1 to 10 s. Each source is read again after the interval plus the rest
  of both passes; above 15 s in all, usage and rates restart (N/A), and below 0.1 s they are noise.

## Feedback

- Nothing read yet: `--`.
- Warning levels (settings, defaults): usage 85 % high / 95 % critical; disk space used 90 % / 95 %;
  temperatures per kind (CPU 85 / 95 °C, GPU 80 / 90 °C, drives 65 / 75 °C, other sensors 80 / 90 °C). Mono theme: a
  white badge ("HIGH", "LOW SPACE"); colour themes: amber and red.
- A metric that needs a source the user does not have, or that the hardware lacks: "N/A" with "NO ACCESS" or
  "NO SENSOR" (for example CPU temperature without LibreHardwareMonitor).
- Source stopped (LibreHardwareMonitor closed, GPU driver restarting): the last value dimmed with "OFFLINE".
- The GPU fan at 0 rpm in zero-RPM mode: "0 rpm" with "IDLE", not an error.
- `showAlert` only when an action cannot work at all (for example its drive vanished).

## Credentials

None for the built-in sources. If the user protects LibreHardwareMonitor's web server with a password, the
plugin reads the user name and password from the environment (`SYSTEM_MONITOR_LHM_USER`,
`SYSTEM_MONITOR_LHM_PASSWORD`) or a `credentials.env` the user creates next to the executable; never from
settings, the manifest or the code.

## Safety

- Allowed writes: none. The plugin only reads.
- Never send: LibreHardwareMonitor's `Sensor?action=Set` or anything but `GET /data.json`; any method of the ASUS
  WMI class `ASUSManagement` (it can write the SMBus, fan curves and BIOS settings); any request to a non-loopback
  address; anything that installs a driver or service or asks for elevation.
- Never stop, restart or reconfigure Armoury Crate, iCUE, LibreHardwareMonitor or HWiNFO.
- Needs the user present: installing into Stream Dock and restarting it.

## Tests

- Tests never read the real machine's sensors: every source sits behind a port with an in-memory fake (CPU,
  memory, disks, network, NVML, PDH, D3DKMT, storage IOCTL, SMC) and a local fake HTTP server for
  LibreHardwareMonitor's `data.json`, plus the skill's fake Stream Dock for end-to-end runs.
- A separate, opt-in read-only live test on Windows (like the siblings' `test_windows_live.py`) checks the real
  adapters on the developer's PC.

## Engineering choices (decided here, with reasons)

- Clean Architecture like the sibling plugins (domain, application, adapters, composition roots), so every source is
  a replaceable adapter and the tests run without hardware.
- ctypes for PDH, D3DKMT and the storage IOCTL instead of pywin32: fewer bundled binaries; nvidia-ml-py (BSD-3)
  for NVML, loaded lazily so PCs without NVIDIA simply skip it; psutil (BSD-3) everywhere.
- English PDH counter names through `PdhAddEnglishCounter`, because counter names are localised (this PC is
  Japanese).
- Disk letters are mapped to physical disks through the PDH instance names ("0 D: E:"), so the disk action can
  show a volume's free space and its drive's activity and temperature together.

## Choices made by the user (2026-12-22)

1. Six actions (cpu, gpu, memory, disk, network, sensors), each on keys and knobs, with the metric lists above.
2. Fans and CPU / board temperatures on Windows: opt-in, read only, from LibreHardwareMonitor's local web server;
   otherwise "N/A / NO ACCESS".
3. CPU usage on Windows: Task Manager style by default, a setting for time-based usage.
4. macOS in the first version (built and smoke-tested by CI, test procedure for later).
5. Knob turn steps through the metrics and **stops at the ends**; a key press steps to the next metric and wraps.
6. Knob press toggles the view between **history** (value and graph, the default) and **value** (value and bar).
7. Refresh 0.5 / 1 / 2 / 5 s, 1 s by default; warning levels per metric with the defaults above.
8. Designs: [design.md](design.md).
