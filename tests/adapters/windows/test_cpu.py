"""The Windows CPU gateway (adapters/windows/cpu.py): psutil plus PDH, over fakes."""

from collections import namedtuple

import pytest

from system_monitor.adapters.windows.cpu import CPU_COUNTERS, WindowsCpu
from system_monitor.adapters.windows.pdh import CounterSet
from system_monitor.domain.samples import CpuSample

from .fakes import Clock, FakePdh

UTILITY = "\\Processor Information(_Total)\\% Processor Utility"
PERFORMANCE = "\\Processor Information(_Total)\\% Processor Performance"
FREQUENCY = "\\Processor Information(_Total)\\Processor Frequency"


scputimes = namedtuple("scputimes", "user system idle interrupt dpc")  # psutil.cpu_times() on Windows


class FakePsutil:
    """cpu_times(percpu=True) that grows by 100 s per reading, `per_cpu` of it busy."""

    def __init__(self):
        self.per_cpu = [50.0, 55.6, 53.8, 52.0]
        self.readings = 0

    def cpu_times(self, percpu=False):
        assert percpu
        n, self.readings = self.readings, self.readings + 1
        return [scputimes(busy * n, 0.0, (100.0 - busy) * n, 0.0, 0.0) for busy in self.per_cpu]

    def cpu_freq(self):  # pragma: no cover - must not be called on Windows (the base clock only)
        raise AssertionError("cpu_freq")


def pdh() -> FakePdh:
    """The probe: utility 82.7 % (where psutil read 52.8 %), 147 % of the 3200 MHz base clock."""
    return FakePdh({UTILITY: {"": 82.7}, PERFORMANCE: {"": 147.0}, FREQUENCY: {"": 3200.0}})


def make(fake: FakePdh) -> tuple[WindowsCpu, Clock]:
    clock = Clock()
    return WindowsCpu(counters=CounterSet(CPU_COUNTERS, lambda: fake, clock), ps=FakePsutil(), clock=clock), clock


def test_utility_and_clock_from_pdh():
    fake = pdh()
    cpu, clock = make(fake)
    assert cpu.read() == CpuSample(cores=4)  # nothing to compare with yet
    clock.advance(1)
    sample = cpu.read()
    assert sample.usage == pytest.approx(52.85) and sample.core_max == pytest.approx(55.6) and sample.cores == 4
    assert sample.utility == 82.7
    assert round(sample.clock_mhz) == 4704
    assert fake.formats[UTILITY] & 0x8000 and fake.formats[PERFORMANCE] & 0x8000  # not capped at 100


def test_utility_may_exceed_100():
    fake = pdh()
    fake.values[UTILITY] = {"": 131.0}
    cpu, clock = make(fake)
    cpu.read()
    clock.advance(1)
    assert cpu.read().utility == 131.0


def test_no_clock_without_a_frequency():
    fake = pdh()
    fake.values[FREQUENCY] = {"": 0.0}
    cpu, clock = make(fake)
    cpu.read()
    clock.advance(1)
    sample = cpu.read()
    assert sample.utility == 82.7 and sample.clock_mhz is None


def test_psutil_values_survive_a_failing_pdh():
    def no_pdh():
        raise OSError("pdh.dll")

    clock = Clock()
    cpu = WindowsCpu(ps=FakePsutil(), pdh_loader=no_pdh, clock=clock)
    cpu.read()
    clock.advance(1)
    sample = cpu.read()
    assert sample.usage == pytest.approx(52.85) and sample.utility is None and sample.clock_mhz is None


def test_psutil_values_survive_an_unexpected_error():
    class Broken:
        def read(self):
            raise ValueError("bug")

    class Base:
        def read(self):
            return CpuSample(usage=12.0, cores=8)

    assert WindowsCpu(base=Base(), counters=Broken()).read() == CpuSample(usage=12.0, cores=8)
