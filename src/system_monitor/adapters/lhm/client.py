"""The HTTP client for LibreHardwareMonitor's sensor tree: one GET, a short timeout, no proxy, optional basic auth.

Credentials (only when the user protected the web server with a password) come from the environment
(SYSTEM_MONITOR_LHM_USER, SYSTEM_MONITOR_LHM_PASSWORD) or, when the environment does not set both, from a file the
user creates: the one SYSTEM_MONITOR_CREDENTIALS_FILE names, else `credentials.env` next to the executable. Lines
are KEY=VALUE; nothing else in the file is read, and the values are never logged.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

from ...domain.errors import NoAccess, SourceOffline
from ...domain.safety import check_lhm_request, lhm_url

USER_ENV = "SYSTEM_MONITOR_LHM_USER"
PASSWORD_ENV = "SYSTEM_MONITOR_LHM_PASSWORD"
FILE_ENV = "SYSTEM_MONITOR_CREDENTIALS_FILE"
FILE_NAME = "credentials.env"
TIMEOUT = 1.5  # seconds: on this computer it answers in a few milliseconds or not at all
MAX_BYTES = 16 * 1024 * 1024


def _default_file(environ: Mapping[str, str]) -> str:
    if environ.get(FILE_ENV):
        return environ[FILE_ENV]
    folder = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.getcwd()
    return os.path.join(folder, FILE_NAME)


def load_credentials(environ: Mapping[str, str] | None = None, path: str | None = None) -> tuple[str, str] | None:
    """(user, password) for LibreHardwareMonitor, or None when none is configured."""
    env = os.environ if environ is None else environ
    user, password = env.get(USER_ENV), env.get(PASSWORD_ENV)
    if user is not None and password is not None:
        return user, password  # the environment sets both: read no file
    found: dict[str, str] = {}
    try:
        with open(path or _default_file(env), encoding="utf-8") as f:
            for line in f:
                key, sep, value = line.strip().partition("=")
                if sep and key.strip() in (USER_ENV, PASSWORD_ENV):
                    found[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    user = user if user is not None else found.get(USER_ENV)
    password = password if password is not None else found.get(PASSWORD_ENV)
    if user is None or password is None:
        return None
    return user, password


Opener = Callable[[urllib.request.Request, float], Any]


def _open(request: urllib.request.Request, timeout: float) -> Any:
    # No proxy: the request must go straight to this computer, whatever the system's proxy settings say.
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout)


class LhmClient:
    def __init__(self, port: int, credentials: tuple[str, str] | None = None, opener: Opener = _open):
        self.port = port
        self.url = lhm_url(port)
        self._credentials = credentials
        self._open = opener

    def fetch(self) -> Any:
        """The sensor tree (parsed JSON). SourceOffline when LibreHardwareMonitor does not answer properly, NoAccess
        when it asks for a password that is missing or wrong."""
        check_lhm_request("GET", self.url)  # the one rule, checked on every request
        request = urllib.request.Request(self.url, method="GET")
        if self._credentials is not None:
            token = base64.b64encode(":".join(self._credentials).encode("utf-8")).decode("ascii")
            request.add_header("Authorization", f"Basic {token}")
        where = f"127.0.0.1:{self.port}"
        try:
            with self._open(request, TIMEOUT) as response:
                body = response.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                hint = "wrong user name or password" if self._credentials else f"set {USER_ENV} and {PASSWORD_ENV}"
                raise NoAccess(f"LibreHardwareMonitor on {where} asks for a password ({hint})") from e
            raise SourceOffline(f"LibreHardwareMonitor on {where} answered HTTP {e.code}") from e
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise SourceOffline(
                f"LibreHardwareMonitor does not answer on {where} (not running, or its web server is off)"
            ) from e
        if len(body) > MAX_BYTES:
            raise SourceOffline(f"LibreHardwareMonitor on {where} sent more than {MAX_BYTES} bytes")
        try:
            return json.loads(body.decode("utf-8-sig"))
        except ValueError as e:
            raise SourceOffline(f"LibreHardwareMonitor on {where} sent something that is not its sensor tree") from e
