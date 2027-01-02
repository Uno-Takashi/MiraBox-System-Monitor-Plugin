"""Write THIRD_PARTY_LICENSES.txt: the full licence texts of everything a PyInstaller build bundles.

    uv run python scripts/licenses.py --platform windows-x86_64 --build build/main --build build/cli \\
        --out dist/THIRD_PARTY_LICENSES-windows-x86_64.txt

Run it with the interpreter that built the binaries, after PyInstaller. What the binaries contain comes from
PyInstaller's tables of contents (`PYZ-00.toc`, `PKG-00.toc` in each build folder), and every file there is traced
to where it came from:

- the Python installation: Python's own LICENSE.txt (from the build interpreter), CPython's licences for the software
  it incorporates (packaging/licenses/cpython-incorporated.txt: OpenSSL, expat, libffi, zlib, libmpdec, ...), and the
  libraries this Python build links in that CPython does not list (bzip2, XZ, Zstandard, SQLite, HACL*, libuuid,
  ncurses, libedit; from packaging/licenses, versions from the interpreter where it reports them);
- an installed distribution (psutil, nvidia-ml-py, Pillow, websocket-client, PyInstaller's run-time modules): the
  licence files in its installed metadata (`License-File`, `*.dist-info/licenses`). Pillow's covers the libraries its
  wheels bundle. nvidia-ml-py's wheel has no licence file: its licence is the header of its only module, pynvml.py,
  which is copied from the installed file;
- a native library PyInstaller collects from elsewhere (the Visual C++ run-time when it is not the Python
  installation's): the texts in packaging/licenses and the exact version read from the library itself;
- this project: its own LICENSE, already in every archive.

The PyInstaller bootloader is always listed (COPYING.txt of the installed PyInstaller). Fails (exit 1) when anything
bundled has no licence text. packaging/licenses holds only texts the build environment does not ship: uv's Python
builds carry no licences for the libraries linked into them.

Nothing these binaries bundle carries a source obligation (no LGPL or GPL library is linked in; the PyInstaller
bootloader's GPL comes with an exception for the programs it runs), so no source packages are attached to the
releases. A new native library fails the run until it has a text here, and that is the moment to check it.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib
import importlib.metadata as metadata
import os
import platform
import re
import sys
import sysconfig
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXTS = ROOT / "packaging" / "licenses"
TOCS = ("PYZ-00.toc", "PKG-00.toc")
KINDS = {"PYMODULE", "PYSOURCE", "EXTENSION", "BINARY", "DATA"}
VENDORED_COVERED = {"pillow"}  # distributions whose licence file covers the libraries their wheels vendor
# Distributions whose wheel has no licence file, but whose module carries the licence in its header comment:
# name -> (the module file, the licence it states).
HEADER_LICENSED = {"nvidia-ml-py": ("pynvml.py", "BSD-3-Clause")}
LICENCE_FILE = re.compile(r"^(licen[cs]e|copying|notice|authors)", re.IGNORECASE)
RULE = "=" * 100


class MissingLicence(Exception):
    """Something bundled has no licence text."""


@dataclass
class Component:
    name: str
    version: str
    licence: str
    source: str
    texts: list[tuple[str, str]] = field(default_factory=list)  # (title, full text)
    bundled: set[str] = field(default_factory=set)  # what of it is in the binaries


def norm(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(path))


def text_of(name: str) -> str:
    path = TEXTS / name
    if not path.is_file():
        raise MissingLicence(f"packaging/licenses/{name} is missing")
    return path.read_text(encoding="utf-8")


# --- what was bundled ----------------------------------------------------------------------------------------


def toc_entries(build_dirs: Iterable[Path]) -> list[tuple[str, str, str]]:
    """Every (name, source path, kind) of the PyInstaller tables of contents in `build_dirs`."""
    found: set[tuple[str, str, str]] = set()
    for build in build_dirs:
        for toc in TOCS:
            path = Path(build) / toc
            if not path.is_file():
                raise MissingLicence(f"{path} not found: build the binary first")
            stack = [ast.literal_eval(path.read_text(encoding="utf-8"))]
            while stack:
                item = stack.pop()
                if isinstance(item, (list, tuple)):
                    if len(item) == 3 and all(isinstance(x, str) for x in item) and item[2] in KINDS:
                        if item[1]:
                            found.add((item[0], item[1], item[2]))
                    else:
                        stack.extend(item)
    return sorted(found)


def owners() -> dict[str, metadata.Distribution]:
    """Every file of every installed distribution, by its normalised path."""
    files: dict[str, metadata.Distribution] = {}
    for dist in metadata.distributions():
        for f in dist.files or []:
            files[norm(dist.locate_file(f))] = dist
    return files


def package_dirs() -> dict[str, list[metadata.Distribution]]:
    """The package folders of the installed distributions (site-packages/<package>) and who claims each."""
    dirs: dict[str, list[metadata.Distribution]] = {}
    for dist in metadata.distributions():
        tops = {Path(str(f)).parts[0] for f in dist.files or [] if len(Path(str(f)).parts) > 1}
        for top in tops:
            if not top.endswith((".dist-info", ".data")) and top != "..":
                dirs.setdefault(norm(dist.locate_file(top)), []).append(dist)
    return dirs


def owner_of(
    path: str, kind: str, owner: dict[str, metadata.Distribution], dirs: dict[str, list[metadata.Distribution]]
) -> metadata.Distribution | None:
    """The distribution a bundled file belongs to: by RECORD; else, for a Python module only, by the package folder
    it is in when exactly one distribution claims that folder (a file a package writes into its own folder at run
    time is not in its RECORD). A native library outside every RECORD never belongs to a distribution."""
    if path in owner:
        return owner[path]
    if kind not in ("PYMODULE", "PYSOURCE"):
        return None
    parent = os.path.dirname(path)
    while parent and parent != os.path.dirname(parent):
        if parent in dirs:
            claimants = dirs[parent]
            return claimants[0] if len(claimants) == 1 else None
        parent = os.path.dirname(parent)
    return None


def is_vendored(path: Path) -> bool:
    """A native library a wheel carries next to its package (auditwheel / delvewheel `*.libs`, delocate `.dylibs`)."""
    return path.parent.name.endswith(".libs") or path.parent.name == ".dylibs"


# --- distributions -------------------------------------------------------------------------------------------


def header_licence(dist: metadata.Distribution, file: str) -> list[tuple[str, str]]:
    """The licence in the leading comment block of one of the distribution's files ([] when it states none)."""
    path = Path(dist.locate_file(file))
    if not path.is_file():
        return []
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("#"):
            break
        body = line[1:].removeprefix(" ")
        if body.strip("#").strip() or lines:  # leave out the "#####" rules
            lines.append("" if not body.strip("#").strip() else body.rstrip())
    text = "\n".join(lines).strip()
    if "Copyright" not in text or "Redistribution and use" not in text:
        return []
    return [(f"{file} (licence header)", text + "\n")]


def licence_texts(dist: metadata.Distribution) -> list[tuple[str, str]]:
    """The licence files of an installed distribution (License-File, else the licence-like files of its metadata,
    else the header of the module named in HEADER_LICENSED)."""
    texts = []
    for name in dist.metadata.get_all("License-File") or []:
        for candidate in (f"licenses/{name}", name):
            text = dist.read_text(candidate)
            if text:
                texts.append((name, text))
                break
    if not texts:
        for f in dist.files or []:
            if ".dist-info" in str(f) and LICENCE_FILE.match(Path(str(f)).name):
                text = dist.read_text(str(Path(*Path(str(f)).parts[1:])))
                if text:
                    texts.append((Path(str(f)).name, text))
    header = HEADER_LICENSED.get((dist.metadata["Name"] or "").lower())
    if not texts and header:
        texts = header_licence(dist, header[0])
    return texts


def licence_summary(dist: metadata.Distribution) -> str:
    md = dist.metadata
    header = HEADER_LICENSED.get((md["Name"] or "").lower())
    if header:
        return f"{header[1]} (stated in {header[0]})"
    summary = md.get("License-Expression") or (md.get("License") or "").strip().splitlines()[:1]
    if isinstance(summary, list):
        summary = summary[0] if summary else ""
    classifiers = [c.split(" :: ")[-1] for c in md.get_all("Classifier") or [] if c.startswith("License ::")]
    summary = summary or ", ".join(classifiers) or "see the texts below"
    return summary if len(summary) <= 120 else summary[:117].rsplit(" ", 1)[0] + "..."


def distribution_component(dist: metadata.Distribution) -> Component:
    name = dist.metadata["Name"]
    texts = licence_texts(dist)
    if not texts:
        raise MissingLicence(f"the bundled distribution {name} {dist.version} has no licence file")
    wheel = [line.split(": ", 1)[1] for line in (dist.read_text("WHEEL") or "").splitlines() if line.startswith("Tag:")]
    source = f"https://pypi.org/project/{name}/{dist.version}/" + (f" (wheel {', '.join(wheel)})" if wheel else "")
    return Component(name, dist.version, licence_summary(dist), source, texts)


# --- Python --------------------------------------------------------------------------------------------------


def python_licence() -> tuple[str, str]:
    for path in (Path(sysconfig.get_paths()["stdlib"]) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE.txt"):
        if path.is_file():
            return "LICENSE.txt of the Python installation", path.read_text(encoding="utf-8")
    raise MissingLicence("the build interpreter has no LICENSE.txt")


def _attr(module: str, name: str) -> Callable[[], str]:
    def read() -> str:
        value = getattr(importlib.import_module(module), name)
        return ".".join(str(v) for v in value[:3]) if isinstance(value, tuple) else str(value)

    return read


def incorporated_versions() -> list[str]:
    """The versions of the libraries CPython incorporates, as this interpreter reports them."""
    found = []
    for label, module, attr in (
        ("OpenSSL", "ssl", "OPENSSL_VERSION"),
        ("zlib", "zlib", "ZLIB_RUNTIME_VERSION"),
        ("expat", "pyexpat", "EXPAT_VERSION"),
        ("libmpdec", "_decimal", "__libmpdec_version__"),
    ):
        try:
            found.append(f"{label}: {_attr(module, attr)()}")
        except ImportError, AttributeError:
            continue
    return found


@dataclass(frozen=True)
class Linked:
    """A library a Python build links in that CPython's own licence list does not cover."""

    name: str
    modules: tuple[str, ...]  # present when one of these modules is built in or bundled as an extension
    licence: str
    texts: tuple[str, ...]
    source: str
    version: Callable[[], str] | None = None
    posix_only: bool = False  # on Windows the module uses a system library instead


LINKED = (
    Linked("bzip2", ("_bz2",), "bzip2-1.0.6", ("bzip2.txt",), "https://sourceware.org/bzip2/"),
    Linked("XZ Utils (liblzma)", ("_lzma",), "0BSD", ("xz.txt",), "https://tukaani.org/xz/"),
    Linked(
        "SQLite",
        ("_sqlite3",),
        "blessing (public domain)",
        ("sqlite.txt",),
        "https://sqlite.org/",
        _attr("sqlite3", "sqlite_version"),
    ),
    Linked(
        "Zstandard (libzstd)",
        ("_zstd",),
        "BSD-3-Clause",
        ("zstd.txt",),
        "https://github.com/facebook/zstd",
        _attr("_zstd", "zstd_version"),
    ),
    Linked(
        "HACL*",
        ("_md5", "_sha1", "_sha2", "_sha3", "_blake2", "_hmac"),
        "MIT",
        ("hacl.txt",),
        "https://github.com/hacl-star/hacl-star",
    ),
    Linked(
        "libuuid (util-linux)",
        ("_uuid",),
        "BSD-3-Clause",
        ("libuuid.txt",),
        "https://github.com/util-linux/util-linux",
        posix_only=True,
    ),
    Linked(
        "ncurses",
        ("_curses", "_curses_panel"),
        "X11-style (MIT)",
        ("ncurses.txt",),
        "https://invisible-island.net/ncurses/",
        _attr("_curses", "ncurses_version"),
    ),
    Linked(
        "libedit",
        ("readline",),
        "BSD-3-Clause",
        ("libedit.txt",),
        "https://thrysoee.dk/editline/",
        _attr("readline", "_READLINE_LIBRARY_VERSION"),
    ),
)


def linked_present(item: Linked, extensions: set[str], builtins: Iterable[str], windows: bool) -> bool:
    if item.posix_only and windows:
        return False
    return any(m in builtins or m in extensions for m in item.modules)


def python_components(extensions: set[str], builtins: Iterable[str], windows: bool) -> list[Component]:
    version = platform.python_version()
    python = Component(
        "Python",
        version,
        "PSF-2.0 (and the licences of the software it incorporates)",
        f"https://www.python.org/downloads/release/python-{version.replace('.', '')}/",
        [python_licence(), ("Software incorporated in CPython", text_of("cpython-incorporated.txt"))],
        {f"incorporated, as built: {v}" for v in incorporated_versions()},
    )
    components = [python]
    for item in LINKED:
        if linked_present(item, extensions, builtins, windows):
            try:
                version = item.version() if item.version else ""
            except ImportError, AttributeError:
                version = ""
            built = f"as built into Python {platform.python_version()}"
            if version and not re.search(r"\d", version):  # "EditLine wrapper": a name, not a version
                version = f"{built} ({version})"
            components.append(
                Component(
                    item.name,
                    version or built,
                    item.licence,
                    item.source,
                    [(t, text_of(t)) for t in item.texts],
                    {f"linked into Python ({', '.join(m for m in item.modules if m in extensions or m in builtins)})"},
                )
            )
    return components


# --- native libraries ----------------------------------------------------------------------------------------


def pe_version(path: Path) -> str:
    """The file version of a Windows PE file (its VS_FIXEDFILEINFO), or ""."""
    data = path.read_bytes()
    at = data.find(b"\xbd\x04\xef\xfe")
    if at < 0 or len(data) < at + 16:
        return ""
    ms, ls = int.from_bytes(data[at + 8 : at + 12], "little"), int.from_bytes(data[at + 12 : at + 16], "little")
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"


@dataclass(frozen=True)
class Native:
    prefix: str  # the file name starts with this
    name: str
    licence: str
    texts: tuple[str, ...]
    version: Callable[[Path], str]
    source: Callable[[str], str]  # where it comes from, given the version


NATIVE = (
    # Windows: the Visual C++ run-time, when PyInstaller takes it from elsewhere than the Python installation
    Native(
        "vcruntime140",
        "Microsoft Visual C++ run-time",
        "Microsoft Distributable Code (Visual C++ Redistributable)",
        ("msvc-runtime.txt",),
        pe_version,
        lambda v: "https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist",
    ),
)
# The Universal C run-time ships with Windows 10 and later: the specs leave its forwarders out of the binaries.
UCRT = re.compile(r"^(api-ms-win-.*|ucrtbase)\.dll$", re.IGNORECASE)


def native_component(path: Path) -> Component:
    if UCRT.match(path.name):
        raise MissingLicence(
            f"{path}: the Universal C run-time ships with Windows 10 and later; leave it out of the build "
            "(main.spec and cli.spec drop api-ms-win-*.dll and ucrtbase.dll)"
        )
    for lib in NATIVE:
        if path.name.lower().startswith(lib.prefix.lower()):
            try:
                version = lib.version(path)
            except OSError:
                version = ""
            return Component(
                lib.name,
                version or "not recorded in the library",
                lib.licence,
                lib.source(version),
                [(t, text_of(t)) for t in lib.texts],
            )
    raise MissingLicence(f"{path}: a bundled native library without a licence text in packaging/licenses")


# --- the Python installation -------------------------------------------------------------------------------------

# Standard extension modules that link code none of the texts here covers, or that are not part of a release build.
DENIED_EXTENSIONS = frozenset(
    {"_tkinter", "_dbm", "_gdbm", "_crypt", "nis", "_ctypes_test", "_xxtestfuzz", "xxsubtype", "xxlimited"}
)


def readline_is_libedit() -> bool:
    """Whether this interpreter's readline module is built on libedit (BSD), not GNU readline (GPL)."""
    try:
        return "editline" in importlib.import_module("readline")._READLINE_LIBRARY_VERSION.lower()
    except ImportError, AttributeError:
        return False


# Libraries of the Python installation, by file name, and the module whose licence entry (LINKED) they need ("" for
# the interpreter itself, the Visual C++ run-time whose terms are in the Windows build's LICENSE.txt, and CPython's
# incorporated software: OpenSSL, libffi, expat, zlib, libmpdec).
PYTHON_LIBRARIES = tuple(
    (re.compile(pattern), module)
    for pattern, module in (
        (r"python3\d*\.dll", ""),
        (r"Python", ""),  # the python.org framework build's library (Python.framework/Versions/3.x/Python)
        (r"libpython3(\.\d+)?\.(so(\.[\d.]+)?|dylib)", ""),
        (r"(?i:vcruntime140(_1)?\.dll)", ""),
        (r"(?i:lib(crypto|ssl)-3[\w-]*\.dll)", ""),
        (r"lib(crypto|ssl)\.(3\.dylib|so\.3)", ""),
        (r"(?i:libffi-\d+\.dll)|libffi(\.\d+)*\.(dylib|so(\.[\d.]+)?)", ""),
        (r"libexpat(\.\d+)*\.(dylib|so(\.[\d.]+)?)", ""),
        (r"libz(\.\d+)*\.(dylib|so(\.[\d.]+)?)", ""),
        (r"libmpdec(\.\d+)*\.(dylib|so(\.[\d.]+)?)", ""),
        (r"(?i:sqlite3\.dll)|libsqlite3(\.\d+)*\.(dylib|so(\.[\d.]+)?)", "_sqlite3"),
        (r"liblzma(\.\d+)*\.(dylib|so(\.[\d.]+)?)", "_lzma"),
        (r"libbz2(\.\d+)*\.(dylib|so(\.[\d.]+)?)", "_bz2"),
        (r"lib(ncurses|panel|form|menu)w?(\.\d+)*\.(dylib|so(\.[\d.]+)?)", "_curses"),
        (r"libedit(\.\d+)*\.(dylib|so(\.[\d.]+)?)", "readline"),
        (r"libuuid(\.\d+)*\.(dylib|so(\.[\d.]+)?)", "_uuid"),
    )
)
# The framework build's bundle description (case-insensitive: Windows folds the case of paths).
INFO_PLIST = re.compile(r"(^|[\\/])Resources[\\/]Info\.plist$", re.IGNORECASE)


def python_part(
    file: str, kind: str, path: str, stdlib: str, libedit: bool | None = None
) -> tuple[str | None, str | None]:
    """(why a file of the Python installation is not covered by the texts here or None, the LINKED module it needs)."""
    if kind in ("PYMODULE", "PYSOURCE"):
        return None, None
    if kind == "DATA":
        if within(path, stdlib) and not re.search(r"(^|[\\/])(tcl|tk|tkinter|idlelib)", path[len(stdlib) :]):
            return None, None
        if INFO_PLIST.search(path):
            return None, None
        return "a data file of the Python installation", None
    if kind == "EXTENSION":
        module = file.split(".")[0]
        if module in DENIED_EXTENSIONS or module.startswith(("_test", "xxlimited")):
            return (
                f"Python's {module} extension links code no licence text here covers (exclude it from the build)",
                None,
            )
        if module not in sys.stdlib_module_names:
            return f"{module} is not a standard extension module of this Python (exclude it from the build)", None
        if module == "readline" and not (readline_is_libedit() if libedit is None else libedit):
            return "Python's readline extension is built on GNU readline (GPL): exclude it from the build", None
        return None, module
    for pattern, module in PYTHON_LIBRARIES:
        if pattern.fullmatch(file):
            return None, module or None
    return "a library of the Python installation (exclude it from the build)", None


# --- putting it together -------------------------------------------------------------------------------------


def within(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def collect(
    build_dirs: Iterable[Path], windows: bool | None = None, builtins: Iterable[str] | None = None
) -> list[Component]:
    """Every component the builds bundle. Raises MissingLicence listing everything that has no licence text."""
    build_dirs = list(build_dirs)
    windows = sys.platform == "win32" if windows is None else windows
    entries = toc_entries(build_dirs)
    owner, dirs = owners(), package_dirs()
    base, stdlib = norm(sys.base_prefix), norm(sysconfig.get_paths()["stdlib"])
    own = [norm(ROOT / "src"), norm(ROOT / "main.py"), norm(ROOT / "cli.py")] + [norm(b) for b in build_dirs]
    by_dist: dict[str, Component] = {}
    natives: dict[str, Component] = {}
    extensions: set[str] = set()
    missing: list[str] = []
    for name, source, kind in entries:
        path = norm(source)
        file = name.replace("\\", "/").rsplit("/", 1)[-1]
        dist = owner_of(path, kind, owner, dirs)
        if dist is not None and not (is_vendored(Path(path)) and dist.metadata["Name"].lower() not in VENDORED_COVERED):
            key = dist.metadata["Name"].lower()
            try:
                if key not in by_dist:
                    by_dist[key] = distribution_component(dist)
                by_dist[key].bundled.add(name)
            except MissingLicence as e:
                missing.append(str(e))
        elif dist is None and within(path, base):
            problem, module = python_part(file, kind, path, stdlib)
            if problem:
                missing.append(f"{source}: {problem}")
            elif module:
                extensions.add(module)
        elif dist is None and any(within(path, o) for o in own):
            continue  # this project's own code (LICENSE) and PyInstaller's build products
        elif kind != "BINARY" and kind != "EXTENSION":
            missing.append(f"{source}: a bundled file that no installed distribution owns")
        else:
            try:
                component = native_component(Path(source))
            except MissingLicence as e:
                missing.append(str(e))
            else:
                natives.setdefault(component.name, component).bundled.add(name)
    if missing:
        raise MissingLicence("\n".join(dict.fromkeys(missing)))
    pyinstaller = metadata.distribution("pyinstaller")
    bootloader = distribution_component(pyinstaller)
    bootloader.name, bootloader.bundled = "PyInstaller bootloader and run-time", {"the executable's bootloader"}
    by_dist.pop("pyinstaller", None)
    builtins = sys.builtin_module_names if builtins is None else builtins
    return (
        python_components(extensions, builtins, windows)
        + [bootloader]
        + [by_dist[k] for k in sorted(by_dist)]
        + [natives[k] for k in sorted(natives)]
    )


def render(components: list[Component], platform_name: str, project: str, version: str) -> str:
    lines = [
        f"Third-party licences of the {project} {version} binaries for {platform_name}",
        "",
        "These binaries were built with PyInstaller and contain the following software, unmodified. For each: its",
        "name, exact version, licence, where it comes from, and the full licence texts. This project's own licence",
        "is LICENSE; THIRD_PARTY_NOTICES.md explains the list. You may rebuild the binaries with other versions of",
        "these components from this project's sources (docs/development.md).",
        "",
        "Contents:",
    ]
    lines += [f"  - {c.name} {c.version} ({c.licence})" for c in components]
    seen: dict[str, str] = {}
    for c in components:
        lines += ["", RULE, f"{c.name} {c.version}", f"Licence: {c.licence}", f"Source: {c.source}"]
        if c.bundled:
            shown = sorted(c.bundled)
            lines.append("Bundled: " + ", ".join(shown[:8]) + (f" and {len(shown) - 8} more" if len(shown) > 8 else ""))
        for title, text in c.texts:
            digest = hashlib.sha256(text.strip().encode()).hexdigest()
            lines += ["", f"--- {title} ---", ""]
            if digest in seen:
                lines.append(f"(the same text as given for {seen[digest]} above)")
            else:
                seen[digest] = f"{c.name} ({title})"
                lines.append(text.rstrip())
    return "\n".join(lines) + "\n"


DEFAULT_TITLE = "System Monitor Plugin for MiraBox Stream Dock"


def project_info(root: Path = ROOT) -> tuple[str, str]:
    """The project's name (the README's title, if there is one) and version (pyproject.toml)."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    readme = root / "README.md"
    title = ""
    if readme.is_file():
        first = (readme.read_text(encoding="utf-8").splitlines() or [""])[0]
        title = first.lstrip("# ").strip() if first.startswith("# ") else ""
    return title or DEFAULT_TITLE, project["version"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--build", type=Path, action="append", required=True, help="a PyInstaller build folder")
    ap.add_argument("--platform", required=True, help="e.g. windows-x86_64, macos-arm64, linux-x86_64")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    try:
        components = collect(args.build)
    except MissingLicence as e:
        for line in str(e).splitlines():
            print(f"licences: {line}", file=sys.stderr)
        return 1
    name, version = project_info()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(components, args.platform, name, version), encoding="utf-8")
    print(f"wrote {args.out}: {len(components)} components")
    return 0


if __name__ == "__main__":
    sys.exit(main())
