# Testing on macOS (plan for later)

System Monitor has not been tried on a Mac: there is no Mac at hand, and no macOS build exists yet. The macOS
sources in [feasibility.md](feasibility.md) come from research only. This page is the procedure for the user to
run later, in two parts: a feasibility probe that needs no plugin (about 10 minutes, any time), and the plugin
test once CI has built the macOS binary (about 20 minutes). Neither part needs administrator rights or `sudo`, and
nothing is changed outside Stream Dock's plugins folder.

## What you need

- A Mac with Apple silicon (M1 or later; the planned build is arm64 only), macOS 15 or later
- For part 2: MiraBox Stream Dock for macOS and an N4 Pro (keys alone are enough for most steps)
- For part 1: Terminal, and either `uv` (`brew install uv`) or Python 3.12 from python.org

## Part 1: feasibility probe (no plugin)

Each command only reads. Write down the output (or take a screenshot) of each.

| # | Run in Terminal | Expected | Settles |
|---|---|---|---|
| 1 | `sw_vers; sysctl -n machdep.cpu.brand_string; system_profiler SPHardwareDataType \| grep -E "Model Identifier\|Chip"` | macOS version, chip (for example "Apple M4") | which keys and chips the results apply to |
| 2 | `uv run --no-project --with psutil python -c "import psutil; print(psutil.cpu_percent(1), psutil.virtual_memory().percent, psutil.disk_usage('/System/Volumes/Data'), psutil.net_io_counters())"` | CPU %, memory %, the data volume's total, used and free bytes, network counters | psutil metrics work unprivileged |
| 3 | `ioreg -r -d 1 -w 0 -c IOAccelerator \| grep -o '"Device Utilization %"=[0-9]*'` | `"Device Utilization %"=` followed by a number (run a video or game to see it rise) | GPU usage source exists on this chip |
| 4 | `df -h /System/Volumes/Data` and Finder's "Get Info" on Macintosh HD | two free-space figures (Finder's includes purgeable space) | which figure the plugin should show |
| 5 | optional, installs a third-party tool: `brew install macmon` then `macmon pipe -s 3` (Ctrl+C to stop) | JSON lines with `temp` (CPU/GPU average) and no password prompt | SMC/HID temperatures readable without root on this macOS |
| 6 | optional: `uv run --no-project --with macpm macpm` (Ctrl+C to stop) | CPU/GPU temperatures and, on Macs with fans, fan rpm, without `sudo` | the same from Python, through SMC |

## Part 2: the plugin (once a macOS build exists)

### Install

1. Download `com.unotakashi.systemmonitor.sdPlugin.zip` from the project's GitHub release, or from the CI run's
   artifact if no release exists yet.
2. Quit Stream Dock completely (menu bar icon, Quit).
3. Unzip into `~/Library/Application Support/HotSpot/StreamDock/plugins/` (upstream location; not verified).
4. Clear the download's quarantine flag, or macOS refuses the unsigned binary:
   `xattr -dr com.apple.quarantine ~/Library/Application\ Support/HotSpot/StreamDock/plugins/com.unotakashi.systemmonitor.sdPlugin`
5. Start Stream Dock.

### Steps and expected results

| # | Do | Expected |
|---|---|---|
| 1 | Open Stream Dock's action list | a "System Monitor" group with CPU, GPU, Memory, Disk, Network and Sensors |
| 2 | Drag "CPU" onto a key | within 2 seconds the key shows CPU usage in % and keeps updating |
| 3 | Press the CPU key three times | it steps through usage, busiest core, clock and back; temperature shows a value or "N/A" |
| 4 | Drag "GPU" onto a knob (N4 Pro) and play a video | the control bar shows GPU usage rising above idle |
| 5 | Turn the GPU knob one tick at a time | GPU temperature (a value or "N/A"); there is no fan rpm, power or VRAM on Apple silicon: "N/A" |
| 6 | Drag "Disk" onto a key, choose the system drive | used % and free space match `df -h /System/Volumes/Data` from part 1 within 1 % |
| 7 | Drag "Network" onto a key and download a large file | download throughput rises and returns to near zero afterwards |
| 8 | Drag "Sensors" onto a key; open its settings | the sensor list shows SMC temperatures, and fans on Macs that have them (none on a MacBook Air) |
| 9 | Open the CPU action's settings, choose the theme "status", set the warning level to 10 % | the picture turns amber or red with a badge within 2 seconds |
| 10 | Run `uv run --no-project --with psutil python -c "while True: pass"` in two Terminal windows, then stop them | the CPU control rises and falls back |

### If something goes wrong

- The plugin's log: `~/Library/Application Support/HotSpot/StreamDock/plugins/com.unotakashi.systemmonitor.sdPlugin/logs/plugin.log`
- Stream Dock's own logs: under `~/Library/Application Support/HotSpot/StreamDock/` (exact folder not verified on macOS)
- "cannot be opened" or "damaged": repeat install step 4, or System Settings, Privacy & Security, "Open Anyway"
- Every value "N/A" on GPU or temperatures but part 1 steps 3 and 5 worked: send the log; the IOKit reading needs a fix

## What to send back

- macOS version, chip, Mac model, Stream Dock version and device
- Part 1: the output of each step
- Part 2: for each step OK or not OK, and what you saw (a photo of the device helps)
- `logs/plugin.log` (it holds no credentials)

## Uninstall

Quit Stream Dock, delete the `com.unotakashi.systemmonitor.sdPlugin` folder, start Stream Dock.
