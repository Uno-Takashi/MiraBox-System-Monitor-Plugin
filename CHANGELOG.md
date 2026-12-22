# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.0] - Unreleased

The first version. The release replaces "Unreleased" with the date.

### Added

- Six actions for MiraBox Stream Dock, each on a key (144x144) or an N4 Pro knob (the control bar, 176x112): CPU
  (usage, busiest core, clock, temperature), GPU (usage, memory, temperature, fan, power, clock), Memory (used in %
  and GB, swap / page file), Disk (used, free space, activity, read, write, temperature), Network (download,
  upload) and Fans & Temperatures (every fan and temperature of the sensor source).
- The value with a graph of the last 30 readings (the default view) or with a bar; a key press steps to the next
  metric (wrapping around), a knob turn steps through the metrics (stopping at the ends), a knob press or a tap on
  the screen above it switches the view. The chosen metric and view are saved in the action's settings.
- Warning levels per metric with defaults (for example CPU 85 / 95 %, drives 90 / 95 % full, GPU 80 / 90 °C), a
  badge ("HIGH", "HOT", "LOW SPACE", "CRITICAL"), adjustable or off in the settings.
- Themes: white only (the default, like Stream Dock's own knobs), white with warnings in amber and red, and cyan.
- Settings: the metric, the GPU / drive / adapter, the view, the theme, the refresh (0.5, 1, 2 or 5 s), the CPU
  usage style (like Task Manager, the default on Windows, or time-based), bits or bytes for the network, and
  LibreHardwareMonitor (off by default) with its port.
- Windows sources, all without administrator rights: psutil, the performance counters (Task Manager's CPU utility
  and the real clock, drive activity and rates, GPU engines and memory), NVML for NVIDIA GPUs, DXGI and D3DKMT for
  every GPU's name, memory, temperature and fan, and the storage driver's temperature query for NVMe and SATA
  drives.
- Board fans and the CPU and board temperatures on Windows from LibreHardwareMonitor's local web server, opt-in per
  action: only `GET http://127.0.0.1:<port>/data.json` is ever sent (a rule in the code refuses anything else), with
  optional basic auth from the environment or `credentials.env`.
- macOS sources: psutil, IOKit for the GPU's usage and the SMC for the CPU and GPU temperatures and the fans (not yet
  tested on a Mac; see docs/testing-macos.md).
- One reader per source, shared by every key and knob that shows it, polling only while one is visible.
- `system-monitor`, a command line for Windows, macOS and Linux: `status` and `list`, with JSON output and
  `--simulator`; on Linux also the hwmon fans and temperatures.
- The Python library `system_monitor` (`open_machine`, `snapshot`, `read`, `METRICS`).
- A simulated PC (`SYSTEM_MONITOR_SIMULATOR=1`, `busy` or `minimal`) for the tests, the dev container and trying the
  plugin without the real sources.
- `SYSTEM_MONITOR_TRACE=1` logs every reading to the plugin's log (a diagnostic; the binary's smoke test checks real
  CPU readings with it).
- Release files built by CI on Windows, macOS and Linux: the plugin zip (both binaries), the command line archives,
  the full licence texts of everything bundled, checksums and build provenance.
