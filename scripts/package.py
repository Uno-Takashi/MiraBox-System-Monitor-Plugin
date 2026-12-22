"""Package release files into dist/.

    uv run python scripts/package.py plugin [--win dist/SystemMonitor.exe] [--mac dist/SystemMonitor] \\
        [--require-all] --licenses dist/THIRD_PARTY_LICENSES-windows-x86_64.txt [--licenses ...-macos-arm64.txt]
    uv run python scripts/package.py cli --binary dist/system-monitor --platform linux-x86_64 \\
        --licenses dist/THIRD_PARTY_LICENSES-linux-x86_64.txt
    add --check-tag vX.Y.Z to either to fail unless the tag matches the project version

Every archive carries LICENSE, THIRD_PARTY_NOTICES.md and THIRD_PARTY_LICENSES.txt: the full licence texts of what
the binaries bundle, written by scripts/licenses.py after each build (one file per system; the plugin zip joins
the files of the binaries it carries).

plugin -> com.unotakashi.systemmonitor.sdPlugin.zip: the plugin folder (manifest, property inspector, images) with
          the Windows exe (CodePathWin) and/or the macOS binary (CodePathMac, mode 0755), LICENSE and
          THIRD_PARTY_NOTICES.md inside, ready to unpack into MiraBox Stream Dock's plugins folder. Logs, credentials
          (*.env) and binaries left in the folder by a local test are never packed. --require-all (releases) fails
          unless both binaries are given.
cli    -> system-monitor-<version>-<platform>.zip (Windows) or .tar.gz (Linux, macOS): the command line with a
          README, LICENSE and the third-party notices and licences.

The project version must agree in pyproject.toml, the manifest and src/system_monitor/_version.py.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = "com.unotakashi.systemmonitor.sdPlugin"
WIN_EXE = "SystemMonitor.exe"
MAC_BIN = "SystemMonitor"
CLI_NAME = "system-monitor"
VERSION_FILE = Path("src") / "system_monitor" / "_version.py"
LICENSE_FILES = ("LICENSE", "THIRD_PARTY_NOTICES.md")
LICENSES_NAME = "THIRD_PARTY_LICENSES.txt"
# Never packed from the plugin folder: what a local run leaves there (logs, the user's LibreHardwareMonitor
# credentials, a binary copied in to try it; the zip gets the binaries given on the command line) and what the
# operating system drops into folders.
SKIPPED_DIRS = frozenset({"logs", "__pycache__"})
SYSTEM_FILES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
CLI_README = """system-monitor {version} ({platform})

The command line of the System Monitor plugin for MiraBox Stream Dock: CPU, GPU, memory, disks, network,
fans and temperatures of this computer, read from the operating system and the drivers (read only, no
account, no network but an optional local LibreHardwareMonitor). Unofficial; not affiliated with MiraBox.

    system-monitor status
    system-monitor status --json
    system-monitor list
    system-monitor --simulator status
    system-monitor --help

Documentation: https://github.com/Uno-Takashi/MiraBox-System-Monitor-Plugin#command-line
"""
NOTES = {
    "windows": """
Windows: fans and the CPU and board temperatures need LibreHardwareMonitor's web server on this computer
(`system-monitor status --lhm`; see the documentation for running it safely, bound to 127.0.0.1).
""",
    "linux": """
Linux: MiraBox Stream Dock has no Linux version, so only the command line exists here.
""",
}


def versions(root: Path = ROOT) -> dict[str, str]:
    """The version each file states; raises SystemExit when one of them is missing."""
    files = {
        "pyproject.toml": root / "pyproject.toml",
        "manifest.json": root / PLUGIN / "manifest.json",
        "_version.py": root / VERSION_FILE,
    }
    for name, path in files.items():
        if not path.is_file():
            raise SystemExit(f"{path} not found: {name} carries the version")
    project = tomllib.loads(files["pyproject.toml"].read_text(encoding="utf-8"))["project"]["version"]
    manifest = json.loads(files["manifest.json"].read_text(encoding="utf-8")).get("Version", "?")
    match = re.search(
        r'^(?:__version__|VERSION)\s*=\s*"([^"]+)"', files["_version.py"].read_text(encoding="utf-8"), re.M
    )
    return {"pyproject.toml": project, "manifest.json": manifest, "_version.py": match.group(1) if match else "?"}


def check_version(tag: str | None, root: Path = ROOT) -> str:
    """The project version; raises SystemExit when the files disagree or the tag does not match."""
    found = versions(root)
    if len(set(found.values())) != 1:
        raise SystemExit(f"version mismatch: {found}")
    version = found["pyproject.toml"]
    if tag and tag.removeprefix("v") != version:
        raise SystemExit(f"tag {tag} does not match version {version}")
    return version


def joined_licenses(files: list[Path]) -> bytes:
    """The THIRD_PARTY_LICENSES.txt of an archive: the files scripts/licenses.py wrote for its binaries, joined."""
    if not files:
        raise SystemExit("give --licenses: the full licence texts of the bundled software (scripts/licenses.py)")
    for f in files:
        if not f.is_file():
            raise SystemExit(f"{f} not found: run scripts/licenses.py after the build")
    return b"\n\n".join(f.read_bytes().rstrip() for f in files) + b"\n"


def packed(relative: PurePosixPath) -> bool:
    """Whether a file of the plugin folder goes into the zip."""
    if SKIPPED_DIRS.intersection(relative.parts[:-1]):
        return False
    name = relative.name
    if name.lower().endswith(".env") or name.lower().startswith(".env"):
        return False  # the user's credentials (credentials.env) never leave their machine
    if name in SYSTEM_FILES:
        return False
    return not (len(relative.parts) == 1 and name in (WIN_EXE, MAC_BIN))


def plugin_files(root: Path = ROOT) -> list[tuple[Path, str]]:
    """(file, name in the zip) of the plugin folder, sorted, without what `packed` refuses."""
    folder = root / PLUGIN
    if not (folder / "manifest.json").is_file():
        raise SystemExit(f"{folder / 'manifest.json'} not found")
    found = []
    for path in sorted(folder.rglob("*")):
        relative = PurePosixPath(path.relative_to(folder).as_posix())
        if path.is_file() and packed(relative):
            found.append((path, f"{PLUGIN}/{relative}"))
    return found


def add(z: zipfile.ZipFile, name: str, data: bytes, mode: int) -> None:
    info = zipfile.ZipInfo(name)
    info.external_attr = mode << 16  # writestr with a bare name would make it 0600: unreadable for others
    info.compress_type = zipfile.ZIP_DEFLATED
    z.writestr(info, data)


def package_plugin(
    win: Path | None, mac: Path | None, out: Path, require_all: bool, licenses: list[Path], root: Path = ROOT
) -> Path:
    binaries = {WIN_EXE: win, MAC_BIN: mac}
    for path in binaries.values():
        if path is not None and not path.is_file():
            raise SystemExit(f"{path} not found: build it first (uv run pyinstaller --noconfirm main.spec)")
    if require_all and not all(binaries.values()):
        raise SystemExit("a release needs both the Windows exe (--win) and the macOS binary (--mac)")
    if not any(binaries.values()):
        raise SystemExit("give --win and/or --mac")
    texts = joined_licenses(licenses)
    if require_all:
        for system in ("windows", "macos"):
            if f"binaries for {system}".encode() not in texts:
                raise SystemExit(f"a release zip needs the licence texts of the {system} build too (--licenses)")
    files = plugin_files(root)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path, name in files:
            add(z, name, path.read_bytes(), 0o644)
        for name in LICENSE_FILES:  # the binaries bundle third-party code: its licences travel with them
            add(z, f"{PLUGIN}/{name}", (root / name).read_bytes(), 0o644)
        add(z, f"{PLUGIN}/{LICENSES_NAME}", texts, 0o644)
        for name, path in binaries.items():
            if path is not None:
                add(z, f"{PLUGIN}/{name}", path.read_bytes(), 0o755)  # the macOS binary stays executable
    return out


def package_cli(
    binary: Path, platform: str, out_dir: Path, version: str, licenses: list[Path], root: Path = ROOT
) -> Path:
    if not binary.is_file():
        raise SystemExit(f"{binary} not found: build it first (uv run pyinstaller --noconfirm cli.spec)")
    texts = joined_licenses(licenses)
    system = platform.split("-", 1)[0]
    folder = f"{CLI_NAME}-{version}-{platform}"
    readme = CLI_README.format(version=version, platform=platform) + NOTES.get(system, "")
    files: list[tuple[str, bytes, int]] = [
        (f"{folder}/{binary.name}", binary.read_bytes(), 0o755),
        (f"{folder}/README.txt", readme.encode(), 0o644),
        *((f"{folder}/{name}", (root / name).read_bytes(), 0o644) for name in LICENSE_FILES),
        (f"{folder}/{LICENSES_NAME}", texts, 0o644),
    ]
    out_dir.mkdir(parents=True, exist_ok=True)
    if system == "windows":
        out = out_dir / f"{folder}.zip"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data, mode in files:
                add(z, name, data, mode)
    else:
        out = out_dir / f"{folder}.tar.gz"
        with tarfile.open(out, "w:gz") as tar:
            for name, data, mode in files:
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), mode
                tar.addfile(info, io.BytesIO(data))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="what", required=True)
    plugin = sub.add_parser("plugin", help="the MiraBox Stream Dock plugin zip")
    plugin.add_argument("--win", type=Path, help=f"the Windows {WIN_EXE}")
    plugin.add_argument("--mac", type=Path, help=f"the macOS {MAC_BIN}")
    plugin.add_argument("--require-all", action="store_true", help="fail unless both binaries are given")
    plugin.add_argument("--out", type=Path, default=ROOT / "dist" / f"{PLUGIN}.zip")
    cli = sub.add_parser("cli", help="a command line archive")
    cli.add_argument("--binary", type=Path, required=True)
    cli.add_argument("--platform", required=True, help="e.g. windows-x86_64, macos-arm64, linux-x86_64")
    cli.add_argument("--out-dir", type=Path, default=ROOT / "dist")
    for p in (plugin, cli):
        p.add_argument("--check-tag", help="a release tag such as v0.1.0")
        p.add_argument(
            "--licenses", type=Path, action="append", default=[], help="a file scripts/licenses.py wrote (repeatable)"
        )
    args = ap.parse_args(argv)

    version = check_version(args.check_tag, ROOT)
    if args.what == "plugin":
        out = package_plugin(args.win, args.mac, args.out, args.require_all, args.licenses, ROOT)
    else:
        out = package_cli(args.binary, args.platform, args.out_dir, version, args.licenses, ROOT)
    print(f"wrote {out} ({out.stat().st_size // 1024} KiB), version {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
