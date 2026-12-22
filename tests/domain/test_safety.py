"""The one request the plugin may send: GET http://127.0.0.1:<port>/data.json, nothing else."""

import pytest

from system_monitor.domain.errors import MonitorError, UnsafeRequest
from system_monitor.domain.safety import (
    LHM_DEFAULT_PORT,
    LHM_PATH,
    LOOPBACK_HOSTS,
    check_lhm_request,
    lhm_port,
    lhm_url,
)


def test_the_constants():
    assert (LHM_DEFAULT_PORT, LHM_PATH, LOOPBACK_HOSTS) == (8085, "/data.json", ("127.0.0.1",))


@pytest.mark.parametrize(
    "value, port",
    [
        ("8085", 8085),
        (" 9000 ", 9000),
        (9000, 9000),
        ("1", 1),
        ("65535", 65535),
        ("", 8085),
        ("abc", 8085),
        (None, 8085),
        ("0", 8085),
        ("65536", 8085),
        ("-1", 8085),
        ("80.5", 8085),
        (80.5, 8085),
        ("9" * 5000, 8085),
    ],
)
def test_lhm_port(value, port):
    assert lhm_port(value) == port


def test_lhm_port_with_another_default():
    assert lhm_port("nope", default=8086) == 8086 and lhm_port("8090", default=8086) == 8090


@pytest.mark.parametrize("port", [1, 8085, 65535])
def test_lhm_url(port):
    assert lhm_url(port) == f"http://127.0.0.1:{port}/data.json"


@pytest.mark.parametrize("port", [0, -1, 65536, 99999])
def test_lhm_url_refuses_what_is_not_a_port(port):
    with pytest.raises(UnsafeRequest, match="not a port"):
        lhm_url(port)


@pytest.mark.parametrize("port", [1, 8085, 65535])
def test_check_accepts_the_one_request(port):
    check_lhm_request("GET", lhm_url(port))


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "HEAD", "OPTIONS", "get", " GET", ""])
def test_check_refuses_other_methods(method):
    with pytest.raises(UnsafeRequest, match="refused"):
        check_lhm_request(method, "http://127.0.0.1:8085/data.json")


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8085/data.json",
        "http://0.0.0.0:8085/data.json",
        "http://192.168.1.10:8085/data.json",
        "http://127.0.0.2:8085/data.json",
        "http://[::1]:8085/data.json",
        "http://127.0.0.1.evil.example:8085/data.json",
        "http://127.0.0.1:8085@evil.example/data.json",
        "https://127.0.0.1:8085/data.json",
        "HTTP://127.0.0.1:8085/data.json",
        "http://127.0.0.1/data.json",
        "//127.0.0.1:8085/data.json",
        " http://127.0.0.1:8085/data.json",
        "",
    ],
)
def test_check_refuses_other_hosts(url):
    with pytest.raises(UnsafeRequest):
        check_lhm_request("GET", url)


@pytest.mark.parametrize(
    "path",
    [
        "/Sensor?action=Set&id=/lpc/nct6798d/0/control/1&value=100",  # fan control
        "/Sensor",
        "/ResetAllMinMax",
        "/data.json?x",
        "/data.json?action=Set",
        "/data.json#x",
        "/data.jsonx",
        "/data.json/",
        "/DATA.JSON",
        "//data.json",
        "/../data.json",
        "/data.json\r\nX-Evil: 1",
        "/",
        "",
    ],
)
def test_check_refuses_other_paths(path):
    with pytest.raises(UnsafeRequest):
        check_lhm_request("GET", f"http://127.0.0.1:8085{path}")


@pytest.mark.parametrize(
    "port",
    [
        "0",
        "65536",
        "99999",
        "",
        "80a",
        "-1",
        "+8085",
        " 8085",
        "8085 ",
        "0x1F95",
        "８０８５",  # full-width digits: isdigit() says yes, int() reads 8085
        "²",  # a superscript: isdigit() says yes, int() raises ValueError
        "9" * 5000,  # too long for int()
        "008085",
    ],
)
def test_check_refuses_other_ports(port):
    with pytest.raises(UnsafeRequest):
        check_lhm_request("GET", f"http://127.0.0.1:{port}/data.json")


def test_a_refusal_is_a_monitor_error_with_its_caption():
    with pytest.raises(MonitorError) as e:
        check_lhm_request("POST", "http://127.0.0.1:8085/Sensor?action=Set")
    assert e.value.caption == "REFUSED" and "POST http://127.0.0.1:8085/Sensor?action=Set" in str(e.value)
