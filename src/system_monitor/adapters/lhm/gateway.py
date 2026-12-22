"""The sensor gateway over LibreHardwareMonitor, and the factory the Windows machine uses for it."""

from __future__ import annotations

import threading
from collections.abc import Mapping

from ...application.ports import SensorOptions
from ...domain.errors import NoAccess, SourceOffline
from ...domain.samples import SensorSnapshot
from .client import LhmClient, load_credentials
from .parse import parse_tree


class LhmSensors:
    def __init__(self, client: LhmClient):
        self.client = client

    def read(self) -> SensorSnapshot:
        snapshot = parse_tree(self.client.fetch())
        if not snapshot.sensors:
            raise SourceOffline("LibreHardwareMonitor answered without any fan or temperature")
        return snapshot


class LhmFactory:
    """`SensorFactory` for Windows: LibreHardwareMonitor on the port the settings name, only when the user turned it
    on; otherwise NoAccess (the board's fans and the CPU temperature need administrator rights)."""

    def __init__(self, environ: Mapping[str, str] | None = None, client_type: type[LhmClient] = LhmClient):
        self._environ = environ
        self._client_type = client_type
        self._lock = threading.Lock()
        self._gateways: dict[int, LhmSensors] = {}

    def __call__(self, options: SensorOptions) -> LhmSensors:
        if not options.lhm:
            raise NoAccess("fans and the CPU temperature need LibreHardwareMonitor: turn it on in the settings")
        with self._lock:
            gateway = self._gateways.get(options.lhm_port)
            if gateway is None:
                client = self._client_type(options.lhm_port, load_credentials(self._environ))
                gateway = self._gateways[options.lhm_port] = LhmSensors(client)
            return gateway
