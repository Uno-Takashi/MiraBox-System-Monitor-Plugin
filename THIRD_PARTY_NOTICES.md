# Third-party notices

The System Monitor plugin for MiraBox Stream Dock includes or is derived from the following work.

## MiraboxSpace StreamDock-Plugin-SDK (MIT)

The plugin runtime in `src/system_monitor/adapters/streamdock/runtime/` (WebSocket connection, event dispatch, action
base class, timer, logger) is derived from the Python SDK (`SDPythonSDK`) of
<https://github.com/MiraboxSpace/StreamDock-Plugin-SDK>, commit
`f4195b985c72211476f0268f48db5f2f2a16185b`, in the same rewritten and trimmed form as the sibling plugins (see the
docstring of `runtime/plugin.py` for the changes).

```text
MIT License

Copyright (c) 2024 MiraboxSpace

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## macOS techniques (MIT, consulted only)

The macOS readers in `src/system_monitor/adapters/macos/` (the GPU usage in the IORegistry's `IOAccelerator`
`PerformanceStatistics`, and the temperatures and fans of the Apple SMC through an IOKit user client) follow Apple's
public IOKit headers and the approach of these open-source monitors. **No code was copied from them**; this
project's implementation is its own. Credit where it is due:

- [exelban/stats](https://github.com/exelban/stats) (MIT): `Modules/GPU/reader.swift`, `Modules/Sensors/readers.swift`.
- [vladkens/macmon](https://github.com/vladkens/macmon) (MIT).
- [binlecode/actop](https://github.com/binlecode/actop) (MIT).

## LibreHardwareMonitor (not bundled)

On Windows, fans and the CPU and board temperatures can come from
[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) (MPL-2.0), which the user
installs and runs on their own. **Nothing of LibreHardwareMonitor is part of this project or its binaries**: the
plugin and the command line only read the JSON its "Remote Web Server" serves on the same computer
(`GET http://127.0.0.1:<port>/data.json`, opt-in), and never send it anything else.

## NVIDIA Management Library (not bundled)

The NVML library itself (`nvml.dll`, `libnvidia-ml.so`) is part of the NVIDIA driver and is loaded from the driver at
run time; only its Python binding (nvidia-ml-py, below) is bundled.

## Bundled in the release binaries

The release binaries (`SystemMonitor.exe` / `SystemMonitor`, the plugin; `system-monitor`, the command line) are
built with PyInstaller and contain, unmodified, the following software under its own licence. Every plugin zip and
command line archive carries this file, [LICENSE](LICENSE) and **THIRD_PARTY_LICENSES.txt**: the full licence and
copyright texts of everything the binaries bundle, with the exact versions, written at build time by
`scripts/licenses.py` from the build environment (the licence files of the installed distributions, the licence
header of nvidia-ml-py's `pynvml.py`, Python's LICENSE.txt, PyInstaller's COPYING.txt) and, for what that
environment does not carry (the libraries linked into Python), from the upstream texts in `packaging/licenses/`.
None of it is under the LGPL or another licence that asks for the sources to be shipped with the binaries; to use
other versions of these components, build the binaries yourself from this repository (see docs/development.md,
"Building"). On Windows the binaries leave out the Universal C run-time, which ships with Windows 10 and later.

| Software | Licence | In | Source |
|---|---|---|---|
| Python 3.14 (interpreter and standard library) | Python Software Foundation License 2.0 | all | <https://www.python.org/> |
| PyInstaller bootloader | GPL-2.0 with the bootloader exception (the built programs may use any licence) | all | <https://github.com/pyinstaller/pyinstaller> |
| psutil | BSD-3-Clause | all | <https://github.com/giampaolo/psutil> |
| nvidia-ml-py (`pynvml`, the Python binding of NVML) | BSD-3-Clause | Windows and Linux | <https://pypi.org/project/nvidia-ml-py/> |
| OpenSSL 3 (Windows: `libssl`, `libcrypto`; elsewhere inside Python's `ssl` / `hashlib` modules) | Apache-2.0 | all | <https://www.openssl.org/> |
| libffi (for `ctypes`) | MIT | all | <https://github.com/libffi/libffi> |
| Microsoft Visual C++ runtime (`VCRUNTIME140.dll`; Windows) | Microsoft Visual C++ Redistributable licence | all on Windows | <https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist> |
| Pillow | MIT-CMU (HPND) | the plugin | <https://github.com/python-pillow/Pillow> |
| Pillow's bundled libraries (as its wheel for each system carries them): FreeType, HarfBuzz, libjpeg-turbo, libpng, zlib, libtiff, libwebp, Little CMS, OpenJPEG, libavif (with AOM and dav1d), Brotli, Zstandard, XZ Utils and others | their own licences: FreeType Project License (or GPL-2.0), MIT, IJG / BSD-3-Clause / zlib, libpng, zlib, libtiff, BSD-2-Clause, BSD-3-Clause, 0BSD, ... | the plugin | each with its full text in Pillow's wheel licence file, which THIRD_PARTY_LICENSES.txt reproduces |
| websocket-client | Apache-2.0 | the plugin | <https://github.com/websocket-client/websocket-client> |

The command line bundles neither Pillow nor websocket-client. The libraries linked into Python (bzip2, XZ Utils,
Zstandard, HACL\*, and libuuid on Linux and macOS) are listed with their texts in THIRD_PARTY_LICENSES.txt.
Python's `zlib` module is built on zlib, on Windows on zlib-ng (<https://github.com/zlib-ng/zlib-ng>), under the same zlib
licence; the text is with the software CPython incorporates.
