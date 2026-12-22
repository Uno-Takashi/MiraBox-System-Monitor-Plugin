"""Volumes through psutil: which ones there are, their space, and (through a `DriveStats`) the drive under each.

Space comes from psutil.disk_usage on every platform. Activity, read and write rates and temperature are the
drive's, not the volume's: they come from a platform `DriveStats` (Windows: performance counters and the storage
temperature query; Linux and macOS: `PsutilDriveStats`).
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from ...domain.errors import NotFound
from ...domain.rates import RateMeter
from ...domain.samples import DiskSample, VolumeInfo


@dataclass(frozen=True)
class DriveReading:
    activity: float | None = None
    read_rate: float | None = None
    write_rate: float | None = None
    temperature: float | None = None
    drive: str = ""


class DriveStats(Protocol):
    def stats(self, volume: VolumeInfo, device: str) -> DriveReading:
        """The drive under `volume` (psutil's partition device, such as "/dev/nvme0n1p2" or "C:\\")."""


_LINUX_SKIP_FS = {"squashfs", "tmpfs", "devtmpfs", "overlay", "ramfs", "iso9660", "udf", "efivarfs", "fuse.snapfuse"}
MAC_DATA = "/System/Volumes/Data"


def _windows_name(mountpoint: str) -> str:
    return mountpoint.rstrip("\\/") or mountpoint


class PsutilDisks:
    """The local volumes of `platform` ("windows", "macos", "linux") and their space."""

    cache_seconds = 10.0  # the volume list is read again at most this often

    def __init__(
        self,
        platform: str,
        ps: Any = None,
        drive_stats: DriveStats | None = None,
        environ: dict[str, str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        if ps is None:
            import psutil as ps
        self._ps = ps
        self.platform = platform
        self._stats = drive_stats
        self._environ = os.environ if environ is None else environ
        self._clock = clock
        self._cache: tuple[float, list[tuple[VolumeInfo, str]]] | None = None

    # --- the volume list ---
    def _keep(self, p: Any) -> VolumeInfo | None:
        mount, opts, fstype = p.mountpoint, p.opts or "", p.fstype or ""
        if self.platform == "windows":
            if "cdrom" in opts or not fstype:
                return None
            system = self._environ.get("SystemDrive", "C:").rstrip("\\").upper() + "\\"
            return VolumeInfo(mount, _windows_name(mount), mount.upper() == system)
        if self.platform == "macos":
            if mount == MAC_DATA:
                return VolumeInfo(mount, "System", True)
            if mount.startswith("/Volumes/"):
                return VolumeInfo(mount, mount[len("/Volumes/") :])
            return None  # "/" (the sealed system volume shares its space with Data) and the other system volumes
        if self.platform == "linux":
            if fstype in _LINUX_SKIP_FS or p.device.startswith("/dev/loop") or mount.startswith("/snap/"):
                return None
            return VolumeInfo(mount, mount, mount == "/")
        return VolumeInfo(mount, mount)

    def _list(self) -> list[tuple[VolumeInfo, str]]:
        now = self._clock()
        if self._cache is not None and now - self._cache[0] < self.cache_seconds:
            return self._cache[1]
        found: dict[str, tuple[VolumeInfo, str]] = {}
        devices: dict[str, str] = {}  # Linux bind mounts repeat a device: keep its shortest mount point
        for p in self._ps.disk_partitions(all=False):
            volume = self._keep(p)
            if volume is None or volume.id in found:
                continue
            if self.platform == "linux":
                other = devices.get(p.device)
                if other is not None:
                    if len(other) <= len(volume.id):
                        continue
                    del found[other]
                devices[p.device] = volume.id
            found[volume.id] = (volume, p.device)
        listed = sorted(found.values(), key=lambda vd: (not vd[0].system, vd[0].name.lower()))
        self._cache = (now, listed)
        return listed

    def volumes(self) -> list[VolumeInfo]:
        return [v for v, _ in self._list()]

    def _find(self, volume_id: str) -> tuple[VolumeInfo, str]:
        listed = self._list()
        if not listed:
            raise NotFound("no local volume")
        if not volume_id:
            return listed[0]  # the system volume comes first
        for volume, device in listed:
            if volume.id == volume_id:
                return volume, device
        raise NotFound(f"volume {volume_id} is not there")

    # --- reading one ---
    def read(self, volume_id: str) -> DiskSample:
        volume, device = self._find(volume_id)
        try:
            usage = self._ps.disk_usage(volume.id)
        except OSError as e:
            self._cache = None  # it may have gone: list again next time
            raise NotFound(f"volume {volume.id}: {e}") from e
        drive = self._stats.stats(volume, device) if self._stats else DriveReading()
        return DiskSample(
            volume=volume,
            total=int(usage.total),
            free=int(usage.free),
            used_percent=float(usage.percent),
            activity=drive.activity,
            read_rate=drive.read_rate,
            write_rate=drive.write_rate,
            temperature=drive.temperature,
            drive=drive.drive,
        )


# Partitions: NVMe, SD/eMMC, partitioned software RAID, network and loop devices put "p" before the partition
# number; SCSI/SATA, IDE, virtio and Xen disks append it to the disk's letters. Anything else (md0, mmcblk0, dm-0:
# whole devices) is its own name.
_LINUX_PARTITION = re.compile(r"^(nvme\d+n\d+|mmcblk\d+|md\d+|nbd\d+|loop\d+)p\d+$|^((?:s|h|v|xv)d[a-z]+)\d+$")
_MAC_DISK = re.compile(r"^(disk\d+)")
# psutil's per-disk list on Linux also has RAM disks, loop, optical, network, software RAID and device-mapper
# devices: none is a drive of its own (the last ones are stacked on the real drives, whose counters have it all).
_NOT_A_DRIVE = re.compile(r"^(?:ram|zram|loop|sr|fd|nbd|md|dm-)\d+$")


def disk_key(device: str) -> str:
    """psutil's per-disk counter name for a partition device: /dev/nvme0n1p2 -> nvme0n1, /dev/sda1 -> sda,
    /dev/disk3s1s1 -> disk3, /dev/md0 -> md0."""
    name = device.rsplit("/", 1)[-1]
    m = _LINUX_PARTITION.match(name)
    if m:
        return m.group(1) or m.group(2)
    m = _MAC_DISK.match(name)
    return m.group(1) if m else name


def _drives(counters: dict[str, Any]) -> list[Any]:
    """The counters of the physical drives: not the partitions Linux lists next to their disk (counted twice
    otherwise), nor the devices of `_NOT_A_DRIVE`."""
    return [
        c
        for name, c in counters.items()
        if not _NOT_A_DRIVE.match(name) and (disk_key(name) == name or disk_key(name) not in counters)
    ]


class PsutilDriveStats:
    """Drive activity and rates from psutil.disk_io_counters (Linux, macOS).

    Linux reports busy time, so activity is exact. macOS reports read and write time; their sum over the interval
    is used, capped at 100 % (an approximation). The drive is matched by the partition's name, then by the device
    a symbolic link names (LVM and LUKS volumes: /dev/mapper/x -> /dev/dm-0). When it cannot be matched (APFS
    volumes live on a synthesised disk), the counters of all physical drives together are used.

    Several volumes can live on one drive (or on the "all drives" fallback), each read by its own sampler: a reading
    is shared for `min_interval` seconds, so a second volume read right after the first does not get a rate over a
    few microseconds (0, or a spike).
    """

    min_interval = 0.5

    def __init__(
        self,
        ps: Any = None,
        clock: Callable[[], float] = time.monotonic,
        resolve: Callable[[str], str] = os.path.realpath,
    ):
        if ps is None:
            import psutil as ps
        self._ps = ps
        self._clock = clock
        self._resolve = resolve
        self._rates = RateMeter()
        self._lock = threading.Lock()  # the disk samplers read from several threads
        self._last: dict[str, tuple[float, DriveReading]] = {}

    def _names(self, device: str) -> Iterator[str]:
        yield device.rsplit("/", 1)[-1]
        try:  # only when the partition's own name did not match
            yield self._resolve(device).rsplit("/", 1)[-1]
        except (OSError, ValueError):  # not a path on this system
            pass

    def _match(self, counters: dict[str, Any], device: str) -> tuple[str, list[Any]]:
        for name in self._names(device):
            for key in (disk_key(name), name):
                if key in counters:
                    return key, [counters[key]]
        return "*", _drives(counters)

    def stats(self, volume: VolumeInfo, device: str) -> DriveReading:
        try:
            counters = self._ps.disk_io_counters(perdisk=True) or {}
        except Exception:  # no counters (some containers)
            return DriveReading()
        key, values = self._match(counters, device)
        if not values:
            return DriveReading()
        with self._lock:
            now = self._clock()
            last = self._last.get(key)
            if last is not None and 0 <= now - last[0] < self.min_interval:
                return last[1]
            read = self._rates.rate(f"{key}:r", sum(v.read_bytes for v in values), now)
            write = self._rates.rate(f"{key}:w", sum(v.write_bytes for v in values), now)
            busy = self._rates.rate(f"{key}:busy", sum(_busy_ms(v) for v in values), now)
            activity = None if busy is None else max(0.0, min(100.0, busy / 10.0 / len(values)))
            reading = DriveReading(activity=activity, read_rate=read, write_rate=write)
            self._last[key] = (now, reading)
            return reading


def _busy_ms(counter: Any) -> float:
    busy = getattr(counter, "busy_time", None)
    if busy is not None:
        return float(busy)
    return float(getattr(counter, "read_time", 0) + getattr(counter, "write_time", 0))
