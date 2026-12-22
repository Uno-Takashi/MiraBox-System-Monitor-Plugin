"""The drive under a Windows volume (adapters/windows/disks.py): PDH PhysicalDisk and the storage query, over
fakes, also through PsutilDisks("windows")."""

from collections import namedtuple

from system_monitor.adapters.system.disks import DriveReading, PsutilDisks
from system_monitor.adapters.windows.disks import (
    DISK_COUNTERS,
    WindowsDriveStats,
    drive_letter,
    find_instance,
)
from system_monitor.adapters.windows.pdh import CounterSet
from system_monitor.adapters.windows.storage import DriveInfo, StorageQuery
from system_monitor.domain.samples import VolumeInfo

from .fakes import Clock, Drive, FakeKernel32, FakePdh, device_descriptor, temperature_descriptor

IDLE = "\\PhysicalDisk(*)\\% Idle Time"
READ = "\\PhysicalDisk(*)\\Disk Read Bytes/sec"
WRITE = "\\PhysicalDisk(*)\\Disk Write Bytes/sec"
QUEUE = "\\PhysicalDisk(*)\\Current Disk Queue Length"
NVME = "Micron_3500_MTFDKBA2T0TGD-1BK1AABYY"
HDD = "WDC WD101EFBX-68B0AN0"

C = VolumeInfo("C:\\", "C:", True)
D = VolumeInfo("D:\\", "D:")
E = VolumeInfo("E:\\", "E:")


def pdh() -> FakePdh:
    """The probe: disk 0 (the HDD, D: and E:) busy, disk 1 (the NVMe SSD, C:) at 6 %."""
    instances = ("0 D: E:", "1 C:", "_Total")
    return FakePdh(
        {
            IDLE: dict(zip(instances, (0.4, 94.0, 47.2), strict=True)),
            READ: dict(zip(instances, (12.4e6, 0.8e6, 13.2e6), strict=True)),
            WRITE: dict(zip(instances, (0.0, 1.2e6, 1.2e6), strict=True)),
            QUEUE: dict.fromkeys(instances, 0.0),
        }
    )


def kernel32() -> FakeKernel32:
    return FakeKernel32(
        {
            0: Drive(device_descriptor(HDD), temperature_descriptor([42], warning=65)),
            1: Drive(device_descriptor(NVME), temperature_descriptor([37, 37], 86, 88)),
        }
    )


def make(fake_pdh: FakePdh | None = None, fake_kernel: FakeKernel32 | None = None):
    clock = Clock()
    fake_pdh, fake_kernel = fake_pdh or pdh(), fake_kernel or kernel32()
    stats = WindowsDriveStats(pdh_loader=lambda: fake_pdh, kernel32_loader=lambda: fake_kernel, clock=clock)
    return stats, fake_pdh, fake_kernel, clock


def test_drive_letters():
    assert drive_letter(C, "C:\\") == "C:"
    assert drive_letter(VolumeInfo("e:\\", "e:"), "") == "E:"
    assert drive_letter(VolumeInfo("C:\\Mount\\Data\\", "Data"), "C:\\Mount\\Data\\") is None
    assert drive_letter(VolumeInfo("X", "X"), "F:") == "F:"


def test_instances_map_letters_to_disk_numbers():
    instances = ["_Total", "0 D: E:", "1 C:"]
    assert find_instance(instances, "E:") == ("0 D: E:", 0)
    assert find_instance(instances, "C:") == ("1 C:", 1)
    assert find_instance(instances, "Z:") is None
    assert find_instance(["HarddiskVolume3 C:"], "C:") is None


def test_temperature_and_model_first_then_activity_and_rates():
    stats, _, fake_kernel, clock = make()
    assert stats.stats(C, "C:\\") == DriveReading(temperature=37.0, drive=NVME)
    clock.advance(1)
    assert stats.stats(C, "C:\\") == DriveReading(6.0, 0.8e6, 1.2e6, 37.0, NVME)
    hdd = stats.stats(E, "E:\\")
    assert round(hdd.activity, 1) == 99.6 and hdd.read_rate == 12.4e6 and hdd.temperature == 42.0
    assert hdd.drive == HDD
    assert [o[0] for o in fake_kernel.opened] == ["\\\\.\\PhysicalDrive1", "\\\\.\\PhysicalDrive0"]


def test_activity_is_clamped():
    fake = pdh()
    fake.values[IDLE] = {"0 D: E:": 103.0, "1 C:": -2.0}
    stats, _, _, clock = make(fake)
    stats.stats(C, "C:\\")
    clock.advance(1)
    assert stats.stats(C, "C:\\").activity == 100.0
    assert stats.stats(D, "D:\\").activity == 0.0


def test_the_drive_is_remembered_when_pdh_fails_later():
    stats, fake_pdh, _, clock = make()
    stats.stats(C, "C:\\")
    fake_pdh.collect_status = 0x800007D5
    clock.advance(3)
    assert stats.stats(C, "C:\\") == DriveReading(temperature=37.0, drive=NVME)


def test_nothing_without_pdh_or_a_letter():
    def no_pdh():
        raise OSError("pdh.dll")

    stats = WindowsDriveStats(pdh_loader=no_pdh, kernel32_loader=kernel32, clock=Clock())
    assert stats.stats(C, "C:\\") == DriveReading()
    folder = VolumeInfo("C:\\Mount\\Data\\", "Data")
    assert make()[0].stats(folder, folder.id) == DriveReading()
    assert make()[0].stats(VolumeInfo("Z:\\", "Z:"), "Z:\\") == DriveReading()


def test_failing_parts_fail_soft():
    class Broken:
        def read(self, *args):
            raise ValueError("bug")

    clock = Clock()
    fake = pdh()
    counters = CounterSet(DISK_COUNTERS, lambda: fake, clock)
    stats = WindowsDriveStats(counters=counters, storage=Broken())
    assert stats.stats(C, "C:\\") == DriveReading()
    clock.advance(1)
    assert stats.stats(C, "C:\\") == DriveReading(6.0, 0.8e6, 1.2e6)
    assert WindowsDriveStats(counters=Broken(), storage=Broken()).stats(C, "C:\\") == DriveReading()


def test_through_psutil_disks():
    Partition = namedtuple("Partition", "device mountpoint fstype opts")
    Usage = namedtuple("Usage", "total used free percent")

    class FakePsutil:
        def disk_partitions(self, all=False):
            return [Partition("C:\\", "C:\\", "NTFS", "rw,fixed"), Partition("D:\\", "D:\\", "NTFS", "rw,fixed")]

        def disk_usage(self, path):
            return Usage(2047 << 30, 1257 << 30, 790 << 30, 61.4)

    clock = Clock()
    fake_pdh, fake_kernel = pdh(), kernel32()
    storage = StorageQuery(lambda: fake_kernel, clock)
    stats = WindowsDriveStats(CounterSet(DISK_COUNTERS, lambda: fake_pdh, clock), storage)
    disks = PsutilDisks("windows", FakePsutil(), stats, {"SystemDrive": "C:"}, clock)
    disks.read("")
    clock.advance(1)
    sample = disks.read("")
    assert sample.volume == C and sample.used_percent == 61.4
    assert sample.activity == 6.0 and sample.temperature == 37.0 and sample.drive == NVME
    assert storage.read(1) == DriveInfo(NVME, 37.0, 86.0, 88.0)
