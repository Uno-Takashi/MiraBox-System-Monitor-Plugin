"""LhmClient against real sockets on 127.0.0.1 (ephemeral ports, in threads): what goes over the wire is exactly
`GET /data.json`, proxies are ignored, and wrong answers become SourceOffline or NoAccess."""

from __future__ import annotations

import base64
import contextlib
import http.server
import json
import socket
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from system_monitor.adapters.lhm import LhmClient, LhmSensors
from system_monitor.domain.errors import NoAccess, SourceOffline
from system_monitor.domain.samples import CPU_TEMPERATURE

FIXTURE = (Path(__file__).parent / "fixtures" / "data-0.9.6.json").read_bytes()


class LhmHandler(http.server.BaseHTTPRequestHandler):
    """LibreHardwareMonitor's web server, as far as the client can tell: data.json, optionally behind basic auth.
    Every request line and header set is recorded."""

    server: Server

    def _record(self) -> None:
        self.server.requests.append((self.command, self.path, dict(self.headers)))

    def do_GET(self) -> None:
        self._record()
        if self.server.auth and self.headers.get("Authorization") != self.server.auth:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Web UI"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path != "/data.json":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(FIXTURE)))
        self.end_headers()
        self.wfile.write(FIXTURE)

    def _refuse(self) -> None:
        self._record()
        self.send_error(405)

    do_POST = do_PUT = do_DELETE = do_HEAD = do_OPTIONS = _refuse

    def log_message(self, format: str, *args: object) -> None:
        pass


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    port = 0

    def __init__(self, auth: str | None = None):
        super().__init__(("127.0.0.1", 0), LhmHandler)
        self.auth = auth
        self.requests: list[tuple[str, str, dict[str, str]]] = []


@contextlib.contextmanager
def serving(server: socketserver.BaseServer) -> Iterator[int]:
    """The server answering in a thread; its port."""
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


@pytest.fixture(autouse=True)
def proxies_everywhere(monkeypatch):
    """A proxy the client must not use: it points at a port where nothing listens."""
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def lhm() -> Iterator[Server]:
    server = Server()
    with serving(server) as server.port:
        yield server


@pytest.fixture
def protected_lhm() -> Iterator[Server]:
    server = Server(auth="Basic " + base64.b64encode(b"admin:s3cret").decode("ascii"))
    with serving(server) as server.port:
        yield server


def test_only_get_data_json_goes_over_the_wire(lhm):
    tree = LhmClient(lhm.port).fetch()
    assert tree == json.loads(FIXTURE)
    # every request is the same GET (on some Windows PCs a reset loopback connection is tried again)
    assert lhm.requests and len({(m, p) for m, p, _ in lhm.requests}) == 1
    method, path, headers = lhm.requests[-1]
    assert (method, path) == ("GET", "/data.json")  # not through the proxy (that would be an absolute URL)
    assert headers["Host"] == f"127.0.0.1:{lhm.port}"
    assert "Authorization" not in headers and "Proxy-Authorization" not in headers


def test_the_sensor_gateway_over_http(lhm):
    snapshot = LhmSensors(LhmClient(lhm.port)).read()
    assert snapshot.find(role=CPU_TEMPERATURE).name == "CPU Package"
    assert snapshot.values["/lpc/nct6798d/0/fan/0"] == 1180.0
    assert {(m, p) for m, p, _ in lhm.requests} == {("GET", "/data.json")}


def test_basic_auth_over_http(protected_lhm):
    assert LhmClient(protected_lhm.port, ("admin", "s3cret")).fetch()["Text"] == "Sensor"
    with pytest.raises(NoAccess, match="wrong user name or password"):
        LhmClient(protected_lhm.port, ("admin", "wrong")).fetch()
    with pytest.raises(NoAccess, match="SYSTEM_MONITOR_LHM_USER"):
        LhmClient(protected_lhm.port).fetch()
    assert {(m, p) for m, p, _ in protected_lhm.requests} == {("GET", "/data.json")}
    assert len(protected_lhm.requests) >= 3


def test_nothing_listens():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(SourceOffline, match=f"does not answer on 127.0.0.1:{port}"):
        LhmClient(port).fetch()


class NotHttp(socketserver.BaseRequestHandler):
    """Another program on the port: it greets in its own protocol and hangs up."""

    def handle(self) -> None:
        self.request.recv(4096)
        self.request.sendall(b"SSH-2.0-OpenSSH_9.6\r\n")


class CutShort(socketserver.BaseRequestHandler):
    """An HTTP answer that promises more than it sends."""

    def handle(self) -> None:
        self.request.recv(4096)
        self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n" + FIXTURE[:100])


@pytest.mark.parametrize("handler", [NotHttp, CutShort])
def test_a_wrong_answer_is_offline(handler):
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    with serving(server) as port:
        with pytest.raises(SourceOffline, match=f"127.0.0.1:{port}"):
            LhmClient(port).fetch()


class Redirector(http.server.BaseHTTPRequestHandler):
    """Another program on the port that answers with a redirect (to fan control on another host)."""

    target = ""

    def do_GET(self) -> None:
        self.send_response(302)
        self.send_header("Location", self.target)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.mark.parametrize("credentials", [None, ("me", "secret")])
def test_a_redirect_is_never_followed(credentials):
    """The one checked URL is the only one requested: no redirect to another path, host or method, and the password
    never goes anywhere else."""
    other = Server()
    with serving(other) as other_port:
        Redirector.target = f"http://localhost:{other_port}/Sensor?action=Set&id=/lpc/fan/0&value=0"
        redirector = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirector)
        redirector.daemon_threads = True
        with serving(redirector) as port:
            with pytest.raises(SourceOffline, match="HTTP 302"):
                LhmClient(port, credentials).fetch()
    assert other.requests == []
