"""LibreHardwareMonitor's local web server as a sensor source (Windows, opt-in): board fans, the CPU and board
temperatures, which need administrator rights and a kernel driver that only LibreHardwareMonitor itself (run by
the user) has. The plugin stays unprivileged and only ever sends `GET http://127.0.0.1:<port>/data.json`
(domain.safety)."""

from .client import LhmClient, load_credentials
from .gateway import LhmFactory, LhmSensors
from .parse import parse_tree

__all__ = ["LhmClient", "LhmFactory", "LhmSensors", "load_credentials", "parse_tree"]
