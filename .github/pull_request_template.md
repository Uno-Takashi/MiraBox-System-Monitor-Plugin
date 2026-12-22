## What and why

## Checks

- [ ] `uv run pytest -q`
- [ ] `uv run ruff check .` and `uv run ruff format --check .`
- [ ] Pictures regenerated (`scripts/screenshots.py`) if the drawing changed; icons re-exported from `design/final` if they changed
- [ ] `CHANGELOG.md` updated for user-visible changes
- [ ] Still reads only: no write to any device, no fan control, nothing but `GET /data.json` to LibreHardwareMonitor on 127.0.0.1, nothing on the ASUS WMI class `ASUSManagement`, no driver, service or elevation
- [ ] A new lazily imported module is under one of the adapters the specs bundle (`LAZY_ADAPTERS` in `main.spec` and `cli.spec`)
