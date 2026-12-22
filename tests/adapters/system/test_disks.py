"""PsutilDisks (adapters/system/disks.py): which volumes there are on each platform, their order and space, the
volume list's cache, and the drive figures a DriveStats adds; disk_key."""

import os
from collections import namedtuple

import psutil
import pytest

from system_monitor.adapters.system import PsutilDisks
from system_monitor.adapters.system.disks import DriveReading, disk_key
from system_monitor.domain.errors import NotFound
from system_monitor.domain.samples import DiskSample, VolumeInfo

part = namedtuple("sdiskpart", "device mountpoint fstype opts")  # psutil's partition
usage = namedtuple("sdiskusage", "total used free percent")


class FakePsutil:
    """disk_partitions answers `partitions`; disk_usage answers `usages[path]` and raises OSError for the others."""

    def __init__(self, partitions: list[part], usages: dict[str, usage] | None = None):
        self.partitions = partitions
        self.usages = usages or {}
        self.listed = 0
        self.all_flags: list[bool] = []

    def disk_partitions(self, all: bool = False) -> list[part]:
        self.listed += 1
        self.all_flags.append(all)
        return list(self.partitions)

    def disk_usage(self, path: str) -> usage:
        if path not in self.usages:
            raise FileNotFoundError(2, "The system cannot find the path specified", path)
        return self.usages[path]


class Clock:
    def __init__(self, now: float = 100.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


# --- Windows ---
WINDOWS = [
    part("C:\\", "C:\\", "NTFS", "rw,fixed"),
    part("E:\\", "E:\\", "NTFS", "rw,fixed"),
    part("d:\\", "d:\\", "NTFS", "rw,fixed"),
    part("F:\\", "F:\\", "CDFS", "ro,cdrom"),  # an optical drive with a disc
    part("G:\\", "G:\\", "", "cdrom"),  # an empty optical drive
    part("H:\\", "H:\\", "", "rw,removable"),  # a card reader without a card: no file system
    part("I:\\", "I:\\", "exFAT", "rw,removable"),  # a USB stick
]


def test_windows_fixed_and_removable_volumes_system_first():
    disks = PsutilDisks("windows", FakePsutil(WINDOWS), environ={"SystemDrive": "C:"})
    assert disks.volumes() == [
        VolumeInfo("C:\\", "C:", True),
        VolumeInfo("d:\\", "d:"),
        VolumeInfo("E:\\", "E:"),
        VolumeInfo("I:\\", "I:"),
    ]


@pytest.mark.parametrize("system_drive", ["E:", "e:", "E:\\"])
def test_windows_system_drive_from_the_environment(system_drive):
    disks = PsutilDisks("windows", FakePsutil(WINDOWS), environ={"SystemDrive": system_drive})
    volumes = disks.volumes()
    assert volumes[0] == VolumeInfo("E:\\", "E:", True)
    assert [v.system for v in volumes] == [True, False, False, False]


def test_windows_system_drive_defaults_to_c():
    disks = PsutilDisks("windows", FakePsutil(WINDOWS), environ={})
    assert disks.volumes()[0] == VolumeInfo("C:\\", "C:", True)


def test_windows_folder_mount_names_lose_the_trailing_separator():
    folder = part("C:\\Mount\\Archive\\", "C:\\Mount\\Archive\\", "NTFS", "rw,fixed")
    disks = PsutilDisks("windows", FakePsutil([folder]), environ={"SystemDrive": "C:"})
    assert disks.volumes() == [VolumeInfo("C:\\Mount\\Archive\\", "C:\\Mount\\Archive")]


def test_windows_reads_the_real_environment_by_default(monkeypatch):
    monkeypatch.setenv("SystemDrive", "E:")
    disks = PsutilDisks("windows", FakePsutil(WINDOWS))
    assert disks._environ is os.environ
    assert disks.volumes()[0].id == "E:\\"


# --- macOS ---
MACOS = [
    part("/dev/disk3s1s1", "/", "apfs", "ro,local,rootfs,dovolfs,journaled,multilabel"),  # the sealed system
    part("devfs", "/dev", "devfs", "rw,local,dontbrowse,multilabel"),
    part("/dev/disk3s6", "/System/Volumes/VM", "apfs", "rw,local,dovolfs,dontbrowse,journaled,multilabel,noatime"),
    part("/dev/disk3s2", "/System/Volumes/Preboot", "apfs", "rw,local,dovolfs,dontbrowse,journaled,multilabel"),
    part("/dev/disk3s4", "/System/Volumes/Update", "apfs", "rw,local,dovolfs,dontbrowse,journaled,multilabel"),
    part("/dev/disk1s2", "/System/Volumes/xarts", "apfs", "rw,local,dovolfs,dontbrowse,journaled,multilabel"),
    part("/dev/disk1s1", "/System/Volumes/iSCPreboot", "apfs", "rw,local,dovolfs,dontbrowse,journaled"),
    part("/dev/disk1s3", "/System/Volumes/Hardware", "apfs", "rw,local,dovolfs,dontbrowse,journaled,multilabel"),
    part("/dev/disk3s5", "/System/Volumes/Data", "apfs", "rw,local,rootfs,dovolfs,journaled,multilabel"),
    part("/dev/disk5s1", "/Volumes/T7 Shield", "apfs", "rw,local,nodev,nosuid,journaled,noowners"),
    part("/dev/disk4s2", "/Volumes/backup", "hfs", "rw,local,nodev,nosuid,journaled,noowners"),
]


def test_macos_data_volume_is_the_system_and_external_volumes_follow():
    disks = PsutilDisks("macos", FakePsutil(MACOS))
    assert disks.volumes() == [
        VolumeInfo("/System/Volumes/Data", "System", True),
        VolumeInfo("/Volumes/backup", "backup"),
        VolumeInfo("/Volumes/T7 Shield", "T7 Shield"),
    ]


# --- Linux ---
WSL_BIND = (
    "/mnt/wsl/docker-desktop-bind-mounts/Ubuntu-24.04/b0c9e912505f6fee68260bb026bbab0607c400a543a70644a0d3f4c75f14"
)
LINUX = [  # what psutil lists in WSL 2 with Docker Desktop, plus a desktop's usual extras
    part("/dev/sdc", "/", "ext4", "rw,relatime,discard,errors=remount-ro,data=ordered"),
    part("/dev/sdc", "/mnt/wslg/distro", "ext4", "ro,relatime,discard,errors=remount-ro,data=ordered"),
    part("/dev/loop0", "/mnt/wsl/docker-desktop/cli-tools", "iso9660", "ro,relatime,nojoliet,check=s,map=n"),
    part("/dev/sdc", WSL_BIND, "ext4", "rw,relatime,discard,errors=remount-ro,data=ordered"),
    part("/dev/nvme0n1p1", "/boot/efi", "vfat", "rw,relatime,fmask=0077,dmask=0077"),
    part("/dev/loop5", "/snap/core22/1722", "squashfs", "ro,nodev,relatime"),
    part("/dev/sdd1", "/snap/hello/data", "ext4", "rw"),  # anything under /snap/
    part("/dev/loop9", "/media/iso", "ext4", "ro"),  # a loop device, whatever its file system
    part("tmpfs", "/run/user/1000", "tmpfs", "rw,nosuid,nodev"),
    part("overlay", "/var/lib/docker/overlay2/abc/merged", "overlay", "rw"),
    part("/dev/sr0", "/media/cdrom", "udf", "ro"),
    part("efivarfs", "/sys/firmware/efi/efivars", "efivarfs", "rw"),
    part("/dev/fuse", "/home/me/.snap", "fuse.snapfuse", "ro"),
    part("/dev/sdb1", "/mnt/Data/projects", "ext4", "rw"),  # a bind mount listed before the real one
    part("/dev/sdb1", "/mnt/Data", "ext4", "rw"),
    part("/dev/sdb1", "/mnt/Data/photos", "ext4", "rw"),
    part("/dev/sde1", "/mnt/usb", "exfat", "rw"),
    part("/dev/sde1", "/mnt/usb", "exfat", "rw"),  # the same mount point twice (mounted over itself)
]


def test_linux_skips_pseudo_file_systems_loop_and_snap_and_keeps_one_mount_point_per_device():
    disks = PsutilDisks("linux", FakePsutil(LINUX))
    assert disks.volumes() == [
        VolumeInfo("/", "/", True),
        VolumeInfo("/boot/efi", "/boot/efi"),
        VolumeInfo("/mnt/Data", "/mnt/Data"),
        VolumeInfo("/mnt/usb", "/mnt/usb"),
    ]
    assert disks._list()[2] == (VolumeInfo("/mnt/Data", "/mnt/Data"), "/dev/sdb1")


def test_linux_without_a_root_volume_reads_the_first_by_name():
    ps = FakePsutil([part("/dev/sdb1", "/srv", "xfs", "rw"), part("/dev/sda1", "/home", "ext4", "rw")])
    ps.usages["/home"] = usage(10, 4, 6, 40.0)
    disks = PsutilDisks("linux", ps)
    assert [v.system for v in disks.volumes()] == [False, False]
    assert disks.read("").volume == VolumeInfo("/home", "/home")


def test_other_systems_list_every_partition_by_name():
    ps = FakePsutil([part("/dev/ada0p2", "/", "ufs", "rw"), part("/dev/ada1p1", "/Backup", "ufs", "rw")])
    disks = PsutilDisks("freebsd", ps)
    assert disks.volumes() == [VolumeInfo("/", "/"), VolumeInfo("/Backup", "/Backup")]
    assert ps.all_flags == [False]  # only physical devices


# --- reading ---
C = VolumeInfo("C:\\", "C:", True)
E = VolumeInfo("E:\\", "E:")
USAGES = {"C:\\": usage(2047 * 10**9, 1257 * 10**9, 790 * 10**9, 61.4), "E:\\": usage(3000 * 10**9, 1014, 1986, 33.8)}


class RecordingStats:
    def __init__(self, reading: DriveReading):
        self.reading = reading
        self.calls: list[tuple[VolumeInfo, str]] = []

    def stats(self, volume: VolumeInfo, device: str) -> DriveReading:
        self.calls.append((volume, device))
        return self.reading


def windows(stats=None, clock=None, partitions=WINDOWS) -> tuple[PsutilDisks, FakePsutil]:
    ps = FakePsutil(partitions, dict(USAGES))
    return PsutilDisks("windows", ps, stats, {"SystemDrive": "C:"}, clock or Clock()), ps


def test_read_the_system_volume_by_default():
    disks, _ = windows()
    assert disks.read("") == DiskSample(C, total=2047 * 10**9, free=790 * 10**9, used_percent=61.4)


def test_read_a_volume_by_id():
    disks, _ = windows()
    sample = disks.read("E:\\")
    assert sample.volume == E and sample.total == 3000 * 10**9 and sample.free == 1986 and sample.used_percent == 33.8
    assert type(sample.total) is int and type(sample.used_percent) is float


def test_drive_figures_come_from_the_drive_stats():
    reading = DriveReading(activity=6.0, read_rate=0.8e6, write_rate=1.2e6, temperature=37.0, drive="Micron_3500")
    stats = RecordingStats(reading)
    disks, _ = windows(stats)
    assert disks.read("C:\\") == DiskSample(C, 2047 * 10**9, 790 * 10**9, 61.4, 6.0, 0.8e6, 1.2e6, 37.0, "Micron_3500")
    assert stats.calls == [(C, "C:\\")]  # the volume and psutil's device


def test_without_drive_stats_the_drive_figures_are_unknown():
    disks, _ = windows()
    sample = disks.read("C:\\")
    assert (sample.activity, sample.read_rate, sample.write_rate, sample.temperature, sample.drive) == (
        None,
        None,
        None,
        None,
        "",
    )


def test_an_unknown_volume_is_not_found():
    disks, _ = windows()
    with pytest.raises(NotFound, match="Z:"):
        disks.read("Z:\\")


def test_no_volume_at_all():
    disks, _ = windows(partitions=[])
    assert disks.volumes() == []
    with pytest.raises(NotFound, match="no local volume"):
        disks.read("")


def test_a_volume_that_cannot_be_read_is_not_found_and_the_list_is_read_again():
    stats = RecordingStats(DriveReading())
    disks, ps = windows(stats)
    disks.volumes()
    del ps.usages["E:\\"]  # unplugged since the list was read
    with pytest.raises(NotFound, match="E:") as caught:
        disks.read("E:\\")
    assert isinstance(caught.value.__cause__, OSError)
    assert stats.calls == []  # the drive is not asked
    ps.partitions = [p for p in WINDOWS if p.mountpoint != "E:\\"]
    assert E not in disks.volumes()  # listed again although the cache had not expired
    assert ps.listed == 2


def test_the_volume_list_is_cached_for_ten_seconds():
    clock = Clock(100.0)
    disks, ps = windows(clock=clock)
    first = disks.volumes()
    disks.read("")
    clock.now = 109.9
    assert disks.volumes() == first and ps.listed == 1
    ps.partitions = WINDOWS + [part("J:\\", "J:\\", "NTFS", "rw,fixed")]
    with pytest.raises(NotFound):  # plugged in, but not listed yet
        disks.read("J:\\")
    clock.now = 110.0
    assert disks.volumes()[-1] == VolumeInfo("J:\\", "J:") and ps.listed == 2
    clock.now = 115.0
    disks.volumes()
    assert ps.listed == 2


def test_the_real_psutil_and_clock_by_default():
    disks = PsutilDisks("linux")
    assert disks._ps is psutil and disks.platform == "linux" and disks._stats is None


# --- disk_key ---
@pytest.mark.parametrize(
    ("device", "key"),
    [
        ("/dev/nvme0n1p2", "nvme0n1"),
        ("/dev/nvme1n1", "nvme1n1"),
        ("/dev/sda1", "sda"),
        ("/dev/sdab12", "sdab"),
        ("/dev/sda", "sda"),
        ("/dev/vda3", "vda"),
        ("/dev/xvda1", "xvda"),
        ("/dev/hdb2", "hdb"),
        ("/dev/mmcblk0p2", "mmcblk0"),
        ("/dev/mmcblk0", "mmcblk0"),  # a whole SD card is its own disk
        ("/dev/md0", "md0"),  # software RAID: a whole device
        ("/dev/md127p1", "md127"),
        ("/dev/nbd0p1", "nbd0"),
        ("/dev/loop0p1", "loop0"),
        ("/dev/dm-0", "dm-0"),
        ("/dev/mapper/vg-root", "vg-root"),
        ("/dev/disk3s1s1", "disk3"),
        ("/dev/disk0s2", "disk0"),
        ("/dev/disk4", "disk4"),
        ("sdb2", "sdb"),
        ("C:\\", "C:\\"),
    ],
)
def test_disk_key(device, key):
    assert disk_key(device) == key
