# -*- mode: python ; coding: utf-8 -*-
# PyInstaller build of the command line: uv run pyinstaller --noconfirm cli.spec
# -> dist/system-monitor on Linux and macOS, dist/system-monitor.exe on Windows (build on each system: PyInstaller
# does not cross-compile). The platform adapters, the LibreHardwareMonitor reader, the simulator and pynvml are
# imported lazily, hence the hidden imports. The command line draws nothing and talks to no Stream Dock: it needs
# neither Pillow nor the WebSocket client. tests/test_packaging.py runs this file with a stand-in PyInstaller.

import os
import re
import sys

# --- shared with main.spec (keep both copies the same; tests/test_packaging.py checks it) -----------------------
SRC = os.path.join(SPECPATH, 'src')
# The adapters the composition roots import lazily, under src/system_monitor/adapters: a package (every module in
# it is bundled) or a single module. A name that is not there fails the build.
LAZY_ADAPTERS = ('windows', 'nvidia', 'macos', 'linux', 'lhm', 'simulator')


def lazy_modules(src=SRC, adapters=LAZY_ADAPTERS):
    """The dotted names of every module of the lazily imported adapters, read from the source tree (nothing is
    imported, so the macOS adapters are listed on Windows and the other way round)."""
    found = []
    for name in adapters:
        base = os.path.join(src, 'system_monitor', 'adapters', name)
        if os.path.isfile(base + '.py'):
            found.append(f'system_monitor.adapters.{name}')
        elif os.path.isfile(os.path.join(base, '__init__.py')):
            for folder, dirs, files in os.walk(base):
                dirs[:] = sorted(d for d in dirs if os.path.isfile(os.path.join(folder, d, '__init__.py')))
                package = os.path.relpath(folder, src).replace(os.sep, '.')
                for file in sorted(files):
                    if file.endswith('.py'):
                        found.append(package if file == '__init__.py' else f'{package}.{file[:-3]}')
        else:
            raise SystemExit(f'{base}: a lazily imported adapter is missing (LAZY_ADAPTERS in main.spec and cli.spec)')
    return found


def is_ucrt(dest):
    """A forwarder of the Universal C run-time, which ships with Windows 10 and later (the manifest's minimum)."""
    return re.match(r'(api-ms-win-.*|ucrtbase)\.dll$', dest.replace('\\', '/').rsplit('/', 1)[-1], re.I) is not None


# --- end of the shared part ------------------------------------------------------------------------------------

hidden = lazy_modules()
if sys.platform != 'darwin':
    hidden.append('pynvml')  # nvidia-ml-py is not installed on macOS (no NVIDIA GPUs on Apple silicon)

a = Analysis(
    ['cli.py'],
    pathex=['src'],
    binaries=[],
    datas=[],
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'PIL', 'websocket', 'websockets'],
    noarchive=False,
    optimize=0,
)

if sys.platform == 'win32':
    # Leave out the forwarders PyInstaller finds in a PATH folder (a JDK, for example); scripts/licenses.py fails if
    # one is bundled.
    a.binaries = [b for b in a.binaries if not is_ucrt(b[0])]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='system-monitor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
