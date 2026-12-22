"""LhmClient (adapters/lhm/client.py) with a fake opener: the one request it sends, and what each failure becomes."""

import base64
import http.client
import io
import json
import urllib.error
import urllib.request

import pytest

from system_monitor.adapters.lhm import LhmClient, client
from system_monitor.adapters.lhm.client import MAX_BYTES, PASSWORD_ENV, TIMEOUT, USER_ENV
from system_monitor.domain.errors import NoAccess, SourceOffline, UnsafeRequest

TREE = {"id": 0, "Text": "Sensor", "Children": []}


class Response:
    """What urllib's opener returns: a context manager with read(amt)."""

    def __init__(self, body: bytes, error: Exception | None = None):
        self.body, self.error = body, error
        self.amounts: list[int] = []
        self.closed = False

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *exc: object) -> None:
        self.closed = True

    def read(self, amt: int) -> bytes:
        self.amounts.append(amt)
        if self.error is not None:
            raise self.error
        return self.body[:amt]


class Opener:
    """Records every request; answers `result` (a Response) or raises it."""

    def __init__(self, result: object):
        self.result = result
        self.requests: list[tuple[urllib.request.Request, float]] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> Response:
        self.requests.append((request, timeout))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def body(tree: object = TREE) -> bytes:
    return json.dumps(tree).encode("utf-8")


def http_error(code: int, reason: str = "") -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://127.0.0.1:8085/data.json", code, reason, {}, io.BytesIO(b""))


def test_one_get_of_data_json_on_this_computer():
    opener = Opener(Response(body()))
    assert LhmClient(8085, opener=opener).fetch() == TREE
    [(request, timeout)] = opener.requests
    assert request.full_url == "http://127.0.0.1:8085/data.json"
    assert request.get_method() == "GET" and request.data is None
    assert request.header_items() == [] and not request.has_header("Authorization")
    assert timeout == TIMEOUT
    assert opener.result.amounts == [MAX_BYTES + 1] and opener.result.closed


def test_basic_auth_when_there_are_credentials():
    opener = Opener(Response(body()))
    LhmClient(9000, ("admin", "pä:ss"), opener).fetch()
    [(request, _)] = opener.requests
    assert request.full_url == "http://127.0.0.1:9000/data.json"
    token = request.get_header("Authorization").removeprefix("Basic ")
    assert base64.b64decode(token).decode("utf-8") == "admin:pä:ss"
    assert request.header_items() == [("Authorization", f"Basic {token}")]


def test_every_fetch_sends_the_same_request():
    opener = Opener(Response(body()))
    c = LhmClient(8085, opener=opener)
    c.fetch()
    c.fetch()
    assert [(r.get_method(), r.full_url) for r, _ in opener.requests] == [
        ("GET", "http://127.0.0.1:8085/data.json")
    ] * 2


@pytest.mark.parametrize("port", [0, -1, 65536])
def test_not_a_port(port):
    with pytest.raises(UnsafeRequest):
        LhmClient(port)


def test_the_safety_rule_is_checked_on_every_request():
    opener = Opener(Response(body()))
    c = LhmClient(8085, opener=opener)
    for url in ("http://192.168.1.20:8085/data.json", "http://127.0.0.1:8085/Sensor?action=Set&id=7&value=100"):
        c.url = url
        with pytest.raises(UnsafeRequest):
            c.fetch()
    assert opener.requests == []


def test_a_password_is_asked_for_and_none_is_set():
    with pytest.raises(NoAccess, match=f"{USER_ENV} and {PASSWORD_ENV}") as caught:
        LhmClient(8085, opener=Opener(http_error(401, "Unauthorized"))).fetch()
    assert "127.0.0.1:8085" in str(caught.value)


def test_a_wrong_password():
    with pytest.raises(NoAccess, match="wrong user name or password") as caught:
        LhmClient(8085, ("admin", "hunter2"), Opener(http_error(401))).fetch()
    assert "hunter2" not in str(caught.value) and "admin" not in str(caught.value)


@pytest.mark.parametrize("code", [403, 404, 500, 503])
def test_another_http_error(code):
    with pytest.raises(SourceOffline, match=f"HTTP {code}"):
        LhmClient(8085, opener=Opener(http_error(code))).fetch()


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError(ConnectionRefusedError(10061, "No connection could be made")),
        TimeoutError("timed out"),
        ConnectionResetError(10054, "reset"),
        OSError("network is unreachable"),
        http.client.RemoteDisconnected("Remote end closed connection without response"),
        http.client.BadStatusLine("SSH-2.0-OpenSSH_9.6\r\n"),  # another program on the port
        http.client.LineTooLong("header line"),
        ValueError("unknown url type"),
    ],
)
def test_no_proper_answer(error):
    with pytest.raises(SourceOffline, match="does not answer on 127.0.0.1:8085") as caught:
        LhmClient(8085, opener=Opener(error)).fetch()
    assert caught.value.__cause__ is error


@pytest.mark.parametrize(
    "error", [TimeoutError("timed out"), http.client.IncompleteRead(b"{", 900), ConnectionResetError(104, "reset")]
)
def test_the_answer_breaks_off(error):
    with pytest.raises(SourceOffline):
        LhmClient(8085, opener=Opener(Response(b"", error))).fetch()


def test_too_much(monkeypatch):
    monkeypatch.setattr(client, "MAX_BYTES", 10)
    response = Response(b'{"Text": "Sensor", "Children": []}')
    with pytest.raises(SourceOffline, match="more than 10 bytes"):
        LhmClient(8085, opener=Opener(response)).fetch()
    assert response.amounts == [11]  # never more than one byte past the limit is read


def test_exactly_the_limit(monkeypatch):
    data = body({"a": 1})
    monkeypatch.setattr(client, "MAX_BYTES", len(data))
    assert LhmClient(8085, opener=Opener(Response(data))).fetch() == {"a": 1}


@pytest.mark.parametrize(
    "data",
    [
        b"<html><body>LibreHardwareMonitor</body></html>",
        b'{"Text": "Sensor", "Children": [',
        b"",
        b"\xff\xfe{\x00}\x00",  # not UTF-8
    ],
)
def test_not_a_sensor_tree(data):
    with pytest.raises(SourceOffline, match="not its sensor tree"):
        LhmClient(8085, opener=Opener(Response(data))).fetch()


def test_a_byte_order_mark_is_accepted():
    assert LhmClient(8085, opener=Opener(Response(b"\xef\xbb\xbf" + body()))).fetch() == TREE


def test_nan_in_the_tree():
    """.NET writes NaN unquoted; Python's json reads it."""
    tree = LhmClient(8085, opener=Opener(Response(b'{"RawValue": NaN}'))).fetch()
    assert tree["RawValue"] != tree["RawValue"]


class Sequence:
    """Answers (or raises) each result in turn; records the requests."""

    def __init__(self, *results: object):
        self.results = list(results)
        self.requests: list[urllib.request.Request] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> Response:
        self.requests.append(request)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.mark.parametrize(
    "reset",
    [
        ConnectionResetError(10054, "reset"),
        urllib.error.URLError(ConnectionResetError(10054, "reset")),
        TimeoutError("timed out"),
    ],
    ids=["reset while reading", "reset while connecting", "timeout while reading"],
)
def test_a_connection_reset_or_timeout_is_tried_again(reset):
    """Something on the development PC resets or stalls some loopback connections: tried again, twice at most."""
    opener = Sequence(reset, reset, Response(body()))
    assert LhmClient(8085, opener=opener).fetch() == TREE
    assert [r.full_url for r in opener.requests] == ["http://127.0.0.1:8085/data.json"] * 3


def test_three_resets_in_a_row_mean_offline():
    reset = ConnectionResetError(10054, "reset")
    opener = Sequence(reset, reset, reset)
    with pytest.raises(SourceOffline, match="does not answer"):
        LhmClient(8085, opener=opener).fetch()
    assert len(opener.requests) == client.ATTEMPTS == 3


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError(ConnectionRefusedError(10061, "refused")),
        urllib.error.URLError(TimeoutError("timed out")),
        http_error(401),
        http_error(500),
    ],
    ids=["refused", "timeout while connecting", "password", "server error"],
)
def test_other_failures_are_not_tried_again(error):
    opener = Sequence(error, Response(body()))
    with pytest.raises((SourceOffline, NoAccess)):
        LhmClient(8085, opener=opener).fetch()
    assert len(opener.requests) == 1
