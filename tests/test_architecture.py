"""The dependency rule of the layers, checked on the source: inner layers never import outer ones.

domain  <-  application  <-  adapters  <-  composition roots (system_monitor/__init__, library, main, adapters/cli)

- domain imports only a few standard modules (pure: no I/O, threads, clocks, devices, pictures or sockets)
- application imports the domain and the standard library (plus threading), never an adapter, psutil, pynvml,
  ctypes, PIL or websocket
- render takes plain view models: it imports neither the domain nor the application
- the source adapters (system, windows, macos, linux, nvidia, lhm, simulator) do not import the Stream Dock,
  render or cli adapters, nor PIL or websocket
- ctypes only in the Windows and macOS bindings, pynvml only in the NVIDIA adapter, urllib only in the
  LibreHardwareMonitor client
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "system_monitor"
DOMAIN_STDLIB = {"__future__", "collections", "dataclasses", "enum", "math", "re", "typing"}
APPLICATION_STDLIB = DOMAIN_STDLIB | {"contextlib", "threading"}
THIRD_PARTY = {"psutil", "pynvml", "PIL", "websocket", "websockets", "ctypes", "urllib", "http", "socket"}
SOURCES = ("system", "windows", "macos", "linux", "nvidia", "lhm", "simulator")


def module_name(path: Path) -> str:
    parts = path.relative_to(PACKAGE.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imports(path: Path) -> set[str]:
    """Absolute names of everything a module imports (relative imports resolved)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    package = module_name(path) if path.name == "__init__.py" else module_name(path).rpartition(".")[0]
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[: len(base) - node.level + 1]
                name = ".".join(base + ([node.module] if node.module else []))
            else:
                name = node.module or ""
            found.add(name)
            found |= {f"{name}.{a.name}" for a in node.names}  # `from . import x` imports the module x
    return found


MODULES = sorted(PACKAGE.rglob("*.py"))


def layer(name: str) -> str:
    parts = name.split(".")
    return parts[1] if len(parts) > 1 else "root"


def adapter(name: str) -> str:
    parts = name.split(".")
    return parts[2] if len(parts) > 2 and parts[1] == "adapters" else ""


def top(name: str) -> str:
    return name.split(".")[0]


def test_every_module_is_seen():
    names = {module_name(p) for p in MODULES}
    assert {"system_monitor.domain.metrics", "system_monitor.application.monitor", "system_monitor.main"} <= names
    assert {"system_monitor.adapters.windows.pdh", "system_monitor.adapters.macos.smc"} <= names


@pytest.mark.parametrize("path", MODULES, ids=lambda p: module_name(p))
def test_dependency_rule(path):
    name = module_name(path)
    used = imports(path)
    ours = {u for u in used if top(u) == "system_monitor"}
    others = {top(u) for u in used if top(u) != "system_monitor"}
    if layer(name) == "domain":
        assert all(layer(u) == "domain" for u in ours), ours
        assert others <= DOMAIN_STDLIB, others - DOMAIN_STDLIB
    elif layer(name) == "application":
        assert all(layer(u) in ("domain", "application") for u in ours), ours
        assert others <= APPLICATION_STDLIB, others - APPLICATION_STDLIB
    elif adapter(name) == "render":
        assert not {u for u in ours if layer(u) in ("domain", "application")}, ours
    elif adapter(name) in SOURCES:
        assert not {u for u in ours if adapter(u) in ("streamdock", "render", "cli")}, ours
        assert not others & {"PIL", "websocket", "websockets"}, others


@pytest.mark.parametrize("path", MODULES, ids=lambda p: module_name(p))
def test_inner_layers_use_no_device_picture_or_socket_library(path):
    if layer(module_name(path)) in ("domain", "application"):
        assert not {top(u) for u in imports(path)} & THIRD_PARTY


def _users(library: str) -> set[str]:
    return {module_name(p) for p in MODULES if library in {top(u) for u in imports(p)}}


def test_native_bindings_stay_in_their_adapters():
    assert all(adapter(m) in ("windows", "macos") for m in _users("ctypes")), _users("ctypes")
    assert _users("pynvml") <= {"system_monitor.adapters.nvidia.nvml"}
    assert all(adapter(m) == "lhm" for m in _users("urllib")), _users("urllib")


def test_the_command_line_needs_neither_pillow_nor_websocket():
    cli = PACKAGE / "adapters" / "cli" / "app.py"
    assert not {top(u) for u in imports(cli)} & {"PIL", "websocket"}
    assert not {u for u in imports(cli) if adapter(u) in ("streamdock", "render")}


def test_the_checker_resolves_relative_imports():
    used = imports(PACKAGE / "application" / "monitor.py")
    assert "system_monitor.domain.errors" in used and "system_monitor.application.use_cases" in used
    assert "system_monitor.adapters.render" in imports(PACKAGE / "adapters" / "streamdock" / "presenter.py")
