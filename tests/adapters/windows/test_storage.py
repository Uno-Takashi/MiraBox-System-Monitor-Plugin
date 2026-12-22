"""The storage property queries (adapters/windows/storage.py) over a fake kernel32, with the probed layouts."""

import pytest

from system_monitor.adapters.windows import storage as S
from system_monitor.adapters.windows.storage import DriveInfo, StorageQuery, parse_product, parse_temperature

from .fakes import Clock, Drive, FakeKernel32, device_descriptor, temperature_descriptor

NVME = "Micron_3500_MTFDKBA2T0TGD-1BK1AABYY"
HDD = "WDC WD101EFBX-68B0AN0"


def drives() -> dict[int, Drive]:
    return {
        0: Drive(device_descriptor(HDD), temperature_descriptor([42], warning=65)),
        1: Drive(device_descriptor(NVME + "    ", vendor="NVMe"), temperature_descriptor([37, 37], 86, 88)),
    }


def make(fake: FakeKernel32 | None = None) -> tuple[StorageQuery, FakeKernel32, Clock]:
    fake = fake or FakeKernel32(drives())
    clock = Clock()
    return StorageQuery(lambda: fake, clock), fake, clock


def test_parse_product():
    assert parse_product(device_descriptor(NVME, vendor="NVMe")) == NVME
    assert parse_product(device_descriptor(None, vendor="NVMe")) == ""  # offset 0: no product id
    assert parse_product(b"\0" * 12) == ""  # too short
    bad = bytearray(device_descriptor(HDD))
    bad[16:20] = (400).to_bytes(4, "little")  # beyond the answer
    assert parse_product(bytes(bad)) == ""


def test_parse_temperature():
    assert parse_temperature(temperature_descriptor([37, 37], 86, 88)) == (37.0, 86.0, 88.0)
    assert parse_temperature(temperature_descriptor([42], warning=65)) == (42.0, 65.0, None)
    assert parse_temperature(temperature_descriptor([-273, 51, 45])) == (51.0, None, None)  # first not plausible
    assert parse_temperature(temperature_descriptor([-273, 32767])) == (None, None, None)
    assert parse_temperature(temperature_descriptor([])) == (None, None, None)
    assert parse_temperature(temperature_descriptor([40, 41])[:40]) == (40.0, None, None)  # cut short
    assert parse_temperature(b"\0" * 10) == (None, None, None)


def test_reads_model_and_temperature_with_a_handle_without_rights():
    query, fake, _ = make()
    assert query.read(1) == DriveInfo(NVME, 37.0, 86.0, 88.0)
    assert query.read(0) == DriveInfo(HDD, 42.0, 65.0, None)
    path, access, share, security, disposition, flags, template = fake.opened[0]
    assert path == "\\\\.\\PhysicalDrive1" and access == 0
    assert share == S.FILE_SHARE_READ | S.FILE_SHARE_WRITE and disposition == S.OPEN_EXISTING
    assert security is None and flags == 0 and template is None
    assert sorted(fake.closed) == [0x200, 0x204]  # every handle closed again


def test_answers_are_kept_for_a_while_and_the_model_for_longer():
    query, fake, clock = make()
    query.read(1)
    clock.advance(StorageQuery.cache_seconds - 0.5)
    query.read(1)
    assert len(fake.opened) == 1
    fake.drives[1].temperature = temperature_descriptor([45, 44], 86, 88)
    clock.advance(1)
    assert query.read(1).temperature == 45.0
    assert fake.queries == [(1, S.STORAGE_DEVICE_PROPERTY), (1, 52), (1, 52)]  # the model was asked once


def test_a_missing_drive_gives_nothing_and_forgets_its_model():
    query, fake, clock = make()
    assert query.read(1).product == NVME
    del fake.drives[1]
    clock.advance(StorageQuery.cache_seconds + 1)
    assert query.read(1) == DriveInfo()
    fake.drives[1] = Drive(device_descriptor("Another SSD"), None)
    clock.advance(StorageQuery.cache_seconds + 1)
    assert query.read(1) == DriveInfo("Another SSD", None)  # a new drive with this number; no temperature
    assert query.read(5) == DriveInfo()


def test_a_null_handle_gives_nothing():
    query, fake, _ = make(FakeKernel32(drives(), null_handle=True))
    assert query.read(0) == DriveInfo()
    assert fake.closed == []


def test_a_drive_that_does_not_answer_the_model_is_asked_again():
    fake = FakeKernel32({2: Drive(None, temperature_descriptor([30]))})
    query, _, clock = make(fake)
    assert query.read(2) == DriveInfo("", 30.0)
    fake.drives[2].device = device_descriptor(None)  # answers, but without a product id
    clock.advance(StorageQuery.cache_seconds + 1)
    assert query.read(2).product == ""
    fake.drives[2].device = device_descriptor("USB SSD")
    clock.advance(StorageQuery.cache_seconds + 1)
    assert query.read(2).product == "USB SSD"


@pytest.mark.parametrize("error", [OSError("no kernel32"), AttributeError("WinDLL")])
def test_no_kernel32_gives_nothing(error):
    def loader():
        raise error

    assert StorageQuery(loader, Clock()).read(0) == DriveInfo()


def test_each_drive_has_its_own_lock():
    """A drive that blocks (a USB bridge, a disk spinning up) does not hold up a read of another drive."""
    import threading

    query, fake, _ = make()
    entered, release = threading.Event(), threading.Event()
    original = fake.DeviceIoControl

    def slow(handle, *args):
        if fake._handles.get(handle) == 1:
            entered.set()
            release.wait(5)
        return original(handle, *args)

    fake.DeviceIoControl = slow
    t = threading.Thread(target=query.read, args=(1,))
    t.start()
    assert entered.wait(5)
    try:
        assert query.read(0).product  # drive 0 answers while drive 1 is stuck
    finally:
        release.set()
        t.join(5)
