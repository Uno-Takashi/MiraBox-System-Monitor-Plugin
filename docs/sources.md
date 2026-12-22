# Sources reference

Everything System Monitor reads, through which interface, where the facts come from and what was verified. Every
call to the outside in the code is listed here; add new ones in the same change. Every source only reads: the plugin
writes nothing to any device, setting or program.

## Sources of the facts

| Source | What it covers | License / terms | Checked |
|---|---|---|---|
| [psutil documentation](https://psutil.io/api/) | CPU, memory, disks, disk I/O, network, sensors (Linux only), per platform | BSD-3-Clause | 2026-12-22 |
| [Windows performance counters](https://learn.microsoft.com/en-us/windows/win32/perfctrs/limited-user-access-support) | PDH access for interactive users | Microsoft docs | 2026-12-22 |
| [GPUs in Task Manager](https://devblogs.microsoft.com/directx/gpus-in-the-task-manager/) | GPU engine counters (WDDM 2.0+), temperature (WDDM 2.4+) | Microsoft docs | 2026-12-22 |
| [`D3DKMT_ADAPTER_PERFDATA`](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/d3dkmthk/ns-d3dkmthk-_d3dkmt_adapter_perfdata) | GPU temperature, fan rpm, power; `KMTQAITYPE_ADAPTERPERFDATA = 62` from ReactOS `d3dkmthk.h` and prometheus-community/windows_exporter | Microsoft docs; MIT / Apache-2.0 headers | 2026-12-22 |
| [Working with NVMe devices](https://learn.microsoft.com/en-us/windows/win32/fileio/working-with-nvme-devices) | `IOCTL_STORAGE_QUERY_PROPERTY`, `StorageDeviceTemperatureProperty` | Microsoft docs | 2026-12-22 |
| [NVML device queries](https://docs.nvidia.com/deploy/nvml-api/api/group__nvmlDeviceQueries.html) | NVIDIA usage, memory, temperature, fan, power, clocks | NVIDIA docs; nvidia-ml-py BSD-3-Clause | 2026-12-22 |
| [LibreHardwareMonitor `HttpServer.cs`](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/blob/master/LibreHardwareMonitor.Windows.Forms/Utilities/HttpServer.cs) | the `data.json` tree (SensorId, Type, RawValue, HardwareId), basic auth, the other endpoints the plugin never calls | MPL-2.0 | 2026-12-22 |
| [Stats](https://github.com/exelban/stats), [macmon](https://github.com/vladkens/macmon), [actop](https://github.com/binlecode/actop) | macOS: IOAccelerator `PerformanceStatistics`, the AppleSMC user client (struct layout, selector 2, commands 5 / 8 / 9), key names | MIT (techniques only, no code copied) | 2026-12-22 |

## Windows

| Name | Interface | Call | Used for | Verified |
|---|---|---|---|---|
| CPU usage (time-based) | psutil | `cpu_percent(interval=None, percpu=True)` (average and maximum) | cpu.usage (time), cpu.core_max | real PC, 2026-12-22 |
| CPU utility, clock | PDH (English names, `PdhAddEnglishCounterW`) | `\Processor Information(_Total)\% Processor Utility`, `% Processor Performance` (both uncapped), `Processor Frequency`; clock = performance / 100 x frequency | cpu.usage (Task Manager style), cpu.clock | real PC: 82.7 % utility vs 52.8 % time-based in one window; 4.7-5.15 GHz |
| Memory | psutil | `virtual_memory()` (used = total - available), `swap_memory()` | memory.* | real PC |
| Volumes and space | psutil | `disk_partitions(all=False)` (fixed drives; CD-ROMs left out), `disk_usage(<mount point>)` | disk.used, disk.free | real PC: C: 61 %, D:, E: |
| Drive activity and rates | PDH | `\PhysicalDisk(*)\% Idle Time`, `Disk Read Bytes/sec`, `Disk Write Bytes/sec`, `Current Disk Queue Length` (names the instances on the first read); instance names such as `1 C:` map a volume to its drive | disk.activity, disk.read, disk.write | real PC (HDD 99-100 % busy, NVMe 6 %) |
| Drive temperature and model | kernel32 | `CreateFileW("\\.\PhysicalDriveN", access 0)`, `DeviceIoControl(IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400)` with `StorageDeviceProperty` (0) and `StorageDeviceTemperatureProperty` (52); kept 30 s, one lock per drive | disk.temperature | real PC: NVMe 36-37 °C, HDD 42-43 °C, no admin |
| NVIDIA GPU | NVML (`nvml.dll`, from the driver) | `nvmlInit`, `nvmlDeviceGetCount`, `GetHandleByIndex`, `GetUUID`, `GetName`, `GetUtilizationRates`, `GetMemoryInfo`, `GetTemperature(GPU)`, `GetFanSpeed`, `GetPowerUsage`, `GetEnforcedPowerLimit`, `GetClockInfo(GRAPHICS)`; `nvmlShutdown` before a re-init | gpu.* for NVIDIA | real PC: RTX 4090, 0-36 %, 2.7 / 24 GB, 35-37 °C, 0 %, 20-21 W of 450 W, 210 MHz |
| Other GPUs: names, memory size, LUIDs | DXGI | `CreateDXGIFactory1`, `IDXGIFactory1::EnumAdapters1`, `IDXGIAdapter1::GetDesc1`, `Release` (software adapters left out) | gpu list, gpu.memory total | real PC (the RTX 4090 through this path too) |
| Other GPUs: usage, memory in use | PDH | `\GPU Engine(*)\Utilization Percentage` (per LUID, the instances of each engine type summed, the busiest type counts, as in Task Manager), `\GPU Adapter Memory(*)\Dedicated Usage` | gpu.usage, gpu.memory | real PC (RTX 4090: 0.11 % idle, 28.4 % under load) |
| GPU temperature, fan rpm | gdi32 | `D3DKMTEnumAdapters2`, `D3DKMTQueryAdapterInfo(62)`, `D3DKMTCloseAdapter` | gpu.temperature, gpu.fan (rpm) for every GPU; fills NVIDIA's rpm | real PC: 36.4 °C, 0 rpm, 4.6 % power |
| Network | psutil, iphlpapi | `net_if_stats()` (up, speed), `net_io_counters(pernic=True)`; "all adapters" are the ones `GetIfTable2` marks `HardwareInterface` (looked up by the row's `Alias`, psutil's name; the table freed with `FreeMibTable`, read at most every 10 s), so virtual switches (WSL, Hyper-V) are left out whatever their names, and VPN adapters (WireGuard, OpenVPN TAP, ZeroTier) are expected to be (not verified: no VPN on the probed PC); a missing name re-reads the table at most once a second; adapters Windows does not report fall back to a name filter (loopback, vEthernet, VMware, VirtualBox, Bluetooth, tunnels). The Adapter menu lists every adapter that is up | network.* | real PC: Ethernet hardware; the two vEthernet switches and loopback not; "イーサネット 2" (Apple Mobile Device Ethernet) hardware |
| Fans, CPU and board temperatures | LibreHardwareMonitor (opt-in, see below) | `GET http://127.0.0.1:<port>/data.json` | sensors, cpu.temperature | simulated server and the published format only |

Not used, and why (see [feasibility.md](feasibility.md)): the ACPI thermal zone (a fixed 27.9 °C on the probed
board), `MSAcpi_ThermalZoneTemperature` and `MSFT_StorageReliabilityCounter` (access denied without admin),
`Win32_Fan` / `Win32_TemperatureProbe` (empty), the ASUS WMI class `ASUSManagement` (admin only, and it carries
SMBus writes, fan curves and BIOS settings: never touched), HWiNFO shared memory, any driver of our own.

## LibreHardwareMonitor (Windows, opt-in)

- **Request**: `GET http://127.0.0.1:<port>/data.json` only (port 8085 by default, from the action's `lhmPort`).
  `domain/safety.py` builds this URL and `check_lhm_request` refuses anything else (another host, path, query or
  method) before every request. No proxy (straight to this computer), timeout 1.5 s, at most 16 MiB, polled at the
  action's refresh while an action that turned it on is visible.
- **Glitches**: a connection reset, or a timeout while the answer is read, is tried again (three attempts in
  all): on the development PC something on the system reset 15 and stalled 1 of 80 plain loopback HTTP requests from
  Python. A timeout while connecting is not tried again (a closed port takes about two seconds to fail on Windows).
  Redirects are never followed.
- **Authentication**: HTTP basic auth only when the user set credentials: `SYSTEM_MONITOR_LHM_USER` and
  `SYSTEM_MONITOR_LHM_PASSWORD` from the environment, else from `credentials.env` next to the executable (or
  `SYSTEM_MONITOR_CREDENTIALS_FILE`); read once per port and process, never logged.
- **Parsing**: fans (`Type: "Fan"`) and temperatures (`Type: "Temperature"`) with their `RawValue` (a number or
  `"NaN"`); the CPU temperature is the CPU hardware's "CPU Package" (Intel), else "Core (Tctl/Tdie)", with "Tdie"
  preferred over an offset "Tctl" (AMD);
  older versions without these fields are read from the formatted "Value" (decimal commas and °F handled).
- **Never sent**: `/Sensor?action=Set` (fan control), `ResetMinMax`, `ResetAllMinMax`, `/metrics`, anything to
  another address. The plugin never installs, starts, stops or configures LibreHardwareMonitor.

| Condition | Meaning | What the plugin shows |
|---|---|---|
| option off | the user did not turn it on | `N/A` `NO ACCESS` |
| connection refused / timeout / not JSON / HTTP error | LibreHardwareMonitor not running, web server off, another program on the port | `OFFLINE` (the last values dimmed) |
| HTTP 401 | a password is required, missing or wrong | `N/A` `NO ACCESS` |
| answer without fans or temperatures | nothing to show | `OFFLINE` |

## macOS (not tested on a Mac)

| Name | Interface | Call | Used for |
|---|---|---|---|
| CPU, memory, volumes, disk I/O, network | psutil | as on Windows; the system volume is `/System/Volumes/Data`; drive activity from read + write time (approximate) | cpu.usage, cpu.core_max, memory.*, disk.* (no temperature), network.* |
| GPU usage | IOKit | `IOServiceMatching("IOAccelerator")`, `IOServiceGetMatchingServices`, `IORegistryEntryCreateCFProperty("PerformanceStatistics")` -> "Device Utilization %" (or "GPU Activity(%)") | gpu.usage |
| Temperatures, fans | IOKit, AppleSMC user client | `IOServiceOpen` on `AppleSMC` (`AppleSMCKeysEndpoint` on Apple silicon), `IOConnectCallStructMethod` selector 2 with the 80-byte `SMCKeyData` struct, commands 8 (key by index), 9 (key info), 5 (read); CPU = mean of `Tp*` / `Te*` keys (Intel: `TC0P`...), GPU = mean of `Tg*` (Intel: `TG0P`...), fans `FNum`, `F{i}Ac` | cpu.temperature, gpu.temperature, sensors |

No other command than 5, 8 and 9 can be sent (the SMC reader raises on any other). No root, no `powermetrics`, no
entitlement. The CPU clock and the GPU memory, fan and power are not read (`N/A`).

## Linux (command line only)

psutil for everything, including `sensors_temperatures()` and `sensors_fans()` (hwmon, readable by every user; the
CPU temperature is coretemp's "Package id 0" or k10temp's Tdie / Tctl), and NVML for NVIDIA GPUs.

## Errors and limits

| Condition | Meaning | What the plugin shows |
|---|---|---|
| the source is not on this computer (no NVIDIA / no GPU data, no sensor, no SMC) | `NotAvailable` | `N/A` `NO SENSOR` |
| needs administrator rights (Windows fans and CPU temperature without LibreHardwareMonitor) | `NoAccess` | `N/A` `NO ACCESS` |
| the chosen drive, GPU, adapter or sensor is gone | `NotFound` | `N/A` `NOT FOUND` |
| a read fails after working (driver restart, LibreHardwareMonitor closed) | `SourceOffline` (or an unexpected error) | the last value dimmed, `OFFLINE` |
| a metric this source cannot give (macOS CPU clock) | `None` in the sample | `N/A` `NO SENSOR` after the second reading |

No quotas. Polling: one sampler per source and instance, at the fastest refresh of the keys and knobs that show it
(0.5 / 1 / 2 / 5 s, 1 s by default), only while one is visible; measured on Windows: 5-16 ms per full cycle,
0.3 % of one core.

## Safety rules

- Read only, everywhere. No device writes, no fan control, no WMI method calls, no driver or service, no elevation.
- The only request to another program is LibreHardwareMonitor's `GET /data.json` on 127.0.0.1, enforced in
  `domain/safety.py`; the SMC reader allows only its three read commands.
- Never stop, start or reconfigure Armoury Crate, iCUE, LibreHardwareMonitor or HWiNFO.

## Untested

- macOS: everything (built and smoke-tested by CI only): [testing-macos.md](testing-macos.md).
- AMD and Intel GPUs on Windows (the vendor-neutral path was read with the NVIDIA card only).
- A real LibreHardwareMonitor (its format was taken from its source; the probed PC has none installed).
- A non-zero GPU fan reading (the probed card was idle in zero-RPM mode).
- The plugin inside MiraBox Stream Dock on a device (keys and knobs of actions that list both controllers).
