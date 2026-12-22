"""LhmSensors and LhmFactory (adapters/lhm/gateway.py): the sensor gateway over the client, and the factory the
Windows machine uses (only when the user turned LibreHardwareMonitor on, one gateway per port)."""

import json
import threading
from pathlib import Path

import pytest

from system_monitor.adapters.lhm import LhmClient, LhmFactory, LhmSensors
from system_monitor.adapters.lhm.client import FILE_ENV, PASSWORD_ENV, USER_ENV
from system_monitor.application.ports import SensorOptions
from system_monitor.domain.errors import NoAccess, SourceOffline
from system_monitor.domain.samples import CPU_TEMPERATURE

TREE = json.loads((Path(__file__).parent / "fixtures" / "data-0.9.6.json").read_text(encoding="utf-8"))


class FakeClient:
    """Stands in for LhmClient: records how it was made, answers `tree` (or raises it)."""

    made: list["FakeClient"] = []

    def __init__(self, port: int, credentials: tuple[str, str] | None = None):
        self.port, self.credentials = port, credentials
        self.tree: object = TREE
        self.fetches = 0
        FakeClient.made.append(self)

    def fetch(self) -> object:
        self.fetches += 1
        if isinstance(self.tree, Exception):
            raise self.tree
        return self.tree


@pytest.fixture(autouse=True)
def fresh():
    FakeClient.made = []


def test_the_gateway_reads_the_tree_each_time():
    client = FakeClient(8085)
    sensors = LhmSensors(client)
    snapshot = sensors.read()
    assert snapshot.find(role=CPU_TEMPERATURE).name == "CPU Package" and len(snapshot.sensors) == 19
    sensors.read()
    assert client.fetches == 2


@pytest.mark.parametrize("tree", [{"id": 0, "Text": "Sensor", "Children": []}, [], None])
def test_a_tree_without_fans_or_temperatures_is_offline(tree):
    client = FakeClient(8085)
    client.tree = tree
    with pytest.raises(SourceOffline, match="without any fan or temperature"):
        LhmSensors(client).read()


def test_client_errors_pass_through():
    client = FakeClient(8085)
    client.tree = NoAccess("asks for a password")
    with pytest.raises(NoAccess):
        LhmSensors(client).read()


def test_off_means_no_access():
    factory = LhmFactory({}, FakeClient)
    with pytest.raises(NoAccess, match="LibreHardwareMonitor"):
        factory(SensorOptions(lhm=False, lhm_port=8085))
    assert FakeClient.made == []  # nothing is made, nothing is read


def test_one_gateway_per_port():
    factory = LhmFactory({USER_ENV: "admin", PASSWORD_ENV: "s3cret"}, FakeClient)
    a = factory(SensorOptions(lhm=True))
    assert factory(SensorOptions(lhm=True, lhm_port=8085)) is a
    b = factory(SensorOptions(lhm=True, lhm_port=9000))
    assert b is not a and isinstance(b, LhmSensors)
    assert [(c.port, c.credentials) for c in FakeClient.made] == [
        (8085, ("admin", "s3cret")),
        (9000, ("admin", "s3cret")),
    ]
    assert a.client is FakeClient.made[0] and b.client is FakeClient.made[1]


def test_credentials_come_from_the_given_environment(tmp_path):
    path = tmp_path / "lhm.env"
    path.write_text(f"{USER_ENV}=monitor\n{PASSWORD_ENV}=from-file\n", encoding="utf-8")
    LhmFactory({FILE_ENV: str(path)}, FakeClient)(SensorOptions(lhm=True))
    LhmFactory({FILE_ENV: str(tmp_path / "missing.env")}, FakeClient)(SensorOptions(lhm=True))
    assert [c.credentials for c in FakeClient.made] == [("monitor", "from-file"), None]


def test_the_process_environment_and_the_real_client_by_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # no credentials.env here
    monkeypatch.delenv(FILE_ENV, raising=False)
    monkeypatch.setenv(USER_ENV, "proc")
    monkeypatch.setenv(PASSWORD_ENV, "proc-pass")
    gateway = LhmFactory()(SensorOptions(lhm=True, lhm_port=8086))
    assert isinstance(gateway.client, LhmClient)
    assert gateway.client.url == "http://127.0.0.1:8086/data.json" and gateway.client._credentials == (
        "proc",
        "proc-pass",
    )


def test_threads_share_one_gateway():
    factory = LhmFactory({}, FakeClient)
    start = threading.Barrier(8)
    found: list[LhmSensors] = []

    def get() -> None:
        start.wait(5)
        found.append(factory(SensorOptions(lhm=True)))

    threads = [threading.Thread(target=get) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(found) == 8 and len({id(g) for g in found}) == 1 and len(FakeClient.made) == 1
