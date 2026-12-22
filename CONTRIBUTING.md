# Contributing

Thanks for helping! Issues and pull requests are welcome.

## Reporting hardware or a problem

Open an issue with:

- the hardware: CPU, GPU and its driver version, the drives involved, the motherboard or Mac model,
- the operating system, the MiraBox Stream Dock device and software version, and for fans and temperatures on
  Windows the LibreHardwareMonitor version (or none),
- the action and the metric, on a key or a knob, what you expected and what you saw,
- the end of `logs/plugin.log` in the plugin's folder (Windows:
  `%APPDATA%\HotSpot\StreamDock\plugins\com.unotakashi.systemmonitor.sdPlugin\logs\plugin.log`),
- the output of `system-monitor status` and `system-monitor list` (they name every metric and where it was read).

A report that an untested setup works (an AMD or Intel GPU, a Mac, Linux, another LibreHardwareMonitor board) is
just as useful as a bug report.

## Pull requests

1. `uv sync`, then make your change with tests (no hardware needed: use the simulator,
   `SYSTEM_MONITOR_SIMULATOR=1`, `busy` or `minimal`, and the fakes in `tests/`). Keep the dependency rule of the
   layers (domain, application, adapters, composition roots).
2. `uv run pytest -q`, `uv run ruff check .` and `uv run ruff format --check .` must pass.
3. If you changed the drawing, run `scripts/screenshots.py` and commit the new `docs/images`.
4. Add a line to `CHANGELOG.md` under *Unreleased* for user-visible changes.
5. Write code, comments and docs in English.

The plugin only reads. Changes that would write to a device, control a fan, send LibreHardwareMonitor anything but
`GET /data.json` on 127.0.0.1, call the ASUS WMI class `ASUSManagement`, install a driver or a service, or ask for
elevation are not accepted.
