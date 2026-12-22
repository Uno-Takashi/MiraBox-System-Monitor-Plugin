# Feasibility

Checked on 2026-12-22 for the System Monitor plugin (MiraBox Stream Dock, N4 Pro knobs and keys). Verdict:
**Go with limits** (approved by the user on 2026-12-22; the decisions are at the end).

## Summary

- **What works without administrator rights on Windows (verified on the development PC):** CPU usage, per-core
  maximum and clock; memory; GPU usage, VRAM, temperature, fan and power (NVIDIA, through NVML, plus a
  vendor-neutral WDDM fallback); every volume's used and free space; per-disk activity, throughput and
  temperature (NVMe SSD and SATA HDD); network throughput per adapter.
- **What does not:** motherboard fans (CPU_FAN, CHA_FAN...), the CPU package and core temperatures and the
  board temperatures (VRM, chipset). On Windows these need a ring-0 driver. The plugin runs as the signed-in
  user (Stream Dock starts it unelevated), so it can show them only by reading a monitoring app that the user
  installs and runs elevated (LibreHardwareMonitor's local web server, recommended; or HWiNFO). Without one, the
  control shows "N/A / NO ACCESS".
- **Interface:** local operating-system and driver APIs only, no cloud, no credentials: psutil, Windows
  performance counters (PDH), NVML (`nvml.dll`, shipped with the NVIDIA driver), `D3DKMTQueryAdapterInfo`,
  `IOCTL_STORAGE_QUERY_PROPERTY`. All reads; the plugin writes nothing to any device.
- **Limits:** none from a service. Cost measured: one poll of everything every second takes 5-16 ms and 0.3 % of
  one CPU core, 52 MB of memory (Python).
- **Operating systems:** Windows 11 verified (probe only, no plugin yet). macOS: research only, no Mac here;
  psutil metrics expected to work, GPU usage and SMC temperatures and fans likely without root, nothing tested.
- **Stream Dock:** 3.10.206.1211 installed on this PC; N4 Pro: keys 144x144, one knob's control-bar segment
  176x112 (verified by the sibling plugins on 3.10.206 with an N4 Pro E).

## Findings

| Question | Answer | Source | Checked |
|---|---|---|---|
| Interface exists and is documented | Yes for everything without admin: psutil (BSD-3), PDH counters, NVML (NVIDIA docs), `D3DKMT_ADAPTER_PERFDATA` (WDK docs; WDDM 2.4+), `StorageDeviceTemperatureProperty` (Win32 docs). Board fans and CPU temperature: no documented unprivileged interface on Windows. | see "Sources" | 2026-12-22 |
| Authentication and credentials | None for local sources. Optional: LibreHardwareMonitor's web server can be protected with basic auth; then the plugin needs that user name and password (environment or `credentials.env`, never settings). | LHM `HttpServer.cs` | 2026-12-22 |
| Rate limits, push or poll, latency | No quota. Poll locally: 1 s for load and throughput, 2 s for temperatures and fans, 30 s for free space. One full cycle 5-16 ms. NVML calls 0.01-0.7 ms each. | probe below | 2026-12-22 |
| Reach on Windows | Unelevated: all metrics but board fans and CPU/board temperatures (table below). PDH counter names are localised (this PC is ja-JP): use `PdhAddEnglishCounter`. Adapter names are localised too ("イーサネット"). | probe below | 2026-12-22 |
| Reach on macOS | psutil: CPU, memory, disk space and I/O, network. GPU usage: IORegistry `IOAccelerator` `PerformanceStatistics` (undocumented keys, no root, likely). Temperatures and fans: AppleSMC user client through IOKit (no root to read, key names change per chip, likely). No temperature or fan in psutil on macOS. SSD temperature unknown. powermetrics needs sudo (excluded). | research, sources [M1]-[M12] | 2026-12-22 |
| Stream Dock controls on the user's device | N4 Pro: knobs with a 176x112 control-bar segment each, keys 144x144; `dialRotate` ticks and `dialUp` press verified on an N4 Pro E (Stream Dock 3.10.206, Windows 11) by the sibling plugins. `touchTap` upstream only. | skill `references/hardware-notes.md` | 2026-12-22 |
| Exclusive access (vendor software, other processes) | Nothing exclusive for the unelevated sources. Armoury Crate (with its own driver `AsIO3.sys`), AsusFanControlService, a CPUID SDK driver (`cpuz160`) and iCUE run on this PC; the plugin does not talk to any of them. If the user adds LibreHardwareMonitor, it and the ASUS services both access the board's Super I/O chip: whether they disturb each other on this board is not verified. | probe below | 2026-12-22 |
| Write risks | The plugin sends no writes. Things it must never call: LibreHardwareMonitor's `Sensor?action=Set` (fan control), any method of the ASUS WMI class `ASUSManagement` (it carries `write_smbus_*`, `SetManualFanCurve`, `SetFanPolicy`, `LoadDefaults`, `SetBootOrder`), anything that installs a driver or a service. | probe below | 2026-12-22 |

## Per metric (Windows, development PC)

PC: Windows 11 Pro 10.0.26300 (ja-JP), ASUS PRIME Z790-P (BIOS 9063), Intel Core i9-14900KF (24 cores, 32
threads), 128 GB RAM, NVIDIA GeForce RTX 4090 (driver 621.40), Micron 3500 2 TB NVMe SSD (C:), WD Red Plus 10 TB
SATA HDD (D:, E:), Realtek 2.5GbE and Intel Wi-Fi 7 BE200. All values read by an unelevated process (verified:
`IsUserAnAdmin()` false) on 2026-12-22.

| Metric | Source | Without admin | Verified here | Values read | Risks / notes | Recommendation |
|---|---|---|---|---|---|---|
| CPU usage | `psutil.cpu_percent` (same as PDH `% Processor Time`) | yes | yes | 32.8 %; in one 2 s window 52.8 % vs PDH 51.7 % | Differs from Task Manager (next row) | use; the only definition on macOS |
| CPU usage, Task Manager style | PDH `Processor Information(_Total)\% Processor Utility` | yes | yes | 65.1 %; 82.7 % in the window where psutil read 52.8 % | Scaled by clock (turbo), so higher than time-based usage; capped at 100 for display | offer; decision 3 |
| CPU busiest core | `psutil.cpu_percent(percpu=True)` max | yes | yes | 53.8 % (32 logical CPUs) | | use |
| CPU clock | PDH `% Processor Performance` x `Processor Frequency` | yes | yes | 147 % x 3200 MHz = 4.7 GHz | `psutil.cpu_freq()` gives only the base 3200 MHz on Windows | use the PDH product |
| CPU package / core temperature | none unelevated. ACPI zone (PDH `Thermal Zone Information`) | zone: yes | yes | `\_TZ.TZ00` = 301.0 K (27.9 °C), constant over 5 s and across runs | The zone is a fixed firmware value, not a sensor: unusable. `MSAcpi_ThermalZoneTemperature`: access denied. Real value needs MSRs (ring 0) | only through an elevated monitoring app (decision 2) |
| Memory | `psutil.virtual_memory` | yes | yes | 42.1 % (53.9 of 127.8 GB), swap 3.6 % | | use |
| GPU usage | NVML `nvmlDeviceGetUtilizationRates` | yes | yes | 2 % idle, 36 % under load | NVIDIA only | use for NVIDIA |
| GPU usage, any vendor | PDH `GPU Engine(*)\Utilization Percentage`, summed per engine type | yes | yes | 3D 0.11 % idle, 28.4 % under load (783 per-process instances, 1.6 ms to collect) | Differs from NVML (other window and definition); engine instances come and go with processes | fallback for AMD and Intel |
| VRAM used | NVML `nvmlDeviceGetMemoryInfo`; PDH `GPU Adapter Memory(*)\Dedicated Usage` | yes | yes | NVML 2716 of 24564 MiB; PDH 2.41 GB | | NVML, PDH as fallback |
| GPU temperature | NVML `nvmlDeviceGetTemperature`; `D3DKMTQueryAdapterInfo(KMTQAITYPE_ADAPTERPERFDATA = 62)` | yes | yes | NVML 37 °C; D3DKMT 36.4 °C | D3DKMT needs WDDM 2.4+ and a driver that fills it; the integrated/second adapter answered `STATUS_INVALID_PARAMETER` | NVML, D3DKMT as vendor-neutral fallback |
| GPU fan | NVML `nvmlDeviceGetFanSpeed` (percent); D3DKMT `FanRPM` | yes | yes (idle only) | NVML 0 % (2 fans), D3DKMT 0 rpm, nvidia-smi 0 %: the card's zero-RPM mode at idle | A non-zero reading under load was not observed; NVML gives percent of maximum, not rpm | show rpm from D3DKMT, percent from NVML; "IDLE" at 0 |
| GPU power, clock | NVML `nvmlDeviceGetPowerUsage`, `nvmlDeviceGetClockInfo` | yes | yes | 20.9 W of 450 W limit; 210 MHz core, 405 MHz memory (idle); D3DKMT power 4.6 % | | use (NVIDIA) |
| Volume used / free | `psutil.disk_usage` per mount point | yes | yes | C: 61.4 % used, 790 GB free of 2047 GB; D: 1.9 %, 6868 GB free; E: 33.8 %, 1987 GB free | | use |
| Disk activity | PDH `PhysicalDisk(*)\% Idle Time` (100 - idle) | yes | yes | disk 0 (HDD, "0 D: E:") 99-100 % busy, disk 1 (NVMe, "1 C:") 6 % | `disk_io_counters().busy_time` is 0 on Windows, so psutil cannot give activity | use PDH; the instance name maps disks to drive letters |
| Disk read / write | `psutil.disk_io_counters(perdisk=True)` | yes | yes | PhysicalDrive0 12.4 MB/s read; PhysicalDrive1 0.8 MB/s read, 1.2 MB/s write | | use |
| Disk temperature | `IOCTL_STORAGE_QUERY_PROPERTY`, `StorageDeviceTemperatureProperty` (52), on a handle opened with access 0 | yes | yes | HDD 42 °C (warning 65 °C); NVMe 37 °C and 37 °C (two sensors, warning 86 °C, critical 88 °C) | Drives behind USB bridges or RAID may not answer (show N/A). `MSFT_StorageReliabilityCounter`: access denied | use |
| Network throughput | `psutil.net_io_counters(pernic=True)` | yes | yes | Ethernet about 10 kB/s down, 6.5 kB/s up; vEthernet (WSL) 4.9 / 9.5 kB/s | Adapter names are localised; Hyper-V/WSL virtual adapters and loopback must be left out of "all adapters" | use; default "all physical adapters", setting for one |
| Motherboard fans | Super I/O (Nuvoton) through a ring-0 driver | no | not available here | none: neither LibreHardwareMonitor (port 8085 closed) nor HWiNFO (no `HWiNFO_SENS_SM2` mapping) is installed | `Win32_Fan` and `Win32_TemperatureProbe` are empty | only through an elevated monitoring app (decision 2) |
| Board temperatures (VRM, chipset, board) | same | no | not available here | none | | same |
| ASUS interfaces | `root\wmi` `ASUSManagement` (GUID `97845ED0-4E6D-11DE-8A39-0800200C9A66`) | no | yes | enumerating it: access denied | The same class has SMBus writes, fan curves, BIOS defaults and boot order: never use. Armoury Crate has no documented local API | do not use |

## Fans and CPU temperature on Windows: the options

The plugin itself must stay unelevated. These are the ways to get the values that need ring 0:

| Option | What the user does | What the plugin does | Risks | Recommendation |
|---|---|---|---|---|
| 1. Leave out | nothing | shows "N/A / NO ACCESS" on fan and CPU-temperature controls; GPU and disk temperatures still work | none | default |
| 2. LibreHardwareMonitor web server | installs LibreHardwareMonitor 0.9.5 or later (MPL-2.0; it installs the PawnIO driver), runs it elevated (its manifest requires admin), turns on "Remote Web Server", binds it to 127.0.0.1 and ideally sets a password | `GET http://127.0.0.1:8085/data.json` every 2 s, read only; the user picks sensors by name | The user runs a signed ring-0 driver (PawnIO; not on Microsoft's vulnerable driver blocklist of 2026-05-14). Some anti-cheat software blocked older PawnIO versions (FACEIT before 2.1.0/2.2.0). The web server listens on all interfaces without a password by default and also accepts fan-control requests, so the setup guide must say: bind to 127.0.0.1, set a password. LHM has no board-specific entry for the PRIME Z790-P: expect generic names ("Fan #1"...). Coexistence with Armoury Crate's driver not verified | offer as opt-in (decision 2) |
| 3. HWiNFO shared memory | runs HWiNFO with "Shared Memory Support" | reads `Global\HWiNFO_SENS_SM2` | The free version turns shared memory off after 12 hours until re-enabled; the header layout is proprietary (licence for an MIT reader to check); whether an unelevated process may open the mapping is unknown. HWiNFO 8.61 beta adds a local REST server: limits unknown | later, if asked |
| 4. Own admin helper | installs a Windows service from this project (admin, once) | the service (LocalSystem) reads sensors with LibreHardwareMonitorLib + PawnIO and serves them over a pipe | a privileged service and a ring-0 dependency owned by an MIT hobby project: attack surface, Defender and anti-cheat friction, installer and updates | not recommended |
| 5. WinRing0-based tools (OpenHardwareMonitor, old LHM) | | | Defender flags WinRing0 (`HackTool:Win32/Winring0`) and it is on Microsoft's vulnerable driver blocklist | reject |

## Reach on macOS (research only)

No Mac was available; nothing below was run. Sources [M1]-[M12], checked 2026-12-22.

| Metric | Source | Root | Unsigned Python binary | Notes |
|---|---|---|---|---|
| CPU, memory, disk I/O, network | psutil | no | yes | |
| Free space | `psutil.disk_usage("/System/Volumes/Data")` | no | yes | APFS volumes share the container; Finder's figure includes purgeable space, so numbers differ |
| GPU usage (Apple silicon) | IORegistry `IOAccelerator` -> `PerformanceStatistics` -> "Device Utilization %" via IOKit (ctypes) | no | likely | undocumented key; used by the Stats app |
| CPU / GPU temperature | AppleSMC user client (`Tp*`/`Te*`, `Tg*` keys, averaged) via IOKit | no | likely | key names change with each chip (Stats lost temperatures on M5 until updated); a HID-sensor fallback exists |
| Fan rpm | SMC `FNum`, `F{i}Ac` | no to read | likely | MacBook Air and other fanless Macs report no fans |
| SSD temperature | HID sensor "NAND CH*" | unknown | unknown | leave out |
| Power, GPU frequency | IOReport (private), powermetrics (sudo) | | | leave out; macOS 27 put IOReport energy data behind a private entitlement |

The build is arm64 only (macOS 27 runs only on Apple silicon). Unsigned downloads are quarantined: the user
clears the flag or uses "Open Anyway". The test procedure for later is in [testing-macos.md](testing-macos.md).

## Probes on the real device

All read-only, unelevated, run from WSL through the Windows host (`powershell.exe`, and Windows Python 3.12 via
`uv run --no-project --with psutil --with nvidia-ml-py --with pywin32` in a temporary folder outside the repository).

| Date | Command or request (read-only) | Device | Result |
|---|---|---|---|
| 2026-12-22 | CIM: `Win32_Processor`, `Win32_BaseBoard`, `Win32_VideoController`, `Win32_DiskDrive`, `Get-PhysicalDisk`, `Win32_LogicalDisk`, `Win32_Fan`, `Win32_TemperatureProbe`, `Get-NetAdapter` | this PC | hardware listed above; `Win32_Fan` and `Win32_TemperatureProbe` empty |
| 2026-12-22 | `Win32_PerfFormattedData_Counters_ThermalZoneInformation`; PDH `Thermal Zone Information(*)\High Precision Temperature` 5 x 1 s | this PC | `\_TZ.TZ00` constant 3010 (301.0 K) |
| 2026-12-22 | `root/wmi MSAcpi_ThermalZoneTemperature`, `Get-StorageReliabilityCounter` | this PC | access denied (both) |
| 2026-12-22 | psutil 7.2.2: CPU, memory, disks, disk I/O, network, sensors | this PC | values in the table; `sensors_temperatures` / `sensors_fans` absent on Windows, `disk_io_counters().busy_time` 0 |
| 2026-12-22 | PDH (`PdhAddEnglishCounter`): processor utility / time / performance / frequency, GPU engine, GPU adapter memory, physical disk idle, network | this PC | values in the table |
| 2026-12-22 | nvidia-ml-py 13.620.70 (NVML 13.621.40): utilisation, memory, temperature, fans, power, clocks | RTX 4090 | values in the table |
| 2026-12-22 | `D3DKMTEnumAdapters2`, `D3DKMTQueryAdapterInfo` type 62 | RTX 4090 and a second adapter | 36.4 °C, 0 rpm, 4.6 % power; second adapter `0xC000000D` |
| 2026-12-22 | `CreateFileW("\\.\PhysicalDriveN", access 0)`, `IOCTL_STORAGE_QUERY_PROPERTY` (device, temperature) | HDD and NVMe | 42 °C; 37 °C / 37 °C |
| 2026-12-22 | `OpenFileMappingW("Global\HWiNFO_SENS_SM2")`, `GET http://127.0.0.1:8085/data.json` | this PC | not found; timed out (neither installed) |
| 2026-12-22 | `Get-CimClass root/wmi` ASUS classes; `Get-CimInstance ASUSManagement` (no method called) | this PC | classes `ASUSManagement`, `AsusWpbtWmi`, `AsusThunderboltWmi`, `AsusLedControlWmi`; instance access denied |
| 2026-12-22 | process, service and driver list (names only) | this PC | Armoury Crate, AsusFanControlService, ASUS AURA lighting service, iCUE running; drivers `AsIO3.sys`, `cpuz160`; no PawnIO, WinRing0, LHM or HWiNFO |
| 2026-12-22 | 10 poll cycles at 1 s (psutil, PDH, NVML) | this PC | 4.9-15.6 ms per cycle, 0.31 % of one core, 52 MB RSS |
| 2026-12-22 | file version of `C:\Program Files (x86)\StreamDock\StreamDock.exe` | this PC | 3.10.206.1211 |

## Verified and unverified

- Verified on real hardware (this PC, unelevated): every "yes / yes" row of the per-metric table; later (2026-12-22,
  phase 2) the plugin's own adapters read the same values through `tests/adapters/windows/test_windows_live.py`, and
  the Windows plugin binary and command line were built with PyInstaller and passed their smoke tests, including a
  real read-only pass (`scripts/exe_smoke.py`, `scripts/cli_smoke.py`).
- Verified only by research: the macOS sources; LibreHardwareMonitor's and PawnIO's behaviour and licences; HWiNFO's
  shared-memory terms; NVML's behaviour on other NVIDIA cards.
- Verified on the device (2026-12-22, with the owner, MiraBox Stream Dock 3.10.206 on Windows 11, an N4 Pro E): the
  cpu, gpu, memory and disk actions placed on the four knobs (actions listing both the Keypad and the Knob controller
  can be put on knobs); the control bar showed live values with their history graphs (CPU 10 % at 5.03 GHz, GPU
  29 % at 46 °C, RAM 37 % of 128 GB, C: 62 % used, 729 GB free); turning stepped through the metrics, pressing
  toggled the history / value view, and the status and accent themes worked; the property inspector opened with
  every setting.
- Not verified: the actions on keys on the device, and the network and sensors actions there; AMD and Intel GPUs
  (ADLX and IGCL exist; the vendor-neutral PDH and D3DKMT paths should cover usage and, where the driver fills it,
  temperature); a non-zero GPU fan reading; LibreHardwareMonitor on this board and next to Armoury Crate; HWiNFO;
  any macOS behaviour.

## Risks and safety rules

- Read only. No write to any device, no fan control, no WMI method calls on ASUS classes, no driver or service
  installed by the plugin, no elevation prompt.
- External sources only on loopback (`127.0.0.1`); the plugin makes no other network requests and sends no
  telemetry.
- Never stop, restart or reconfigure Armoury Crate, iCUE, LibreHardwareMonitor or HWiNFO.
- One shared sampler per source for all controls, so many controls do not multiply the load; poll only while a
  control is visible.
- Fail soft: a missing source or sensor shows N/A, a stopped source keeps the last value dimmed with "OFFLINE".

## Decisions (made by the user on 2026-12-22)

1. **Go with limits.**
2. **Fans and CPU / board temperatures on Windows: opt-in, read only, from LibreHardwareMonitor's local web
   server** (`GET http://127.0.0.1:<port>/data.json`, port 8085 by default) when the user runs LibreHardwareMonitor
   and turns the option on in the action's settings; otherwise these metrics show "N/A / NO ACCESS". The plugin
   never installs, starts or configures LibreHardwareMonitor, never sends it anything but that GET, and never
   touches the ASUS WMI class `ASUSManagement`. The README explains how to run LibreHardwareMonitor safely (bind
   to 127.0.0.1, a password, version 0.9.5 or later with PawnIO, the anti-cheat note). HWiNFO and an own admin
   helper were considered and are not used.
3. **CPU usage on Windows: Task Manager style** (`% Processor Utility`) by default, with a setting for plain
   time-based usage (psutil), which is the only kind on macOS and Linux.
4. **macOS in the first version.** The macOS sources above are implemented and unit-tested with fakes, marked
   untested on a Mac; CI builds the macOS binary; [testing-macos.md](testing-macos.md) is the procedure for later.
5. **Six actions** (cpu, gpu, memory, disk, network, sensors), each on keys and knobs, with the gestures,
   settings and polling of [plan.md](plan.md). GPU: NVML for NVIDIA, the vendor-neutral Windows counters and
   D3DKMT as the fallback.
6. **Design:** see [design.md](design.md).

## Open questions

- Does LibreHardwareMonitor read the PRIME Z790-P's fans correctly next to Armoury Crate, and what names does it
  give them? (Only testable if the user installs it.)
- Does D3DKMT report a non-zero fan rpm for the RTX 4090 under load?
- Can an unelevated process open HWiNFO's global shared memory?
- macOS: do SMC reads work from an ad-hoc-signed PyInstaller binary on macOS 26/27 and the newest chips; is
  "Device Utilization %" present on M5 and later; does Stream Dock keep the quarantine flag on plugin binaries?
- Is a degree sign available in the font the Pillow renderer will use (else draw a small ring)?

## Sources

Checked 2026-12-22.

- psutil API: https://psutil.io/api/ ; PyPI 7.2.2: https://pypi.org/project/psutil/
- PDH limited user access: https://learn.microsoft.com/en-us/windows/win32/perfctrs/limited-user-access-support
- GPUs in Task Manager (WDDM 2.0+, temperature WDDM 2.4+): https://devblogs.microsoft.com/directx/gpus-in-the-task-manager/
- `D3DKMT_ADAPTER_PERFDATA`: https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/d3dkmthk/ns-d3dkmthk-_d3dkmt_adapter_perfdata ;
  `KMTQAITYPE_ADAPTERPERFDATA = 62`: ReactOS `sdk/include/ddk/d3dkmthk.h`, prometheus-community/windows_exporter
  `internal/headers/gdi32/gdi32.go`
- NVML device queries: https://docs.nvidia.com/deploy/nvml-api/api/group__nvmlDeviceQueries.html
- NVMe and storage temperature: https://learn.microsoft.com/en-us/windows/win32/fileio/working-with-nvme-devices
- `Win32_TemperatureProbe` (CurrentReading not populated): https://learn.microsoft.com/en-us/windows/win32/cimwin32prov/win32-temperatureprobe
- LibreHardwareMonitor releases (0.9.5 switched to PawnIO, 0.9.6 latest release): https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases
- PawnIO: https://github.com/namazso/PawnIO , https://pawnio.eu/
- Microsoft vulnerable driver blocklist: https://learn.microsoft.com/en-us/windows/security/application-security/application-control/app-control-for-business/design/microsoft-recommended-driver-block-rules
- WinRing0 flagged by Defender: https://github.com/Rem0o/FanControl.Releases/discussions/3017
- HWiNFO licence and shared memory: https://www.hwinfo.com/licenses/ , https://www.hwinfo.com/forum/threads/shared-memory-support.18/
- Anti-cheat and PawnIO: https://support.w0a.app/en/what-is-pawnio
- [M1] psutil macOS module: https://raw.githubusercontent.com/giampaolo/psutil/master/psutil/_psosx.py
- [M2] Stats GPU reader: https://raw.githubusercontent.com/exelban/stats/master/Modules/GPU/reader.swift
- [M3] Stats sensors reader: https://raw.githubusercontent.com/exelban/stats/master/Modules/Sensors/readers.swift ; issues
  https://github.com/exelban/stats/issues/3785
- [M4] macmon (Rust, MIT): https://github.com/vladkens/macmon
- [M5] macpm (Python, MIT, SMC without root): https://pypi.org/project/macpm/
- [M6] actop (Python ctypes SMC and IOReport): https://github.com/binlecode/actop
- [M7] apple-smi (Python ctypes, MIT): https://pypi.org/project/apple-smi/
- [M8] asitop (powermetrics needs sudo): https://github.com/tlkh/asitop
- [M9] APFS shared space: https://support.apple.com/guide/system-information/mac-shares-space-apfs-volumes-sysp560a2952/mac
- [M10] Volume free-space figures: https://eclecticlight.co/2023/04/27/where-does-macos-get-its-volume-free-space-figures-from/
- [M11] Gatekeeper changes in Sequoia: https://developer.apple.com/news/?id=saqachfa
- [M12] PyInstaller macOS notes (ad-hoc signing): https://pyinstaller.org/en/stable/feature-notes.html
