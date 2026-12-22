"""PsutilMemory (adapters/system/memory.py)."""

from collections import namedtuple

import psutil

from system_monitor.adapters.system import PsutilMemory
from system_monitor.domain.samples import MemorySample

GB = 1024**3
svmem = namedtuple("svmem", "total available percent used free")  # the fields the gateway reads, and two it must not
sswap = namedtuple("sswap", "total used free percent sin sout")


class FakePsutil:
    def __init__(self, vm: svmem, swap: object):
        self.vm, self.swap = vm, swap

    def virtual_memory(self) -> svmem:
        return self.vm

    def swap_memory(self) -> object:
        if isinstance(self.swap, Exception):
            raise self.swap
        return self.swap


# 128 GB with 74 GB available: psutil's own "used" (here 40 GB) leaves out what Task Manager counts as in use.
VM = svmem(total=128 * GB, available=74 * GB, percent=42.2, used=40 * GB, free=70 * GB)


def test_used_is_total_minus_available():
    memory = PsutilMemory(FakePsutil(VM, sswap(32 * GB, 1 * GB, 31 * GB, 3.6, 0, 0)))
    assert memory.read() == MemorySample(total=128 * GB, used=54 * GB, percent=42.2, swap_percent=3.6)


def test_values_are_plain_numbers():
    vm = svmem(total=16.0 * GB, available=8.5 * GB, percent=46, used=0, free=0)
    sample = PsutilMemory(FakePsutil(vm, sswap(0, 0, 0, 0, 0, 0))).read()
    assert type(sample.total) is int and type(sample.used) is int and sample.used == int(7.5 * GB)
    assert type(sample.percent) is float and type(sample.swap_percent) is float and sample.swap_percent == 0.0


def test_no_swap_information():
    memory = PsutilMemory(FakePsutil(VM, RuntimeError("no swap file")))
    assert memory.read() == MemorySample(total=128 * GB, used=54 * GB, percent=42.2, swap_percent=None)


def test_the_real_psutil_by_default():
    assert PsutilMemory()._ps is psutil
