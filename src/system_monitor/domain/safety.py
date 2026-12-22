"""The one request the plugin may send to another program: reading LibreHardwareMonitor's sensor tree.

LibreHardwareMonitor's web server also changes fan speeds (`/Sensor?action=Set`) and resets values
(`ResetAllMinMax`); the plugin never sends those. Every request the LibreHardwareMonitor adapter makes is built by
`lhm_url` and checked by `check_lhm_request` here, so the rule lives in one place: a GET of `/data.json` on this
computer (loopback), nothing else.
"""

from __future__ import annotations

from .errors import UnsafeRequest

LHM_DEFAULT_PORT = 8085
LHM_PATH = "/data.json"
LOOPBACK_HOSTS = ("127.0.0.1",)


def lhm_port(value: object, default: int = LHM_DEFAULT_PORT) -> int:
    """A TCP port from a setting ("8085"), else the default."""
    try:
        port = int(str(value).strip())
    except ValueError:
        return default
    return port if 0 < port < 65536 else default


def lhm_url(port: int) -> str:
    """The only URL the plugin requests from LibreHardwareMonitor."""
    if not 0 < port < 65536:
        raise UnsafeRequest(f"not a port: {port}")
    return f"http://127.0.0.1:{port}{LHM_PATH}"


def check_lhm_request(method: str, url: str) -> None:
    """Raise UnsafeRequest unless this is `GET http://127.0.0.1:<port>/data.json` (no query, no other path)."""
    prefix = "http://127.0.0.1:"
    if method != "GET" or not url.startswith(prefix):
        raise UnsafeRequest(f"refused: {method} {url}")
    port, _, path = url[len(prefix) :].partition("/")
    # ASCII digits, at most five: str.isdigit() alone also takes "８０８５" (which int() reads) and "²" (which int()
    # rejects with a ValueError, as it does a 5000-digit string), so those would pass or escape as another error.
    if not (port.isascii() and port.isdigit()) or len(port) > 5 or "/" + path != LHM_PATH:
        raise UnsafeRequest(f"refused: {method} {url}")
    lhm_url(int(port))
