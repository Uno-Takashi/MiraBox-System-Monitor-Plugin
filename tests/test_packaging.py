"""The release packaging: scripts/package.py, the PyInstaller specs, the manifest's names and the notices.

Most tests build a small repository in a temporary folder, so they check the packaging rules on their own; the
tests named "this repository" check the real files (the manifest, the versions, the lazily imported adapters).
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import stat
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("package", ROOT / "scripts" / "package.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)

VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
ACTIONS = ("cpu", "gpu", "memory", "disk", "network", "sensors")
# The modules the composition roots import lazily (the project's contract): both specs must bundle them.
LAZY = [
    "system_monitor.adapters.windows",
    "system_monitor.adapters.windows.pdh",
    "system_monitor.adapters.windows.d3dkmt",
    "system_monitor.adapters.windows.dxgi",
    "system_monitor.adapters.windows.storage",
    "system_monitor.adapters.windows.cpu",
    "system_monitor.adapters.windows.disks",
    "system_monitor.adapters.windows.gpu",
    "system_monitor.adapters.nvidia.nvml",
    "system_monitor.adapters.macos",
    "system_monitor.adapters.macos.iokit",
    "system_monitor.adapters.macos.smc",
    "system_monitor.adapters.macos.gpu",
    "system_monitor.adapters.macos.sensors",
    "system_monitor.adapters.linux",
    "system_monitor.adapters.lhm",
    "system_monitor.adapters.lhm.client",
    "system_monitor.adapters.lhm.parse",
    "system_monitor.adapters.simulator",
]


def licences(tmp_path, *platforms):
    files = []
    for platform in platforms:
        f = tmp_path / f"THIRD_PARTY_LICENSES-{platform}.txt"
        f.write_text(f"Third-party licences of the System Monitor Plugin 1.2.3 binaries for {platform}\n...\n")
        files.append(f)
    return files


@pytest.fixture
def repo(tmp_path):
    """A small copy of the repository: the version files, the licence files and a plugin folder with the litter a
    local run leaves (logs, the user's credentials, a copied binary, the OS's folder files)."""
    root = tmp_path / "repo"
    for name in ("pyproject.toml", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, root / name)
    (root / "src" / "system_monitor").mkdir(parents=True)
    (root / "src" / "system_monitor" / "_version.py").write_text(f'VERSION = "{VERSION}"\n', encoding="utf-8")
    folder = root / package.PLUGIN
    manifest = {"Version": VERSION, "CodePathWin": package.WIN_EXE, "CodePathMac": package.MAC_BIN}
    files = {
        "manifest.json": json.dumps(manifest),
        "propertyInspector/cpu.html": "<html></html>",
        "static/img/plugin.png": "png",
        "logs/plugin.log": "a log",
        "credentials.env": "SYSTEM_MONITOR_LHM_PASSWORD=secret",
        "propertyInspector/.env.local": "secret",
        "static/img/.DS_Store": "finder",
        "static/img/Thumbs.db": "explorer",
        package.WIN_EXE: "an old copy",
        package.MAC_BIN: "an old copy",
    }
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def binaries(tmp_path):
    win, mac = tmp_path / "SystemMonitor.exe", tmp_path / "SystemMonitor"
    win.write_bytes(b"MZ windows")
    mac.write_bytes(b"\xcf\xfa\xed\xfe macos")
    return win, mac


# --- versions ------------------------------------------------------------------------------------------------


def test_the_versions_agree_in_this_repository():
    assert package.check_version(None) == VERSION == package.check_version("v" + VERSION)


def test_every_build_uses_uvs_build_of_one_exact_python():
    """The binaries bundle the interpreter: an exact version, and never one the computer happens to have."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = (ROOT / ".python-version").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"3\.\d+\.\d+", version)
    assert project["project"]["requires-python"].startswith(f">={version.rsplit('.', 1)[0]},")
    assert project["tool"]["uv"]["python-preference"] == "only-managed"


def test_a_wrong_tag_fails(repo):
    assert package.check_version(f"v{VERSION}", repo) == VERSION
    with pytest.raises(SystemExit, match="does not match"):
        package.check_version("v9.9.9", repo)


@pytest.mark.parametrize("where", ["manifest", "version file"])
def test_disagreeing_files_fail(repo, where):
    if where == "manifest":
        manifest = repo / package.PLUGIN / "manifest.json"
        manifest.write_text(json.dumps({"Version": "0.0.0-other"}), encoding="utf-8")
    else:
        (repo / package.VERSION_FILE).write_text('VERSION = "0.0.0-other"\n', encoding="utf-8")
    with pytest.raises(SystemExit, match="mismatch"):
        package.check_version(None, repo)


def test_a_missing_version_file_fails(repo):
    (repo / package.PLUGIN / "manifest.json").unlink()
    with pytest.raises(SystemExit, match="manifest.json carries the version"):
        package.check_version(None, repo)


# --- the plugin zip ------------------------------------------------------------------------------------------


def test_the_plugin_zip_has_the_folder_and_both_binaries(tmp_path, repo, binaries):
    win, mac = binaries
    out = package.package_plugin(
        win, mac, tmp_path / "out.zip", True, licences(tmp_path, "windows-x86_64", "macos-arm64"), repo
    )
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        assert {f"{package.PLUGIN}/manifest.json", f"{package.PLUGIN}/static/img/plugin.png"} <= names
        assert z.read(f"{package.PLUGIN}/{package.WIN_EXE}") == b"MZ windows"  # the build, not the old copy
        assert z.read(f"{package.PLUGIN}/{package.MAC_BIN}") == b"\xcf\xfa\xed\xfe macos"
        assert stat.S_IMODE(z.getinfo(f"{package.PLUGIN}/{package.MAC_BIN}").external_attr >> 16) == 0o755
        for name in names - {f"{package.PLUGIN}/{package.WIN_EXE}", f"{package.PLUGIN}/{package.MAC_BIN}"}:
            assert stat.S_IMODE(z.getinfo(name).external_attr >> 16) == 0o644, name  # readable after unzipping
        assert all(n.startswith(package.PLUGIN + "/") for n in names)
        assert len(names) == len(z.namelist())  # no name twice


def test_the_plugin_zip_leaves_out_logs_credentials_and_litter(tmp_path, repo, binaries):
    win, _ = binaries
    out = package.package_plugin(win, None, tmp_path / "out.zip", False, licences(tmp_path, "windows-x86_64"), repo)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    assert not any("/logs/" in n for n in names)
    assert not any(n.endswith(".env") or "/.env" in n for n in names)
    assert not any(n.endswith((".DS_Store", "Thumbs.db")) for n in names)
    assert f"{package.PLUGIN}/{package.MAC_BIN}" not in names  # only the binaries given are packed


def test_a_release_needs_both_binaries(tmp_path, repo, binaries):
    win, _ = binaries
    texts = licences(tmp_path, "windows-x86_64", "macos-arm64")
    with pytest.raises(SystemExit, match="both"):
        package.package_plugin(win, None, tmp_path / "out.zip", True, texts, repo)
    assert package.package_plugin(win, None, tmp_path / "win-only.zip", False, texts, repo).exists()


def test_a_missing_binary_or_plugin_folder_fails(tmp_path, repo, binaries):
    texts = licences(tmp_path, "windows-x86_64", "macos-arm64")
    with pytest.raises(SystemExit, match="not found"):
        package.package_plugin(tmp_path / "nope.exe", None, tmp_path / "out.zip", False, texts, repo)
    with pytest.raises(SystemExit, match="give"):
        package.package_plugin(None, None, tmp_path / "out.zip", False, texts, repo)
    shutil.rmtree(repo / package.PLUGIN)
    with pytest.raises(SystemExit, match="manifest.json not found"):
        package.package_plugin(binaries[0], None, tmp_path / "out.zip", False, texts, repo)


def test_the_full_licence_texts_are_required(tmp_path, repo, binaries):
    win, mac = binaries
    with pytest.raises(SystemExit, match="licence texts"):
        package.package_plugin(win, mac, tmp_path / "p.zip", False, [], repo)
    with pytest.raises(SystemExit, match="not found"):
        package.package_plugin(win, mac, tmp_path / "p.zip", False, [tmp_path / "nope.txt"], repo)
    with pytest.raises(SystemExit, match="macos"):  # a release zip carries both binaries: the texts of both
        package.package_plugin(win, mac, tmp_path / "p.zip", True, licences(tmp_path, "windows-x86_64"), repo)
    binary = tmp_path / "system-monitor"
    binary.write_bytes(b"cli")
    with pytest.raises(SystemExit, match="licence texts"):
        package.package_cli(binary, "linux-x86_64", tmp_path, "1.2.3", [], repo)


# --- the command line archives -------------------------------------------------------------------------------


def test_the_cli_archive_for_linux(tmp_path, repo):
    binary = tmp_path / "system-monitor"
    binary.write_bytes(b"\x7fELF cli")
    out = package.package_cli(binary, "linux-x86_64", tmp_path, "1.2.3", licences(tmp_path, "linux-x86_64"), repo)
    assert out.name == "system-monitor-1.2.3-linux-x86_64.tar.gz"
    with tarfile.open(out) as tar:
        members = {m.name: m for m in tar.getmembers()}
        folder = "system-monitor-1.2.3-linux-x86_64"
        assert members[f"{folder}/system-monitor"].mode == 0o755
        assert members[f"{folder}/README.txt"].mode == 0o644
        readme = tar.extractfile(f"{folder}/README.txt").read().decode()
    assert "1.2.3" in readme and "no Linux version" in readme and "system-monitor status" in readme


def test_the_cli_archive_for_windows_is_a_zip(tmp_path, repo):
    binary = tmp_path / "system-monitor.exe"
    binary.write_bytes(b"MZ cli")
    out = package.package_cli(binary, "windows-x86_64", tmp_path, "1.2.3", licences(tmp_path, "windows-x86_64"), repo)
    assert out.name == "system-monitor-1.2.3-windows-x86_64.zip"
    with zipfile.ZipFile(out) as z:
        assert "system-monitor-1.2.3-windows-x86_64/system-monitor.exe" in z.namelist()
        readme = z.read("system-monitor-1.2.3-windows-x86_64/README.txt").decode()
        mode = z.getinfo("system-monitor-1.2.3-windows-x86_64/LICENSE").external_attr >> 16
    assert "LibreHardwareMonitor" in readme and "127.0.0.1" in readme and stat.S_IMODE(mode) == 0o644


def test_the_cli_archive_for_macos(tmp_path, repo):
    binary = tmp_path / "system-monitor"
    binary.write_bytes(b"\xcf\xfa\xed\xfe cli")
    out = package.package_cli(binary, "macos-arm64", tmp_path, "1.2.3", licences(tmp_path, "macos-arm64"), repo)
    assert out.name == "system-monitor-1.2.3-macos-arm64.tar.gz"
    with tarfile.open(out) as tar:
        readme = tar.extractfile("system-monitor-1.2.3-macos-arm64/README.txt").read().decode()
    assert "LibreHardwareMonitor" not in readme.split("Documentation:")[1]  # the Windows note only


def test_every_archive_carries_the_license_and_the_notices(tmp_path, repo, binaries):
    win, mac = binaries
    texts = licences(tmp_path, "windows-x86_64", "macos-arm64")
    with zipfile.ZipFile(package.package_plugin(win, mac, tmp_path / "p.zip", True, texts, repo)) as z:
        names = set(z.namelist())
        assert {f"{package.PLUGIN}/LICENSE", f"{package.PLUGIN}/THIRD_PARTY_NOTICES.md"} <= names
        text = z.read(f"{package.PLUGIN}/THIRD_PARTY_LICENSES.txt").decode()
        assert "binaries for windows-x86_64" in text and "binaries for macos-arm64" in text
        assert z.read(f"{package.PLUGIN}/LICENSE") == (ROOT / "LICENSE").read_bytes()
    for platform, name in (("linux-x86_64", "system-monitor"), ("windows-x86_64", "system-monitor.exe")):
        binary = tmp_path / name
        binary.write_bytes(b"cli")
        out = package.package_cli(binary, platform, tmp_path / platform, "1.2.3", licences(tmp_path, platform), repo)
        folder = f"system-monitor-1.2.3-{platform}"
        if out.suffix == ".zip":
            with zipfile.ZipFile(out) as z:
                names = set(z.namelist())
        else:
            with tarfile.open(out) as tar:
                names = set(tar.getnames())
        assert {f"{folder}/LICENSE", f"{folder}/THIRD_PARTY_NOTICES.md", f"{folder}/THIRD_PARTY_LICENSES.txt"} <= names


def test_main_entry(tmp_path, repo, binaries, capsys, monkeypatch):
    monkeypatch.setattr(package, "ROOT", repo)
    win, mac = binaries
    out = tmp_path / "plugin.zip"
    files = [str(f) for f in licences(tmp_path, "windows-x86_64", "macos-arm64")]
    args = ["plugin", "--win", str(win), "--mac", str(mac), "--require-all", "--out", str(out)]
    assert package.main([*args, "--licenses", files[0], "--licenses", files[1], "--check-tag", f"v{VERSION}"]) == 0
    assert out.exists() and "wrote" in capsys.readouterr().out
    binary = tmp_path / "system-monitor"
    binary.write_bytes(b"cli")
    cli = ["cli", "--binary", str(binary), "--platform", "linux-x86_64", "--out-dir", str(tmp_path / "cli")]
    assert package.main([*cli, "--licenses", files[0]]) == 0
    assert (tmp_path / "cli" / f"system-monitor-{VERSION}-linux-x86_64.tar.gz").exists()
    with pytest.raises(SystemExit, match="does not match"):
        package.main([*cli, "--licenses", files[0], "--check-tag", "v9.9.9"])


# --- this repository: the manifest and the notices -----------------------------------------------------------


def manifest() -> dict:
    return json.loads((ROOT / package.PLUGIN / "manifest.json").read_text(encoding="utf-8"))


def test_the_manifest_of_this_repository_names_the_packaged_binaries():
    data = manifest()
    assert data["CodePathWin"] == package.WIN_EXE and data["CodePathMac"] == package.MAC_BIN
    assert {o["Platform"] for o in data["OS"]} == {"windows", "mac"}


def test_the_manifest_of_this_repository_has_the_six_actions_on_keys_and_knobs():
    data = manifest()
    actions = {a["UUID"]: a for a in data["Actions"]}
    assert set(actions) == {f"com.unotakashi.systemmonitor.{name}" for name in ACTIONS}
    for uuid, action in actions.items():
        assert action["Controllers"] == ["Keypad", "Knob"], uuid
    folder = ROOT / package.PLUGIN
    paths = [data["Icon"], data["CategoryIcon"]]
    for action in actions.values():
        paths += [action["Icon"], *(s["Image"] for s in action.get("States", [])), action["PropertyInspectorPath"]]
    for path in paths:  # Stream Dock adds the extension of an image named without one
        assert any((folder / f"{path}{ext}").is_file() for ext in ("", ".png", ".svg")), path


def test_the_notices_name_what_the_binaries_bundle():
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for bundled in (
        "MiraboxSpace",
        "psutil",
        "nvidia-ml-py",
        "Pillow",
        "websocket-client",
        "Apache-2.0",
        "OpenSSL",
        "PyInstaller",
        "Python Software Foundation",
        "THIRD_PARTY_LICENSES.txt",
        "LibreHardwareMonitor",
        "not bundled",
        "exelban/stats",
        "vladkens/macmon",
        "binlecode/actop",
    ):
        assert bundled in notices, bundled


# --- the PyInstaller specs -----------------------------------------------------------------------------------


def shared_part(name: str) -> str:
    source = (ROOT / name).read_text(encoding="utf-8")
    start, end = source.index("# --- shared with"), source.index("# --- end of the shared part")
    return source[source.index("\n", start) : end]


def test_both_specs_share_the_same_helpers():
    assert shared_part("main.spec") == shared_part("cli.spec")


def stub_tree(root: Path) -> Path:
    """A source tree with every lazily imported adapter, as a spec sees it."""
    adapters = root / "src" / "system_monitor" / "adapters"
    for module in LAZY:
        parts = module.split(".")[2:]
        path = adapters.joinpath(*parts)
        if module == "system_monitor.adapters.linux":
            path.with_suffix(".py").parent.mkdir(parents=True, exist_ok=True)
            path.with_suffix(".py").write_text("", encoding="utf-8")
        elif len(parts) == 1:
            (path / "__init__.py").parent.mkdir(parents=True, exist_ok=True)
            (path / "__init__.py").write_text("", encoding="utf-8")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            (path.parent / "__init__.py").touch()
            path.with_suffix(".py").write_text("", encoding="utf-8")
    return root


def run_spec(name: str, platform: str, monkeypatch, specpath: Path, binaries=()) -> dict:
    """Run a spec with a stand-in PyInstaller (Analysis, PYZ, EXE) and record what it asks for."""
    calls: dict = {}

    class Analysis:
        def __init__(self, scripts, **options):
            calls["scripts"], calls["analysis"] = scripts, options
            self.binaries, self.pure, self.scripts, self.datas = list(binaries), ["pure"], ["script"], []

    def pyz(pure):
        calls["pyz"] = pure
        return "pyz"

    def exe(*parts, **options):
        calls["exe"] = options
        return "exe"

    namespace = {"Analysis": Analysis, "PYZ": pyz, "EXE": exe, "SPECPATH": str(specpath)}
    code = compile((ROOT / name).read_text(encoding="utf-8"), name, "exec")
    with monkeypatch.context() as patched:  # the spec reads sys.platform; nothing else runs meanwhile
        patched.setattr(sys, "platform", platform)
        exec(code, namespace)
    calls["binaries"] = namespace["a"].binaries
    return calls


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_the_plugin_spec(tmp_path, monkeypatch, platform):
    calls = run_spec("main.spec", platform, monkeypatch, stub_tree(tmp_path))
    assert calls["scripts"] == ["main.py"] and calls["analysis"]["pathex"] == ["src"]
    hidden = calls["analysis"]["hiddenimports"]
    assert set(LAZY) <= set(hidden) and "PIL.ImageFont" in hidden
    assert ("pynvml" in hidden) == (platform != "darwin")  # nvidia-ml-py is not installed on macOS
    assert calls["exe"]["name"] == package.WIN_EXE.removesuffix(".exe") == package.MAC_BIN
    assert calls["exe"]["console"] is (platform != "win32")  # no console window on Windows
    assert "tkinter" in calls["analysis"]["excludes"]


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_the_command_line_spec(tmp_path, monkeypatch, platform):
    calls = run_spec("cli.spec", platform, monkeypatch, stub_tree(tmp_path))
    assert calls["scripts"] == ["cli.py"]
    hidden = calls["analysis"]["hiddenimports"]
    assert set(LAZY) <= set(hidden) and ("pynvml" in hidden) == (platform != "darwin")
    assert {"PIL", "websocket", "websockets", "tkinter"} <= set(calls["analysis"]["excludes"])
    assert "PIL.ImageFont" not in hidden
    assert calls["exe"]["name"] == package.CLI_NAME and calls["exe"]["console"] is True


@pytest.mark.parametrize("name", ["main.spec", "cli.spec"])
def test_the_specs_leave_the_universal_c_runtime_out_on_windows(tmp_path, monkeypatch, name):
    """The Universal C run-time ships with Windows 10 and later; a PATH folder (a JDK) must not add it."""
    found = [
        ("api-ms-win-core-console-l1-1-0.dll", "C:/jdk/bin/api-ms-win-core-console-l1-1-0.dll", "BINARY"),
        ("API-MS-Win-CRT-Runtime-l1-1-0.dll", "C:/jdk/bin/API-MS-Win-CRT-Runtime-l1-1-0.dll", "BINARY"),
        ("x\\ucrtbase.dll", "C:/jdk/bin/ucrtbase.dll", "BINARY"),
        ("VCRUNTIME140.dll", "C:/Python/vcruntime140.dll", "BINARY"),
        ("python314.dll", "C:/Python/python314.dll", "BINARY"),
        ("psutil\\_psutil_windows.pyd", "C:/site-packages/psutil/_psutil_windows.pyd", "EXTENSION"),
    ]
    tree = stub_tree(tmp_path)
    kept = [b[0] for b in run_spec(name, "win32", monkeypatch, tree, found)["binaries"]]
    assert kept == ["VCRUNTIME140.dll", "python314.dll", "psutil\\_psutil_windows.pyd"]
    assert len(run_spec(name, "darwin", monkeypatch, tree, found)["binaries"]) == len(found)  # Windows only


def lazy_modules(src: Path, adapters=None) -> list[str]:
    namespace: dict = {"SPECPATH": str(src.parent)}
    exec("import os\nimport re\n" + shared_part("main.spec"), namespace)
    return namespace["lazy_modules"](str(src)) if adapters is None else namespace["lazy_modules"](str(src), adapters)


def test_the_lazy_modules_come_from_the_source_tree(tmp_path):
    src = stub_tree(tmp_path) / "src"
    adapters = src / "system_monitor" / "adapters"
    (adapters / "simulator" / "scenarios").mkdir()
    (adapters / "simulator" / "scenarios" / "__init__.py").touch()
    (adapters / "simulator" / "scenarios" / "busy.py").touch()
    (adapters / "simulator" / "__pycache__").mkdir()
    (adapters / "simulator" / "__pycache__" / "x.cpython-314.pyc").touch()
    (adapters / "simulator" / "data").mkdir()  # not a package: nothing to import
    (adapters / "simulator" / "data" / "helper.py").touch()
    (adapters / "simulator" / "notes.txt").touch()
    found = lazy_modules(src)
    nested = {"system_monitor.adapters.simulator.scenarios", "system_monitor.adapters.simulator.scenarios.busy"}
    assert set(found) == {*LAZY, "system_monitor.adapters.nvidia", *nested}
    assert len(found) == len(set(found))
    assert lazy_modules(src, ("linux",)) == ["system_monitor.adapters.linux"]
    shutil.rmtree(adapters / "lhm")
    with pytest.raises(SystemExit, match="lhm: a lazily imported adapter is missing"):
        lazy_modules(src)


def test_this_repository_has_every_lazily_imported_module_the_specs_bundle():
    """The modules of the contract exist under the names the composition roots import (a missing adapter, or one
    under another name, would fail the build)."""
    found = lazy_modules(ROOT / "src")
    assert set(LAZY) <= set(found), sorted(set(LAZY) - set(found))
    for module in found:
        path = ROOT / "src" / Path(*module.split("."))
        assert path.with_suffix(".py").is_file() or (path / "__init__.py").is_file(), module


def test_the_specs_name_the_binaries_the_workflows_and_scripts_use():
    build = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    for name in (package.WIN_EXE, package.MAC_BIN, f"{package.CLI_NAME}${{EXE_SUFFIX}}", f"{package.PLUGIN}.zip"):
        assert name in build, name
    for script in ("exe_smoke.py", "cli_smoke.py"):
        text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
        assert re.search(r"SystemMonitor|system-monitor", text), script
