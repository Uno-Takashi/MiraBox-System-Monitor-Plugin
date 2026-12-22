"""PsutilDriveStats (adapters/system/disks.py): the drive under a volume, its activity and its rates on Linux and
macOS, from psutil.disk_io_counters with a fake clock."""

import os
from collections import namedtuple

import psutil
import pytest

from system_monitor.adapters.system import PsutilDriveStats
from system_monitor.adapters.system.disks import DriveReading
from system_monitor.domain.samples import VolumeInfo

MB = 10**6
# psutil's counters: Linux has busy_time (ms the device was busy); macOS has only the time spent reading and writing.
linux_io = namedtuple(
    "sdiskio",
    "read_count write_count read_bytes write_bytes read_time write_time read_merged_count write_merged_count busy_time",
)
mac_io = namedtuple("sdiskio", "read_count write_count read_bytes write_bytes read_time write_time")


def lx(read_bytes: float, write_bytes: float, busy_ms: float, read_ms: float = 0, write_ms: float = 0) -> linux_io:
    return linux_io(0, 0, read_bytes, write_bytes, read_ms, write_ms, 0, 0, busy_ms)


def mac(read_bytes: float, write_bytes: float, read_ms: float, write_ms: float) -> mac_io:
    return mac_io(0, 0, read_bytes, write_bytes, read_ms, write_ms)


class FakePsutil:
    def __init__(self, counters: object):
        self.counters = counters
        self.calls: list[bool] = []

    def disk_io_counters(self, perdisk: bool = False) -> object:
        self.calls.append(perdisk)
        if isinstance(self.counters, Exception):
            raise self.counters
        return self.counters


class Clock:
    def __init__(self, now: float = 50.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


ROOT = VolumeInfo("/", "/", True)
HOME = VolumeInfo("/home", "/home")
DATA = VolumeInfo("/System/Volumes/Data", "System", True)


def make(counters: object, resolve=lambda path: path) -> tuple[PsutilDriveStats, FakePsutil, Clock]:
    ps, clock = FakePsutil(counters), Clock()
    return PsutilDriveStats(ps, clock, resolve), ps, clock


def test_the_matched_drive_busy_time_and_rates():
    stats, ps, clock = make({"nvme0n1": lx(1000 * MB, 500 * MB, 10_000), "nvme0n1p2": lx(0, 0, 0), "sda": lx(0, 0, 0)})
    assert stats.stats(ROOT, "/dev/nvme0n1p2") == DriveReading()  # nothing to compare with yet
    assert ps.calls == [True]
    ps.counters = {"nvme0n1": lx(1100 * MB, 550 * MB, 10_250), "nvme0n1p2": lx(9e12, 9e12, 9e9), "sda": lx(0, 0, 0)}
    clock.now += 1.0
    assert stats.stats(ROOT, "/dev/nvme0n1p2") == DriveReading(activity=25.0, read_rate=100 * MB, write_rate=50 * MB)


def test_busy_time_wins_over_read_and_write_time():
    stats, ps, clock = make({"sda": lx(0, 0, 0, read_ms=0, write_ms=0)})
    stats.stats(ROOT, "/dev/sda1")
    ps.counters = {"sda": lx(0, 0, 400, read_ms=3000, write_ms=3000)}  # queued requests overlap: busy is exact
    clock.now += 2.0
    assert stats.stats(ROOT, "/dev/sda1").activity == 20.0


def test_macos_read_and_write_time_capped_at_100():
    stats, ps, clock = make({"disk0": mac(0, 0, 1000, 1000)})
    stats.stats(DATA, "/dev/disk0s2")
    ps.counters = {"disk0": mac(80 * MB, 20 * MB, 1300, 1200)}
    clock.now += 1.0
    assert stats.stats(DATA, "/dev/disk0s2") == DriveReading(activity=50.0, read_rate=80 * MB, write_rate=20 * MB)
    ps.counters = {"disk0": mac(80 * MB, 20 * MB, 3300, 3200)}  # 4 s of reads and writes in 1 s
    clock.now += 1.0
    assert stats.stats(DATA, "/dev/disk0s2").activity == 100.0


def test_a_counter_without_any_time():
    io = namedtuple("sdiskio", "read_count write_count read_bytes write_bytes")
    stats, ps, clock = make({"disk0": io(0, 0, 0, 0)})
    stats.stats(DATA, "/dev/disk0s1")
    ps.counters = {"disk0": io(0, 0, 4 * MB, 0)}
    clock.now += 1.0
    assert stats.stats(DATA, "/dev/disk0s1") == DriveReading(activity=0.0, read_rate=4 * MB, write_rate=0.0)


def test_apfs_volumes_use_every_drive_together():
    """The system volume lives on a synthesised APFS disk (disk3) that psutil does not list."""
    stats, ps, clock = make({"disk0": mac(0, 0, 0, 0), "disk4": mac(0, 0, 0, 0)})
    stats.stats(DATA, "/dev/disk3s1s1")
    ps.counters = {"disk0": mac(30 * MB, 10 * MB, 600, 200), "disk4": mac(10 * MB, 0, 0, 0)}
    clock.now += 1.0
    assert stats.stats(DATA, "/dev/disk3s1s1") == DriveReading(activity=40.0, read_rate=40 * MB, write_rate=10 * MB)


def test_the_fallback_counts_each_physical_drive_once():
    """Linux lists partitions next to their disk, and RAM, loop, RAID and device-mapper devices stacked on them:
    summing everything would count the same bytes two or three times."""
    zero = {
        name: lx(0, 0, 0)
        for name in ("ram0", "zram0", "loop0", "sr0", "md0", "dm-0", "nbd0", "fd0", "sda", "sda1", "sda2")
    }
    zero |= {"nvme0n1": lx(0, 0, 0), "nvme0n1p1": lx(0, 0, 0), "mmcblk0": lx(0, 0, 0), "sdz1": lx(0, 0, 0)}
    stats, ps, clock = make(zero)
    assert stats.stats(ROOT, "rpool/ROOT/ubuntu") == DriveReading()  # a ZFS dataset: no drive of its own
    busy = dict(zero)
    for name in busy:
        busy[name] = lx(7 * MB, 7 * MB, 700)  # every device moved the same: only real drives may count
    busy |= {"sda": lx(1 * MB, 0, 100), "nvme0n1": lx(2 * MB, 4 * MB, 200), "mmcblk0": lx(0, 0, 0)}
    ps.counters = busy
    clock.now += 1.0
    # sda, nvme0n1, mmcblk0 and sdz1 (a partition whose disk is not listed)
    assert stats.stats(ROOT, "rpool/ROOT/ubuntu") == DriveReading(
        activity=(100 + 200 + 0 + 700) / 10 / 4, read_rate=10 * MB, write_rate=11 * MB
    )


def test_lvm_and_luks_volumes_are_matched_through_their_link():
    links = {"/dev/mapper/ubuntu--vg-ubuntu--lv": "/dev/dm-0"}
    stats, ps, clock = make({"dm-0": lx(0, 0, 0), "sda": lx(0, 0, 0)}, resolve=lambda path: links.get(path, path))
    stats.stats(ROOT, "/dev/mapper/ubuntu--vg-ubuntu--lv")
    ps.counters = {"dm-0": lx(3 * MB, 1 * MB, 120), "sda": lx(50 * MB, 50 * MB, 900)}
    clock.now += 1.0
    assert stats.stats(ROOT, "/dev/mapper/ubuntu--vg-ubuntu--lv") == DriveReading(12.0, 3 * MB, 1 * MB)


def test_links_are_followed_only_when_the_name_does_not_match():
    followed: list[str] = []

    def resolve(path: str) -> str:
        followed.append(path)
        return path

    stats, _, _ = make({"sda": lx(0, 0, 0)}, resolve=resolve)
    stats.stats(ROOT, "/dev/sda1")
    assert followed == []
    stats.stats(HOME, "/dev/mapper/vg-home")
    assert followed == ["/dev/mapper/vg-home"]


@pytest.mark.parametrize("device", ["/dev/md0", "/dev/mmcblk0"])
def test_whole_devices_are_their_own_drive(device):
    name = device.rsplit("/", 1)[-1]
    stats, ps, clock = make({name: lx(0, 0, 0), "sda": lx(0, 0, 0)})
    stats.stats(ROOT, device)
    ps.counters = {name: lx(1 * MB, 0, 50), "sda": lx(9 * MB, 9 * MB, 900)}
    clock.now += 1.0
    assert stats.stats(ROOT, device) == DriveReading(5.0, 1 * MB, 0.0)


def test_a_partition_whose_disk_is_not_listed_is_its_own_drive():
    stats, ps, clock = make({"md0p1": lx(0, 0, 0), "sda": lx(0, 0, 0)})
    stats.stats(ROOT, "/dev/md0p1")
    ps.counters = {"md0p1": lx(2 * MB, 0, 10), "sda": lx(9 * MB, 9 * MB, 900)}
    clock.now += 1.0
    assert stats.stats(ROOT, "/dev/md0p1") == DriveReading(1.0, 2 * MB, 0.0)


def test_a_device_that_is_no_path_falls_back_to_every_drive():
    def resolve(path: str) -> str:
        raise ValueError("embedded null byte")

    stats, ps, clock = make({"sda": lx(0, 0, 0)}, resolve=resolve)
    stats.stats(ROOT, "weird\0device")
    ps.counters = {"sda": lx(1 * MB, 0, 10)}
    clock.now += 1.0
    assert stats.stats(ROOT, "weird\0device") == DriveReading(1.0, 1 * MB, 0.0)


def test_volumes_on_one_drive_share_a_reading():
    """Two keys showing / and /home (both on nvme0n1), read by their own samplers a few microseconds apart."""
    stats, ps, clock = make({"nvme0n1": lx(0, 0, 0)})
    clock.now = 50.0
    stats.stats(ROOT, "/dev/nvme0n1p2")
    clock.now = 50.0001
    assert stats.stats(HOME, "/dev/nvme0n1p3") == DriveReading()
    ps.counters = {"nvme0n1": lx(10 * MB, 0, 300)}
    clock.now = 51.0
    first = stats.stats(ROOT, "/dev/nvme0n1p2")
    assert first == DriveReading(30.0, 10 * MB, 0.0)
    ps.counters = {"nvme0n1": lx(10 * MB + 4096, 0, 301)}  # one more block, 0.1 ms later: not a rate to show
    clock.now = 51.0001
    assert stats.stats(HOME, "/dev/nvme0n1p3") is first
    clock.now = 51.4
    assert stats.stats(HOME, "/dev/nvme0n1p3") is first
    ps.counters = {"nvme0n1": lx(20 * MB, 0, 500)}
    clock.now = 51.5  # 0.5 s after the last reading: a new one, over that whole interval
    assert stats.stats(HOME, "/dev/nvme0n1p3") == DriveReading(pytest.approx(40.0), pytest.approx(20 * MB), 0.0)


def test_readings_are_shared_per_drive_not_across_drives():
    stats, ps, clock = make({"nvme0n1": lx(0, 0, 0), "sda": lx(0, 0, 0)})
    stats.stats(ROOT, "/dev/nvme0n1p2")
    stats.stats(HOME, "/dev/sda1")
    ps.counters = {"nvme0n1": lx(1 * MB, 0, 100), "sda": lx(2 * MB, 0, 200)}
    clock.now += 1.0
    assert stats.stats(ROOT, "/dev/nvme0n1p2") == DriveReading(10.0, 1 * MB, 0.0)
    assert stats.stats(HOME, "/dev/sda1") == DriveReading(20.0, 2 * MB, 0.0)


def test_a_counter_that_went_backwards_restarts_the_rates():
    stats, ps, clock = make({"sda": lx(500 * MB, 500 * MB, 9000)})
    stats.stats(ROOT, "/dev/sda1")
    ps.counters = {"sda": lx(1 * MB, 1 * MB, 10)}  # the drive was reset
    clock.now += 1.0
    assert stats.stats(ROOT, "/dev/sda1") == DriveReading()


@pytest.mark.parametrize(
    "counters", [RuntimeError("couldn't find any physical disk"), None, {}, {"loop0": lx(0, 0, 0)}]
)
def test_no_counters(counters):
    stats, _, _ = make(counters)
    assert stats.stats(ROOT, "/dev/sda1") == DriveReading()


def test_the_real_psutil_and_path_resolution_by_default():
    stats = PsutilDriveStats()
    assert stats._ps is psutil and stats._resolve is os.path.realpath
