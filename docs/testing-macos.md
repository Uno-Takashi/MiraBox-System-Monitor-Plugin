# Testing on macOS

System Monitor has not been tried on a Mac: there was no Mac at hand. The macOS sources (`src/system_monitor/
adapters/macos/`: IOKit for the GPU's usage, the SMC for temperatures and fans) were written from documentation and
open-source readers (Stats, macmon, actop) and are unit-tested with fakes only; CI builds the macOS binary and runs
the smoke tests against it with the simulated PC and a real read. This page is the procedure to test it later, in
three parts: a probe that needs no plugin (about 10 minutes), the plugin's own readers from a checkout (about 5
minutes), and the plugin in Stream Dock (about 20 minutes). Nothing needs administrator rights or `sudo`, and
nothing is changed outside Stream Dock's plugins folder.

## What you need

- A Mac with Apple silicon (M1 or later; the build is arm64 only) with macOS 11 or later, the plugin's minimum
  (the manifest's `MinimumVersion`); the research behind the macOS sources looked at macOS 15, 26 and 27, so a
  report from an older macOS is especially useful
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
| 7 | `ioreg -r -d 1 -c AppleSMC \| grep "+-o"` | Apple silicon: an `AppleSMCKeysEndpoint` entry; Intel: one `AppleSMC` | which SMC service the plugin opens |
| 8 | `ioreg -r -d 1 -w 0 -c IOAccelerator \| grep -E '"model"\|"IOClass"'` | `"model" = "Apple M..."` and an IOClass like `AGXAccelerator...`; note whether more than one accelerator is listed | the GPU's name and which entry is read |

## Part 1b: the plugin's own readers (from a checkout, no plugin)

```bash
git clone https://github.com/Uno-Takashi/MiraBox-System-Monitor-Plugin && cd MiraBox-System-Monitor-Plugin
uv sync
uv run python cli.py status            # every metric, or why it is missing
uv run python cli.py list              # the GPU, volumes, adapters and sensors
uv run python -c "import sys; sys.path.insert(0,'src'); from system_monitor.adapters.macos.smc import Smc; s=Smc(); print(s.keys()); print(s.read())"
```

| Check | Expected |
|---|---|
| No password prompt anywhere | none |
| `status`: CPU usage, memory, disk (System), network | values; the CPU clock `N/A` (not read on macOS) |
| `status`: GPU usage | 0-100 %, rising with a video or game |
| `status`: CPU and GPU temperature, fans | CPU about 35-55 °C idle and 70-105 °C under load (run `uv run python -c "while True: pass"` twice); GPU about 30-50 °C idle; fans 0 or about 1000-2500 rpm idle on a MacBook Pro (Mac mini / Studio about 1000-1500), none on a MacBook Air |
| The same figures in Stats or `macmon pipe` | within about 5 °C (the plugin averages every `Tp*`/`Te*` (CPU) and `Tg*` (GPU) key) |
| `status` after the Mac slept and woke | values again (the SMC connection is reopened) |

## Part 2: the plugin in Stream Dock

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
| 1 | Open Stream Dock's action list | a "System Monitor" group with CPU, GPU, Memory, Disk, Network and Fans & Temperatures |
| 2 | Drag "CPU" onto a key | within 2 seconds the key shows the CPU usage in % with a graph, and keeps updating |
| 3 | Press the CPU key four times | usage, busiest core, clock (`N/A` on macOS), temperature (a value), and back to usage |
| 4 | Drag "GPU" onto a knob (N4 Pro) and play a video | the control bar shows the GPU usage with its graph, rising above idle |
| 5 | Turn the GPU knob one tick at a time to the right | memory, fan and power show `N/A` (unified memory, no GPU fan or power on Apple silicon), the temperature a value; at the last metric further ticks change nothing |
| 6 | Press the GPU knob | the view switches from the graph to the bar; press again to switch back |
| 7 | Drag "Disk" onto a key (Drive: System drive) | used % and free space match `df -h /System/Volumes/Data` from part 1 within 1 % |
| 8 | Drag "Network" onto a key and download a large file | the download rate rises and returns to near zero afterwards |
| 9 | Drag "Fans & Temperatures" onto a key; open its settings | the Sensor list shows "CPU", "GPU" and the fans (none on a MacBook Air); the LibreHardwareMonitor rows are not shown |
| 10 | In the CPU action's settings choose the theme "White, warnings in colour" and type 10 in "Warn at" | within 2 seconds the picture turns amber or red with a badge |
| 11 | Run `python3 -c "while True: pass"` in two Terminal windows, then stop them | the CPU control rises and falls back |

### If something goes wrong

- The plugin's log: `~/Library/Application Support/HotSpot/StreamDock/plugins/com.unotakashi.systemmonitor.sdPlugin/logs/plugin.log`
- Stream Dock's own logs: under `~/Library/Application Support/HotSpot/StreamDock/` (exact folder not verified on macOS)
- "cannot be opened" or "damaged": repeat install step 4, or System Settings, Privacy & Security, "Open Anyway"
- Every value "N/A" on GPU or temperatures but part 1 steps 3 and 5 worked: send the log; the IOKit reading needs a fix

## What to send back

- macOS version, chip, Mac model, Stream Dock version and device
- Part 1: the output of each step
- Part 1b: the output of `status`, `list` and the `Smc().keys()` line (which `Tp`/`Te`/`Tg` keys the chip has), and
  whether any CPU value looked implausible
- Part 2: for each step OK or not OK, and what you saw (a photo of the device helps)
- `logs/plugin.log` (it holds no credentials); say whether it shows "stopped answering" or "did not open"

## Uninstall

Quit Stream Dock, delete the `com.unotakashi.systemmonitor.sdPlugin` folder, start Stream Dock.
