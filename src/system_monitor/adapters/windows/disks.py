"""The drive under a Windows volume: activity and rates from PDH, model and temperature from the storage query.

PDH's PhysicalDisk instances are named after the disk number and the letters of its volumes ("0 D: E:", "1 C:"),
which maps a volume ("C:\\") to its physical drive (1, `\\\\.\\PhysicalDrive1`). psutil cannot give the activity on
Windows (its busy time is always 0). The instant counter "Current Disk Queue Length" names the instances from the
first read, so the temperature shows before the rate counters have their second collection.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from ...domain.samples import VolumeInfo
from ..system.disks import DriveReading
from .pdh import Counter, CounterSet, load_pdh
from .storage import StorageQuery, load_kernel32

_DISK = "\\PhysicalDisk(*)\\"
DISK_COUNTERS = (
    Counter("idle", _DISK + "% Idle Time", rate=True),
    Counter("read", _DISK + "Disk Read Bytes/sec", rate=True),
    Counter("write", _DISK + "Disk Write Bytes/sec", rate=True),
    Counter("queue", _DISK + "Current Disk Queue Length"),
)

_LETTER = re.compile(r"^([A-Za-z]:)\\?$")


def drive_letter(volume: VolumeInfo, device: str) -> str | None:
    """The drive letter ("C:") of a volume mounted at "C:\\" (its id, else psutil's device); None for a volume
    mounted in a folder."""
    for text in (volume.id, device):
        m = _LETTER.match(text or "")
        if m:
            return m.group(1).upper()
    return None


def find_instance(instances: list[str], letter: str) -> tuple[str, int] | None:
    """The PhysicalDisk instance ("1 C:") holding `letter` and its disk number."""
    for name in instances:
        tokens = name.split()
        if len(tokens) > 1 and tokens[0].isdigit() and letter in (t.upper() for t in tokens[1:]):
            return name, int(tokens[0])
    return None


class WindowsDriveStats:
    """A `DriveStats` for `PsutilDisks("windows")`. Never raises: what cannot be read is None."""

    def __init__(
        self,
        counters: CounterSet | None = None,
        storage: StorageQuery | None = None,
        pdh_loader: Callable[[], Any] = load_pdh,
        kernel32_loader: Callable[[], Any] = load_kernel32,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._counters = counters if counters is not None else CounterSet(DISK_COUNTERS, pdh_loader, clock)
        self._storage = storage if storage is not None else StorageQuery(kernel32_loader, clock)
        self._disks: dict[str, tuple[str, int]] = {}  # letter -> the last instance seen for it

    def stats(self, volume: VolumeInfo, device: str) -> DriveReading:
        letter = drive_letter(volume, device)
        if letter is None:
            return DriveReading()
        try:
            values = self._counters.read()
        except Exception:  # fail soft
            values = {}
        names = {name for counter in values.values() for name in counter}
        found = find_instance(sorted(names), letter)
        if found is not None:
            self._disks[letter] = found
        else:
            found = self._disks.get(letter)  # PDH failed this time: keep the drive for the temperature
        if found is None:
            return DriveReading()
        instance, number = found
        idle = values.get("idle", {}).get(instance)
        try:
            info = self._storage.read(number)
        except Exception:  # fail soft
            info = None
        return DriveReading(
            activity=None if idle is None else max(0.0, min(100.0, 100.0 - idle)),
            read_rate=values.get("read", {}).get(instance),
            write_rate=values.get("write", {}).get(instance),
            temperature=info.temperature if info else None,
            drive=info.product if info else "",
        )
