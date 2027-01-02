"""The licence generator (scripts/licenses.py): what a build bundles -> name, exact version and full licence text."""

from __future__ import annotations

import importlib.metadata as metadata
import importlib.util
import json
import platform
import sys
from pathlib import Path

import PIL
import psutil
import pytest
import websocket

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("licenses", ROOT / "scripts" / "licenses.py")
licenses = importlib.util.module_from_spec(spec)
sys.modules["licenses"] = licenses  # dataclasses look their module up
spec.loader.exec_module(licenses)

_NVML = importlib.util.find_spec("pynvml")  # nvidia-ml-py is not installed on macOS
PYNVML = Path(_NVML.origin) if _NVML and _NVML.origin else None
needs_nvml = pytest.mark.skipif(PYNVML is None, reason="nvidia-ml-py is not installed on macOS")
PSUTIL_DIR = Path(psutil.__file__).parent
PSUTIL_EXTENSION = next(PSUTIL_DIR.glob("_psutil_*"))
PIL_DIR = Path(PIL.__file__).parent
BASE = Path(sys.base_prefix)


def write_tocs(folder: Path, modules=(), binaries=()) -> Path:
    """PyInstaller-like tables of contents (the same literal format) naming real files of this environment."""
    folder.mkdir(parents=True, exist_ok=True)
    pyz = ("PYZ-00.pyz", [(name, str(path), "PYMODULE") for name, path in modules])
    pkg = (
        "app.pkg",
        {"options": True},
        [("pyi-contents-directory _internal", "", "OPTION")] + [(n, str(p), k) for n, p, k in binaries],
    )
    (folder / "PYZ-00.toc").write_text(repr(pyz), encoding="utf-8")
    (folder / "PKG-00.toc").write_text(repr(pkg), encoding="utf-8")
    return folder


def plugin_like_build(tmp_path: Path) -> Path:
    return write_tocs(
        tmp_path / "build",
        modules=[
            ("PIL.Image", PIL_DIR / "Image.py"),
            ("websocket", Path(websocket.__file__)),
            ("json", Path(json.__file__)),
            ("psutil", Path(psutil.__file__)),
            ("system_monitor._version", ROOT / "src" / "system_monitor" / "_version.py"),
            *([("pynvml", PYNVML)] if PYNVML else []),
        ],
        binaries=[
            (f"psutil/{PSUTIL_EXTENSION.name}", PSUTIL_EXTENSION, "EXTENSION"),
            ("main.py", ROOT / "main.py", "PYSOURCE"),
        ],
    )


def by_name(components):
    return {c.name: c for c in components}


def test_every_bundled_distribution_python_and_the_bootloader_get_their_texts(tmp_path):
    found = by_name(licenses.collect([plugin_like_build(tmp_path)]))
    python = found["Python"]
    assert python.version == platform.python_version()
    assert any("Python Software Foundation" in text for _, text in python.texts)
    assert any("OpenSSL" in text for _, text in python.texts)  # CPython's incorporated software
    pillow, ws, ps = found["pillow"], found["websocket-client"], found["psutil"]
    assert pillow.version == metadata.version("pillow") and "MIT-CMU" in pillow.texts[0][1]
    assert "Apache License" in ws.texts[0][1] and "PIL/Image.py" not in ws.bundled
    assert ps.version == metadata.version("psutil") and "Giampaolo Rodola" in ps.texts[0][1]
    assert f"psutil/{PSUTIL_EXTENSION.name}" in ps.bundled and "pypi.org/project/psutil" in ps.source
    bootloader = found["PyInstaller bootloader and run-time"]
    assert (
        bootloader.version == metadata.version("pyinstaller") and "GNU GENERAL PUBLIC LICENSE" in bootloader.texts[0][1]
    )
    assert not any("system" in c.name.lower() for c in found.values())  # this project: LICENSE


@needs_nvml
def test_nvidia_ml_py_gets_the_licence_header_of_pynvml(tmp_path):
    """Its wheel has no licence file: the BSD-3-Clause text is the header of pynvml.py, copied as installed."""
    nvml = by_name(licenses.collect([plugin_like_build(tmp_path)]))["nvidia-ml-py"]
    assert nvml.version == metadata.version("nvidia-ml-py") and nvml.licence == "BSD-3-Clause (stated in pynvml.py)"
    (title, text), *more = nvml.texts
    assert title == "pynvml.py (licence header)" and not more
    assert text.startswith("Copyright (c)") and "NVIDIA Corporation" in text and "Redistribution and use" in text
    assert "#" not in text and "POSSIBILITY OF SUCH DAMAGE." in text
    assert "import" not in text  # the header only, not the code after it


class FakeDist:
    """An installed distribution without licence files whose module is a file under `tmp_path`."""

    def __init__(self, folder: Path, name: str = "nvidia-ml-py"):
        self.folder, self.files = folder, [f"{name}-1.0.dist-info/METADATA", "pynvml.py"]
        self.metadata = Meta(Name=name)
        self.version = "1.0"

    def locate_file(self, name):
        return self.folder / name

    def read_text(self, name):
        return None


class Meta(dict):
    def get_all(self, key):
        return None


def test_a_header_without_a_licence_is_no_licence(tmp_path):
    fake = FakeDist(tmp_path)
    assert licenses.header_licence(fake, "pynvml.py") == []  # no such file
    (tmp_path / "pynvml.py").write_text("# Copyright (c) NVIDIA\n# All rights reserved.\nimport os\n")
    assert licenses.licence_texts(fake) == []
    with pytest.raises(licenses.MissingLicence, match="nvidia-ml-py 1.0 has no licence file"):
        licenses.distribution_component(fake)
    (tmp_path / "pynvml.py").write_text(
        "#####\n# Copyright (c) X\n#\n# Redistribution and use ... ok\n#####\n\nx = 1\n"
    )
    header = "Copyright (c) X\n\nRedistribution and use ... ok\n"
    assert licenses.licence_texts(fake) == [("pynvml.py (licence header)", header)]
    other = FakeDist(tmp_path, name="other")
    assert licenses.licence_texts(other) == []  # only the distributions named in HEADER_LICENSED


def test_a_bundled_distribution_without_a_licence_fails(tmp_path, monkeypatch, capsys):
    build = plugin_like_build(tmp_path)
    original = licenses.licence_texts
    monkeypatch.setattr(licenses, "licence_texts", lambda d: [] if d.metadata["Name"] == "psutil" else original(d))
    with pytest.raises(licenses.MissingLicence, match="psutil .* has no licence file"):
        licenses.collect([build])
    assert licenses.main(["--build", str(build), "--platform", "x", "--out", str(tmp_path / "out.txt")]) == 1
    assert "licences: the bundled distribution psutil" in capsys.readouterr().err
    assert not (tmp_path / "out.txt").exists()


def test_an_unknown_native_library_fails(tmp_path):
    stray = tmp_path / "elsewhere" / "libmystery.so.1"
    stray.parent.mkdir()
    stray.write_bytes(b"\x7fELF")
    build = write_tocs(tmp_path / "build", binaries=[("libmystery.so.1", stray, "BINARY")])
    with pytest.raises(licenses.MissingLicence, match="without a licence text"):
        licenses.collect([build])


def test_a_build_without_tables_of_contents_fails(tmp_path):
    with pytest.raises(licenses.MissingLicence, match="not found"):
        licenses.collect([tmp_path])
    with pytest.raises(licenses.MissingLicence, match="packaging/licenses/nope.txt"):
        licenses.text_of("nope.txt")


def test_every_licence_text_the_tables_name_is_here():
    named = {t for item in licenses.LINKED for t in item.texts} | {t for lib in licenses.NATIVE for t in lib.texts}
    named.add("cpython-incorporated.txt")
    assert named == {p.name for p in licenses.TEXTS.iterdir()}  # nothing missing, nothing unused


def test_licence_files_without_a_license_file_header():
    class Fake:
        metadata = Meta(Name="fake")
        files = ["fake-1.0.dist-info/METADATA", "fake-1.0.dist-info/COPYING", "fake/__init__.py"]

        def read_text(self, name):
            return {"COPYING": "the text"}.get(name)

    assert licenses.licence_texts(Fake()) == [("COPYING", "the text")]


def test_the_licence_summary():
    class Classified(dict):
        def get_all(self, key):
            return ["License :: OSI Approved :: MIT License"] if key == "Classifier" else None

    class Fake:
        metadata = Classified(Name="fake")

    assert licenses.licence_summary(Fake()) == "MIT License"
    Fake.metadata = Classified(Name="fake", License="x " * 100)
    assert licenses.licence_summary(Fake()).endswith("...") and len(licenses.licence_summary(Fake())) <= 120


def test_python_components_follow_what_was_built_in_or_bundled(monkeypatch):
    found = by_name(licenses.python_components({"_lzma"}, (), windows=True))
    assert "XZ Utils (liblzma)" in found and "libuuid (util-linux)" not in found and "bzip2" not in found
    found = by_name(licenses.python_components(set(), ("_uuid", "readline"), windows=False))
    assert "libuuid (util-linux)" in found and found["libedit"].version.startswith("as built into Python")
    found = by_name(licenses.python_components({"_zstd", "_blake2"}, (), windows=False))  # new in Python 3.14
    zstd = found["Zstandard (libzstd)"]
    assert zstd.version[0].isdigit() and "Meta Platforms" in zstd.texts[0][1]
    assert "HACL*" in found and "linked into Python (_blake2)" in found["HACL*"].bundled

    def broken():
        raise ImportError("no such module")

    item = licenses.Linked("Thing", ("_thing",), "MIT", ("hacl.txt",), "https://example.org", broken)
    monkeypatch.setattr(licenses, "LINKED", (item,))
    assert by_name(licenses.python_components({"_thing"}, (), False))["Thing"].version.startswith("as built")


def test_python_needs_its_licence(monkeypatch, tmp_path):
    monkeypatch.setattr(licenses.sysconfig, "get_paths", lambda: {"stdlib": str(tmp_path)})
    monkeypatch.setattr(licenses.sys, "base_prefix", str(tmp_path))
    with pytest.raises(licenses.MissingLicence, match="LICENSE.txt"):
        licenses.python_licence()


def test_render_and_main(tmp_path):
    c = licenses.Component(
        "Thing", "1.0", "MIT", "https://example.org", [("LICENSE", "same")], {f"m{i}" for i in range(9)}
    )
    d = licenses.Component("Other", "2.0", "MIT", "https://example.org", [("COPYING", "same")])
    text = licenses.render([c, d], "linux-x86_64", "System Monitor Plugin", "1.2.3")
    assert text.startswith("Third-party licences of the System Monitor Plugin 1.2.3 binaries for linux-x86_64")
    assert "and 1 more" in text and "(the same text as given for Thing (LICENSE) above)" in text
    out = tmp_path / "dist" / "THIRD_PARTY_LICENSES-test.txt"
    build = plugin_like_build(tmp_path)
    assert licenses.main(["--build", str(build), "--platform", sys.platform, "--out", str(out)]) == 0
    written = out.read_text(encoding="utf-8")
    assert f"binaries for {sys.platform}" in written and "pillow" in written and "psutil" in written
    assert ("pynvml.py (licence header)" in written) == (PYNVML is not None)


def test_the_project_name_comes_from_the_readme(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.2.3"\n', encoding="utf-8")
    assert licenses.project_info(tmp_path) == (licenses.DEFAULT_TITLE, "1.2.3")  # no README yet
    (tmp_path / "README.md").write_text("# A Title\n\ntext\n", encoding="utf-8")
    assert licenses.project_info(tmp_path) == ("A Title", "1.2.3")
    (tmp_path / "README.md").write_text("no title\n", encoding="utf-8")
    assert licenses.project_info(tmp_path)[0] == licenses.DEFAULT_TITLE
    assert licenses.project_info()[1] == licenses.project_info(ROOT)[1]


# --- builds of other systems: Windows- and macOS-style tables of contents ------------------------------------


def owned(monkeypatch, files: dict[Path, str]) -> None:
    """Let files that do not exist here (Windows / macOS builds of the wheels) belong to installed distributions."""
    real = licenses.owners()
    fake = {**real, **{licenses.norm(path): metadata.distribution(dist) for path, dist in files.items()}}
    monkeypatch.setattr(licenses, "owners", lambda: fake)


def windows_entries():
    pyd = PIL_DIR / "_imaging.cp314-win_amd64.pyd"
    psutil_pyd = PSUTIL_DIR / "_psutil_windows.pyd"
    return (
        {pyd: "pillow", psutil_pyd: "psutil"},
        [
            ("python314.dll", BASE / "python314.dll", "BINARY"),
            ("VCRUNTIME140.dll", BASE / "vcruntime140.dll", "BINARY"),
            ("libcrypto-3-x64.dll", BASE / "DLLs" / "libcrypto-3-x64.dll", "BINARY"),
            ("libffi-8.dll", BASE / "DLLs" / "libffi-8.dll", "BINARY"),
            ("_ssl.pyd", BASE / "DLLs" / "_ssl.pyd", "EXTENSION"),
            ("_lzma.pyd", BASE / "DLLs" / "_lzma.pyd", "EXTENSION"),
            ("_bz2.pyd", BASE / "DLLs" / "_bz2.pyd", "EXTENSION"),
            ("_uuid.pyd", BASE / "DLLs" / "_uuid.pyd", "EXTENSION"),
            ("PIL\\_imaging.cp314-win_amd64.pyd", pyd, "EXTENSION"),
            ("psutil\\_psutil_windows.pyd", psutil_pyd, "EXTENSION"),
        ],
    )


@needs_nvml
def test_a_windows_build(tmp_path, monkeypatch):
    files, binaries = windows_entries()
    owned(monkeypatch, files)
    modules = [("json", Path(json.__file__)), ("pynvml", PYNVML)]
    build = write_tocs(tmp_path / "build", modules=modules, binaries=binaries)
    found = by_name(licenses.collect([build], windows=True, builtins=("_sha2", "zlib")))
    assert {"Python", "XZ Utils (liblzma)", "bzip2", "HACL*", "pillow", "psutil", "nvidia-ml-py"} <= set(found)
    assert "libuuid (util-linux)" not in found  # Windows' _uuid uses the system's RPC library
    assert "PIL\\_imaging.cp314-win_amd64.pyd" in found["pillow"].bundled
    assert "psutil\\_psutil_windows.pyd" in found["psutil"].bundled


def test_a_windows_build_reports_every_library_without_a_licence(tmp_path, monkeypatch):
    files, binaries = windows_entries()
    owned(monkeypatch, files)
    jdk = tmp_path / "jdk" / "bin"
    binaries += [
        ("api-ms-win-core-console-l1-1-0.dll", jdk / "api-ms-win-core-console-l1-1-0.dll", "BINARY"),
        ("ucrtbase.dll", jdk / "ucrtbase.dll", "BINARY"),
        ("_tkinter.pyd", BASE / "DLLs" / "_tkinter.pyd", "EXTENSION"),
        ("tk86t.dll", BASE / "DLLs" / "tk86t.dll", "BINARY"),
        ("msvcp140.dll", tmp_path / "System32" / "msvcp140.dll", "BINARY"),
    ]
    build = write_tocs(tmp_path / "build", binaries=binaries)
    with pytest.raises(licenses.MissingLicence) as e:
        licenses.collect([build], windows=True)
    lines = str(e.value).splitlines()
    assert len(lines) == 5
    assert sum("Universal C run-time" in line for line in lines) == 2
    assert any("_tkinter extension" in line for line in lines) and any("tk86t.dll" in line for line in lines)
    assert any("msvcp140.dll" in line and "without a licence text" in line for line in lines)


def test_a_vc_runtime_from_outside_python_is_the_microsoft_runtime(tmp_path):
    dll = tmp_path / "System32" / "VCRUNTIME140.dll"
    dll.parent.mkdir()
    info = (0xFEEF04BD).to_bytes(4, "little") + (0x10000).to_bytes(4, "little")
    info += ((14 << 16) | 38).to_bytes(4, "little") + ((33135 << 16) | 0).to_bytes(4, "little")
    dll.write_bytes(b"MZ" + b"\0" * 100 + info + b"\0" * 40)
    component = licenses.native_component(dll)
    assert component.name == "Microsoft Visual C++ run-time" and component.version == "14.38.33135.0"
    assert "Microsoft Distributable Code" in component.texts[0][1]
    (tmp_path / "vcruntime140_1.dll").write_bytes(b"not a PE file")
    assert licenses.native_component(tmp_path / "vcruntime140_1.dll").version == "not recorded in the library"


def test_a_macos_build(tmp_path, monkeypatch):
    jpeg = PIL_DIR / ".dylibs" / "libjpeg.62.4.0.dylib"
    so = PSUTIL_DIR / "_psutil_osx.abi3.so"
    owned(monkeypatch, {jpeg: "pillow", so: "psutil"})
    binaries = [
        ("libpython3.14.dylib", BASE / "lib" / "libpython3.14.dylib", "BINARY"),
        ("PIL/.dylibs/libjpeg.62.4.0.dylib", jpeg, "BINARY"),  # covered by Pillow's licence file
        ("psutil/_psutil_osx.abi3.so", so, "EXTENSION"),
    ]
    found = by_name(licenses.collect([write_tocs(tmp_path / "build", binaries=binaries)], windows=False))
    assert "PIL/.dylibs/libjpeg.62.4.0.dylib" in found["pillow"].bundled and "psutil" in found
    assert "nvidia-ml-py" not in found  # not installed on macOS, so not bundled there


def test_a_macos_build_reports_libraries_without_a_licence(tmp_path, monkeypatch):
    vendored = PSUTIL_DIR / ".dylibs" / "libfoo.1.dylib"
    owned(monkeypatch, {vendored: "psutil"})
    binaries = [
        ("psutil/.dylibs/libfoo.1.dylib", vendored, "BINARY"),  # vendored by a wheel whose licence does not cover it
        ("libssl.3.dylib", tmp_path / "usr" / "local" / "lib" / "libssl.3.dylib", "BINARY"),
        ("_dbm.cpython-314-darwin.so", BASE / "lib" / "python3.14" / "lib-dynload" / "_dbm.so", "EXTENSION"),
    ]
    with pytest.raises(licenses.MissingLicence) as e:
        licenses.collect([write_tocs(tmp_path / "build", binaries=binaries)], windows=False)
    text = str(e.value)
    assert "libfoo.1.dylib" in text and "libssl.3.dylib" in text and "_dbm extension" in text


def test_an_unowned_file_in_the_repository_is_not_skipped(tmp_path):
    stray = ROOT / ".venv" / "lib" / "unowned-library.so"
    build = write_tocs(tmp_path / "build", binaries=[("unowned-library.so", stray, "BINARY")])
    with pytest.raises(licenses.MissingLicence, match="unowned-library.so"):
        licenses.collect([build])


def test_files_of_the_python_installation():
    stdlib = licenses.norm(licenses.sysconfig.get_paths()["stdlib"])
    part = licenses.python_part
    assert part("json.py", "PYMODULE", stdlib, stdlib) == (None, None)
    assert part("x.txt", "DATA", licenses.norm(Path(stdlib) / "email" / "x.txt"), stdlib) == (None, None)
    assert part("tk.tcl", "DATA", licenses.norm(Path(stdlib) / "tkinter" / "tk.tcl"), stdlib)[0]
    assert part("x.dat", "DATA", licenses.norm(BASE / "share" / "x.dat"), stdlib)[0]
    assert part("Info.plist", "DATA", licenses.norm(BASE / "Resources" / "Info.plist"), stdlib) == (None, None)
    assert "_crypt extension links code" in part("_crypt.so", "EXTENSION", "", stdlib)[0]
    assert part("_bisect.cpython-314-x86_64-linux-gnu.so", "EXTENSION", "", stdlib) == (None, "_bisect")
    assert part("libpython3.14.so.1.0", "BINARY", "", stdlib) == (None, None)
    assert part("libsqlite3.so.0", "BINARY", "", stdlib) == (None, "_sqlite3")
    assert part("libtcl9.0.so", "BINARY", "", stdlib)[0]


def test_main_prints_every_problem(tmp_path, capsys):
    build = write_tocs(
        tmp_path / "build",
        binaries=[
            ("libone.so", tmp_path / "x" / "libone.so", "BINARY"),
            ("libtwo.so", tmp_path / "x" / "libtwo.so", "BINARY"),
        ],
    )
    assert licenses.main(["--build", str(build), "--platform", "x", "--out", str(tmp_path / "out.txt")]) == 1
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 2 and all(line.startswith("licences: ") for line in err)


def test_a_file_a_package_wrote_into_its_own_folder_belongs_to_it(tmp_path):
    """A module a package writes into its own folder at run time is not in its RECORD, but it is the package's."""
    generated = PIL_DIR / "gen" / "__init__.py"
    stray = PIL_DIR.parent / "stray_module.py"  # site-packages itself: nobody's
    build = write_tocs(tmp_path / "build", modules=[("PIL.gen", generated)])
    assert "PIL.gen" in by_name(licenses.collect([build]))["pillow"].bundled
    build = write_tocs(tmp_path / "build2", modules=[("stray_module", stray)])
    with pytest.raises(licenses.MissingLicence, match="no installed distribution owns"):
        licenses.collect([build])


def test_the_package_folder_rule_is_only_for_python_modules_of_one_distribution(tmp_path, monkeypatch):
    """A native library a package folder holds outside its RECORD is nobody's; so is a module in a shared folder."""
    copy = Path(websocket.__file__).parent / "libopenssl-copy.so.3"
    build = write_tocs(tmp_path / "build", binaries=[("websocket/libopenssl-copy.so.3", copy, "BINARY")])
    with pytest.raises(licenses.MissingLicence, match="libopenssl-copy.so.3"):
        licenses.collect([build])
    shared = licenses.norm(PIL_DIR)
    real = licenses.package_dirs()
    monkeypatch.setattr(
        licenses, "package_dirs", lambda: {**real, shared: real[shared] + [metadata.distribution("psutil")]}
    )
    build = write_tocs(tmp_path / "build2", modules=[("PIL.generated", PIL_DIR / "generated.py")])
    with pytest.raises(licenses.MissingLicence, match="no installed distribution owns"):
        licenses.collect([build])


def test_the_framework_info_plist_on_a_case_folded_path():
    """Windows folds the case of paths (os.path.normcase): the framework's Info.plist is still known."""
    stdlib = licenses.norm(licenses.sysconfig.get_paths()["stdlib"])
    folded = str(BASE / "Resources" / "Info.plist").lower()
    assert licenses.python_part("info.plist", "DATA", folded, stdlib) == (None, None)


def test_standard_modules_that_link_code_without_a_text_here_are_refused(tmp_path):
    dynload = BASE / "lib" / "python3.14" / "lib-dynload"
    names = (
        "_tkinter",
        "_dbm",
        "_gdbm",
        "_crypt",
        "nis",
        "_testcapi",
        "_ctypes_test",
        "xxlimited_35",
        "_xxsubinterpreters",
    )
    binaries = [(f"{m}.so", dynload / f"{m}.cpython-314-x86_64-linux-gnu.so", "EXTENSION") for m in names]
    with pytest.raises(licenses.MissingLicence) as e:
        licenses.collect([write_tocs(tmp_path / "build", binaries=binaries)], windows=False)
    assert len(str(e.value).splitlines()) == len(names)


def test_readline_on_gnu_readline_is_refused():
    stdlib = licenses.norm(licenses.sysconfig.get_paths()["stdlib"])
    assert "GNU readline" in licenses.python_part("readline.so", "EXTENSION", "", stdlib, libedit=False)[0]
    assert licenses.python_part("readline.so", "EXTENSION", "", stdlib, libedit=True) == (None, "readline")
    assert isinstance(licenses.readline_is_libedit(), bool)


# --- the real file lists of CI's interpreters ------------------------------------------------------------------

DATA = Path(__file__).parent / "data"
CPYTHON_3_14_11_BUILTINS = (  # sys.builtin_module_names of uv's CPython 3.14.11 (Linux)
    "_abc _ast _asyncio _codecs _collections _contextvars _datetime _functools _hashlib _imp _io _locale _opcode "
    "_operator _signal _sre _ssl _stat _string _suggestions _symtable _sysconfig _thread _tokenize _tracemalloc "
    "_types _typing _warnings _weakref atexit builtins errno faulthandler gc itertools marshal posix pwd sys time"
).split()
CPYTHON_3_14_11_WINDOWS_BUILTINS = (  # CPython 3.14's PC/config.c: what uv's Windows build has built in
    "_abc _ast _bisect _blake2 _codecs _codecs_cn _codecs_hk _codecs_iso2022 _codecs_jp _codecs_kr _codecs_tw "
    "_collections _contextvars _csv _datetime _functools _heapq _hmac _imp _interpchannels _interpqueues "
    "_interpreters _io _json _locale _lsprof _md5 _multibytecodec _opcode _operator _pickle _random _sha1 _sha2 "
    "_sha3 _signal _sre _stat _statistics _string _struct _suggestions _symtable _sysconfig _thread _tokenize "
    "_tracemalloc _types _typing _warnings _weakref _winapi array atexit binascii builtins cmath errno "
    "faulthandler gc itertools marshal math mmap msvcrt nt sys time winreg xxsubtype zlib"
).split()
# what the licence files list for Python (and the bootloader every build has)
PYTHON_PARTS = {
    "Python",
    "HACL*",
    "XZ Utils (liblzma)",
    "Zstandard (libzstd)",
    "bzip2",
    "PyInstaller bootloader and run-time",
}


def real_build(tmp_path: Path, listing: str) -> Path:
    """A build whose Python files are the real list of an interpreter, laid onto this interpreter's installation."""
    binaries = []
    for line in (DATA / listing).read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            kind, relative = line.split("\t")
            binaries.append((relative.rsplit("/", 1)[-1], BASE / relative, kind))
    return write_tocs(tmp_path / "build", modules=[("json", Path(json.__file__))], binaries=binaries)


def test_the_real_linux_command_line_with_uvs_cpython_3_14_11(tmp_path):
    """This project's Linux command line: the standard modules it ships as separate files in lib-dynload are all
    Python's own; `uuid` (DXGI's adapter ids) brings `_uuid`, which links libuuid, and `zipfile` brings `_zstd`, which
    links libzstd."""
    build = real_build(tmp_path, "python-files-linux-cpython-3.14.11.txt")
    found = by_name(licenses.collect([build], windows=False, builtins=CPYTHON_3_14_11_BUILTINS))
    assert set(found) == PYTHON_PARTS | {"libuuid (util-linux)"}
    assert "_md5" in next(iter(found["HACL*"].bundled)) and "SQLite" not in found


def test_the_real_windows_build_of_ci_with_uvs_cpython_3_14_11(tmp_path):
    """CI's Windows interpreter: the Python files of a CI build with it (see the list's header for where from)."""
    build = real_build(tmp_path, "python-files-windows-cpython-3.14.11.txt")
    found = by_name(licenses.collect([build], windows=True, builtins=CPYTHON_3_14_11_WINDOWS_BUILTINS))
    assert set(found) == PYTHON_PARTS
    assert "_md5" in next(iter(found["HACL*"].bundled))  # built in on Windows


def test_the_real_macos_build_of_ci_with_uvs_cpython_3_14_11(tmp_path):
    """CI's macOS interpreter: the Python files of a CI build with it (see the list's header for where from)."""
    build = real_build(tmp_path, "python-files-macos-cpython-3.14.11.txt")
    found = by_name(licenses.collect([build], windows=False, builtins=("_abc", "posix", "sys")))
    assert set(found) == PYTHON_PARTS | {"libuuid (util-linux)"}
