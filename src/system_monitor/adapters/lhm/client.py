"""The HTTP client for LibreHardwareMonitor's sensor tree: one GET, a short timeout, no proxy, optional basic auth.

Credentials (only when the user protected the web server with a password) come from the environment
(SYSTEM_MONITOR_LHM_USER, SYSTEM_MONITOR_LHM_PASSWORD) or, when the environment does not set both, from a file the
user creates: the one SYSTEM_MONITOR_CREDENTIALS_FILE names, else `credentials.env` next to the executable. Lines
are KEY=VALUE; nothing else in the file is read, and the values are never logged.
"""

from __future__ import annotations

import base64
import codecs
import http.client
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
ATTEMPTS = 3  # a connection reset or a stalled answer is tried again (see LhmClient._get)


def _default_file(environ: Mapping[str, str]) -> str:
    if environ.get(FILE_ENV):
        return environ[FILE_ENV]
    folder = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.getcwd()
    return os.path.join(folder, FILE_NAME)


def _decode(data: bytes) -> str:
    """The credentials file's text: UTF-8 (with or without the BOM Windows editors and PowerShell write), or UTF-16
    with a BOM (what Windows PowerShell's `>` writes)."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def _unquote(value: str) -> str:
    """One pair of matching quotes around a value is removed; quotes inside it or on one side only are kept."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def load_credentials(environ: Mapping[str, str] | None = None, path: str | None = None) -> tuple[str, str] | None:
    """(user, password) for LibreHardwareMonitor, or None when none is configured."""
    env = os.environ if environ is None else environ
    user, password = env.get(USER_ENV), env.get(PASSWORD_ENV)
    if user is not None and password is not None:
        return user, password  # the environment sets both: read no file
    found: dict[str, str] = {}
    try:
        with open(path or _default_file(env), "rb") as f:
            text = _decode(f.read())
    except (OSError, UnicodeError):  # no file, or not text: as if there were none
        text = ""
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() in (USER_ENV, PASSWORD_ENV):
            found[key.strip()] = _unquote(value.strip())
    user = user if user is not None else found.get(USER_ENV)
    password = password if password is not None else found.get(PASSWORD_ENV)
    if user is None or password is None:
        return None
    return user, password


Opener = Callable[[urllib.request.Request, float], Any]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: a reply on the port must not send the plugin (and its password) anywhere else. The 3xx
    answer then raises HTTPError, which counts as LibreHardwareMonitor not answering properly."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _open(request: urllib.request.Request, timeout: float) -> Any:
    # No proxy: the request must go straight to this computer, whatever the system's proxy settings say; and no
    # redirect, so the one checked URL is the only one ever requested.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    return opener.open(request, timeout=timeout)


class LhmClient:
    def __init__(self, port: int, credentials: tuple[str, str] | None = None, opener: Opener = _open):
        self.port = port
        self.url = lhm_url(port)
        self._credentials = credentials
        self._open = opener

    def _get(self, request: urllib.request.Request) -> bytes:
        """The answer's body. A connection reset, or a timeout while the answer was being read, is tried again (up to
        ATTEMPTS in all): on the development PC something on the system reset 15 and stalled 1 of 80 plain loopback
        HTTP requests from Python (standard library alone), and one such glitch should not show the sensors as
        OFFLINE. A timeout while connecting is not tried again: on Windows a connection to a closed port takes about
        two seconds to fail, so LibreHardwareMonitor not running would cost three timeouts per reading."""
        for attempt in range(1, ATTEMPTS + 1):
            try:
                with self._open(request, TIMEOUT) as response:
                    return response.read(MAX_BYTES + 1)
            except (ConnectionResetError, TimeoutError, urllib.error.URLError) as e:
                reason = getattr(e, "reason", None)
                transient = isinstance(e, (ConnectionResetError, TimeoutError)) or isinstance(
                    reason, ConnectionResetError
                )
                if not transient or isinstance(e, urllib.error.HTTPError) or attempt == ATTEMPTS:
                    raise
        raise AssertionError("unreachable")  # pragma: no cover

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
            body = self._get(request)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                hint = "wrong user name or password" if self._credentials else f"set {USER_ENV} and {PASSWORD_ENV}"
                raise NoAccess(f"LibreHardwareMonitor on {where} asks for a password ({hint})") from e
            raise SourceOffline(f"LibreHardwareMonitor on {where} answered HTTP {e.code}") from e
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
            # HTTPException: something that is not an HTTP server answered on the port (BadStatusLine), or the
            # answer was cut short (IncompleteRead); urllib does not wrap those in URLError.
            raise SourceOffline(
                f"LibreHardwareMonitor does not answer on {where} (not running, or its web server is off)"
            ) from e
        if len(body) > MAX_BYTES:
            raise SourceOffline(f"LibreHardwareMonitor on {where} sent more than {MAX_BYTES} bytes")
        try:
            return json.loads(body.decode("utf-8-sig"))
        except ValueError as e:
            raise SourceOffline(f"LibreHardwareMonitor on {where} sent something that is not its sensor tree") from e
