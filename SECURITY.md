# Security policy

Please report a security problem privately through
[GitHub's private vulnerability reporting](https://github.com/Uno-Takashi/MiraBox-System-Monitor-Plugin/security/advisories/new)
instead of a public issue. Expect a first answer within a week.

The plugin runs locally as the signed-in user and only reads. It opens no network ports: it connects to MiraBox
Stream Dock's local WebSocket and, only when the user turns it on, sends `GET /data.json` to LibreHardwareMonitor's
web server on 127.0.0.1. It makes no other network request and sends no telemetry. It reads the operating system's
and the drivers' counters (psutil, Windows performance counters, NVML, IOKit), never writes to a device, never
controls a fan, installs no driver or service and never asks for elevation. A LibreHardwareMonitor password comes
from the environment or a `credentials.env` the user creates next to the executable, never from the settings, and
is never logged.

Release builds are made by GitHub Actions from tagged commits; each release lists the SHA-256 of its files and
carries build provenance attestations.
