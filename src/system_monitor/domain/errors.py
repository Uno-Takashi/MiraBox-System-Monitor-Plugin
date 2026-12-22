"""Why a reading is missing. Every adapter raises one of these (or lets an unexpected error through, which the
application treats as a source that stopped answering)."""

from __future__ import annotations


class MonitorError(Exception):
    """Base class of the expected failures."""

    caption = "ERROR"  # the few capitals a control shows for it


class NotAvailable(MonitorError):
    """This machine has no such source or sensor (no NVIDIA GPU, no fan, no temperature reading)."""

    caption = "NO SENSOR"


class NoAccess(MonitorError):
    """The value needs a source with administrator rights that the user has not set up (on Windows: board fans
    and the CPU temperature without LibreHardwareMonitor)."""

    caption = "NO ACCESS"


class NotFound(MonitorError):
    """The drive, GPU, network adapter or sensor a setting names is not there (unplugged, renamed)."""

    caption = "NOT FOUND"


class SourceOffline(MonitorError):
    """The source does not answer (LibreHardwareMonitor closed, a driver restarting)."""

    caption = "OFFLINE"


class UnsafeRequest(MonitorError):
    """A request the safety rules forbid (an external source that is not on this computer)."""

    caption = "REFUSED"
