---
name: maintenance
description: Periodic maintenance of this repository. Fixes known vulnerabilities first, then updates the Dev Container, the GitHub Actions (pinned to commit SHAs), Python and the uv dependencies (psutil, nvidia-ml-py, Pillow, websocket-client, PyInstaller), fixes the code when an update breaks it, checks the upstream sources (psutil, NVML, LibreHardwareMonitor's data.json, the MiraboxSpace SDK, the macOS references) for changes, and merges small pull requests once CI is green. Asks whether to publish a patch release afterwards. Use when asked for "maintenance", "update the dependencies", "security patches", "upgrade", or when called by bulk-maintenance.
---

# maintenance — security fixes, dependency and toolchain updates

Read [AGENTS.md](../../../AGENTS.md) first; its rules (read only, English, tests, images, versions) apply here.

- Working directory `<W>` is `.maintenance/` at the repository root (git-ignored): notes, logs, worktrees.
- `<D>` is today's date (`date +%F`), used in branch names.
- **Ask** only where this file says **ask** (`AskUserQuestion`; when running as a bulk-maintenance subagent,
  stop there and return the question as "waiting for the user"). Decide everything else yourself and explain
  the decision in the pull request.
- Small pull requests, one per section below (§2–§5), Conventional Commits, never push to `main` directly.
  Always branch from a fresh `origin/main` (`git fetch origin` first).
- **Merging**: once every CI check is green, merge with `gh pr merge --merge`. Never merge red or undecided PRs.
- Only use versions published at least a day ago (`exclude-newer = "1 day"` in `pyproject.toml`, Dependabot
  `cooldown`).
- **The real PC**: a container or CI has no GPU and no sensors; the simulator (`SYSTEM_MONITOR_SIMULATOR=1`, `busy`,
  `minimal`) covers everything else. The program only reads, and so do you: never write to a device, never send
  LibreHardwareMonitor anything but `GET /data.json` on 127.0.0.1, never call the ASUS WMI class `ASUSManagement`,
  never install a driver or service, and never stop, restart or reconfigure Armoury Crate, iCUE,
  LibreHardwareMonitor or HWiNFO. A read on the user's PC needs the user's agreement (§7). Never read, print or
  copy a `credentials.env` or any `.env` file.

## 1. Prepare

1. `git status` must be clean on `main`; `git pull --ff-only`. If not clean, **ask** (do not touch it).
2. `mkdir -p .maintenance`.
3. Record the current state in `<W>/before.md`: `uv --version`, `uv run python --version`, `.python-version`,
   `uv tree --outdated --depth 1`, the feature versions in `.devcontainer/devcontainer-lock.json`, every `uses:`
   line in `.github/workflows/*.yml`, the SDK commit named in `THIRD_PARTY_NOTICES.md`, and the date of the last
   upstream review (§5) from the previous `before.md`.
4. Open pull requests: `gh pr list --state open`. Dependabot PRs are handled in the matching section (merge as
   is when CI is green; if your PR supersedes one, comment "included in #<yours>" and close it). Do not touch PRs
   opened by people.

## 2. Security first (`fix/security-<D>`)

1. Known vulnerabilities in the locked dependencies:
   ```bash
   uv export --frozen --no-hashes --no-emit-project --all-groups --format requirements-txt > .maintenance/req.txt
   uvx pip-audit -r .maintenance/req.txt
   ```
   If pip-audit stops with `PermissionError: <home>, writable by another user`, give it a private cache:
   `mkdir -p -m 700 .maintenance/xdg && XDG_CACHE_HOME=.maintenance/xdg XDG_DATA_HOME=.maintenance/xdg XDG_CONFIG_HOME=.maintenance/xdg uvx pip-audit -r .maintenance/req.txt`
   (and mention the home directory's permissions in the report). `nvidia-ml-py` is not installed on macOS: the
   export lists it with its marker; audit it too.
2. GitHub's view: `gh api repos/{owner}/{repo}/dependabot/alerts --jq '.[] | select(.state=="open") | [.security_advisory.severity, .dependency.package.name, .security_advisory.summary] | @tsv'`
   (if the API refuses, note it in the report).
3. Upgrade every package with a fix (`uv lock --upgrade-package <name>`), raise the lower bound in
   `pyproject.toml` when the fixed version needs it, run §4's checks, and merge this PR before anything else.
   A vulnerability without a fix: write it down for the report with what it affects (runtime code shipped in the
   binaries, or only development tools).

## 3. Dev Container and CI (`ci/maintenance-<D>`)

1. **Dev Container features**: update `.devcontainer/devcontainer-lock.json` (use the Dependabot devcontainers PR
   if there is one, else `devcontainer upgrade --workspace-folder .`). A new feature major: read its release
   notes and update `devcontainer.json`. A newer Ubuntu LTS tag of `mcr.microsoft.com/devcontainers/base` is a
   candidate too.
2. **GitHub Actions** are pinned to commit SHAs with the version in a comment (`tests/test_workflows.py` checks
   both, and that one action has one pin everywhere). For each `uses:`, find the latest release
   (`gh api repos/<owner>/<action>/releases/latest --jq .tag_name`), resolve its commit (follow an annotated tag:
   `gh api repos/<o>/<a>/git/refs/tags/<tag>`, then `git/tags/<sha>` if the object is a tag), and update the SHA
   and the comment in every workflow. Read the release notes for renamed inputs. Run
   `uvx --from actionlint-py actionlint .github/workflows/*.yml` and `uvx zizmor --offline .github/workflows`.
3. **Merging**: no CI builds the Dev Container, and a container cannot rebuild itself.
   - Lockfile-only changes, feature minor/patch updates and Actions updates: merge when CI is green (CI runs the
     whole build matrix, so the Actions themselves are exercised).
   - A base image or feature major goes in its own PR, merged only when `devcontainer build --workspace-folder
     <that branch's checkout>` passes on the host. If this session is inside the container, leave the PR open
     and list "rebuild the container to check, then merge" under follow-ups.

## 4. Python dependencies (`chore/deps-python-<D>`)

1. `uv lock --upgrade`, then `uv sync --frozen`. Raise the lower bounds in `pyproject.toml` to the versions you
   tested when a feature of the new version is used.
2. Majors deserve care:
   - **psutil**: read the changelog for the calls the adapters make (`cpu_percent`, `cpu_freq`, `virtual_memory`,
     `swap_memory`, `disk_usage`, `disk_partitions`, `disk_io_counters`, `net_io_counters`, `net_if_stats`, and on
     Linux `sensors_temperatures` / `sensors_fans`): renamed fields, changed units or new platform behaviour
     (macOS, Windows). Its wheel carries native code on every system: CI's smoke tests of the frozen binaries
     must pass on all three.
   - **nvidia-ml-py**: new NVML calls and deprecations (`nvmlDeviceGetFanSpeed`, power, clocks, the v2/v3
     structures); `tests/adapters/nvidia` with the fakes. Its wheel still has no licence file: `scripts/licenses.py`
     copies the header of `pynvml.py` (`HEADER_LICENSED`). If a release renames the module, ships a licence file or
     changes the header, adapt that table and `tests/test_licenses.py`.
   - **Pillow**: drawing or the built-in font may change. Run `scripts/screenshots.py`; if `docs/images` changes,
     look at the pictures (before/after) and commit the new ones in this PR. The static icons are exported from
     `design/final` by hand and do not change with Pillow.
   - **PyInstaller** (and pyinstaller-hooks-contrib): read the changelog for macOS (onefile, console) and
     hidden-import changes; the specs list the lazily imported adapters (`LAZY_ADAPTERS`).
   - **websocket-client**: the MiraBox Stream Dock runtime (`adapters/streamdock/runtime`) and the end-to-end tests
     (`scripts/exe_smoke.py` against the binaries in CI). **websockets** (dev only) is the fake Stream Dock there.
3. **Python patch version**: `.python-version` should pin the exact 3.14.x (CI's file lists in `tests/data` were
   recorded with uv's CPython 3.14.11), so local builds and every CI leg use the same uv-managed interpreter
   (`python-preference = "only-managed"` in `pyproject.toml` keeps uv off the runners' own Pythons). Move
   it to the newest 3.14.x uv offers (`uv python list 3.14`), then run the Linux build and `scripts/licenses.py`
   locally before merging (a new layout of the interpreter's files shows there), and refresh
   `tests/data/python-files-*.txt`: the Linux list from `build/cli/PKG-00.toc` (the header says how), the Windows
   and macOS lists from that PR's CI artifacts (`gh run download <id>`; map the files in the archives onto the
   interpreter's files). A standard extension module that is new in a list may link a library of its own (`_zstd`
   did in 3.14): `scripts/licenses.py` does not notice, so check it and add it to `LINKED`.
4. **Python itself**: when a newer stable Python has been out for three months and psutil, nvidia-ml-py, Pillow and
   PyInstaller support it, update `.python-version`, `requires-python`, ruff's `target-version`, the
   AGENTS.md/README mentions and the CI badge text in one PR, and refresh the texts in `packaging/licenses` from
   that branch of CPython (`Doc/license.rst`, `Modules/_hacl`).
5. Checks (fix until they all pass; fixing broken code belongs in this PR):
   ```bash
   uv run ruff check . && uv run ruff format --check .
   uv run pytest --cov                       # fails under the threshold in pyproject.toml
   uv run python scripts/screenshots.py && git status --short docs/images
   uv run python cli.py --simulator status
   ```
   The Windows/macOS/Linux builds are checked by CI (`build.yml`); wait for all of them to be green.

## 5. Upstream sources (report, do not adopt blindly)

List what changed since the last review; adopt nothing without tests, and keep every source read only.

1. **psutil** ([giampaolo/psutil](https://github.com/giampaolo/psutil), `HISTORY.rst`): changes to the calls in §4,
   and new readings that would fill an "N/A" (for example temperatures or fans on more systems).
2. **NVML and nvidia-ml-py** ([NVML API reference](https://docs.nvidia.com/deploy/nvml-api/),
   [nvidia-ml-py on PyPI](https://pypi.org/project/nvidia-ml-py/)): deprecated or new device queries for usage,
   memory, temperature, fan, power and clocks.
3. **LibreHardwareMonitor's `data.json`**
   ([releases](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases), and the commits to its web
   server, `HttpServer.cs`): the JSON tree (`Children`, `Text`, `Value`, `Min`, `Max`,
   `SensorId`, `Type`, `ImageURL`), the units in the value strings, authentication, the default port 8085, and
   anything about PawnIO, its driver (the Microsoft vulnerable driver blocklist) or anti-cheat software that the
   README's safety notes should say. A format change: update `adapters/lhm/parse.py` and its fixtures in a PR.
4. **MiraboxSpace/StreamDock-Plugin-SDK**: commits to `SDPythonSDK/` since the commit named in
   `THIRD_PARTY_NOTICES.md`. Fixes relevant to `adapters/streamdock/runtime` may be ported in a PR (update the
   commit in THIRD_PARTY_NOTICES.md); manifest format changes (new keys, `Software.MinimumVersion`) are noted.
5. **macOS references** (`docs/feasibility.md`, sources [M1]-[M12]; techniques only, no code copied):
   psutil's `_psosx.py`, [exelban/stats](https://github.com/exelban/stats) (`Modules/GPU/reader.swift`,
   `Modules/Sensors/readers.swift`: SMC key names for new chips, the `IOAccelerator` statistics), and its issues about
   missing temperatures on new chips, [vladkens/macmon](https://github.com/vladkens/macmon),
   [binlecode/actop](https://github.com/binlecode/actop), macpm and apple-smi; Apple's notes on Gatekeeper and
   PyInstaller's macOS notes (ad-hoc signing). New SMC keys for a new chip: update `adapters/macos/sensors.py` with
   fake-based tests, still marked untested on a Mac until someone reports a run of `docs/testing-macos.md`.
6. **Windows sources** (`docs/feasibility.md`): the PDH counters, `D3DKMT_ADAPTER_PERFDATA` and
   `IOCTL_STORAGE_QUERY_PROPERTY` documentation rarely change; note anything that does.

## 6. Final checks

1. On `main` with everything merged: `git pull --ff-only && uv sync --frozen`, then §4's checks.
2. Independent review: give the merged diffs to a `general-purpose` subagent without your conclusions and fix
   what it finds that is real (in a new PR).
3. Run §2's `pip-audit` again; anything high/critical left goes in the report.

## 7. Read-only check on the real PC (ask)

Only if a user is at the machine: **ask** "Run a read-only check on your PC (`system-monitor status`, and
`status --lhm` if LibreHardwareMonitor runs)?". On Windows from WSL, use the Windows Python
(`uv.exe run --frozen python cli.py status`, see docs/development.md). `status` and `list` only read; nothing else is
run.

## 8. Release (ask)

If the merged changes reach users (a security fix or an update of a dependency shipped in the binaries: psutil,
nvidia-ml-py, Pillow, websocket-client, PyInstaller), **ask** "Publish v<next patch> with these updates?". If yes,
follow [the release skill](../release/SKILL.md) (`/release`) with the patch version already chosen: the version
bump PR, the tag, the release workflow, and the checks of the published files. Put its report line in §9.

## 9. Report

End with this (when called by bulk-maintenance, put its summary first):

```markdown
## maintenance <D>
- Security: fixed <packages / none>; left <package, severity, why / none>
- Merged PRs: #<n> <title> …
- Left open: #<n> <title> — <reason>
- Versions: Python <a> → <b> · uv · psutil · nvidia-ml-py · Pillow · PyInstaller · websocket-client (majors only) · Actions
- Upstream: psutil <changes / none> · NVML <changes / none> · LibreHardwareMonitor <changes / none> · StreamDock SDK <new commits / none> · macOS references <changes / none>
- Behaviour changes: <pictures, readings, build output / none>
- Release: <v<x.y.z> published / not released (why)>
- Gates:
  | Check | Result |
  | --- | --- |
  | ruff · pytest --cov | PASS / FAIL |
  | images unchanged (or reviewed) | … |
  | CI build matrix (Windows, macOS, Linux) | … |
  | devcontainer build (base image / feature major only) | … / SKIP |
  | read-only check on the real PC | … / SKIP |
- Follow-ups for the user: <rebuild the container · a check on the real PC · …>
```

## 10. Clean up

- Remove worktrees under `.maintenance/wt/` (`git worktree remove`), and delete merged local branches
  (`git branch -d`).
- Keep `.maintenance/` (the next run compares against `before.md` and the logs). It is git-ignored.
