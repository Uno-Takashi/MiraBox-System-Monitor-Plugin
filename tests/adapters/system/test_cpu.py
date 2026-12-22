"""PsutilCpu (adapters/system/cpu.py): usage since the previous call, the busiest CPU, the clock."""

from collections import namedtuple

import psutil
import pytest

from system_monitor.adapters.system import PsutilCpu
from system_monitor.domain.samples import CpuSample

scpufreq = namedtuple("scpufreq", "current min max")  # psutil's cpu_freq() result


class FakePsutil:
    """cpu_percent answers the next list of `percents`; cpu_freq answers `freq` (or raises it)."""

    def __init__(self, *percents: list[float], freq: object = None):
        self.percents = list(percents)
        self.freq = freq
        self.percent_calls: list[tuple[object, bool]] = []
        self.freq_calls = 0

    def cpu_percent(self, interval: object = 0.0, percpu: bool = False) -> list[float]:
        self.percent_calls.append((interval, percpu))
        return self.percents.pop(0)

    def cpu_freq(self) -> object:
        self.freq_calls += 1
        if isinstance(self.freq, Exception):
            raise self.freq
        return self.freq


def test_the_first_call_has_no_usage():
    """psutil's first call compares with nothing and gives 0.0 per CPU: the gateway says "no value yet"."""
    ps = FakePsutil([0.0, 0.0, 0.0, 0.0], freq=scpufreq(3187.2, 0.0, 0.0))
    assert PsutilCpu(ps).read() == CpuSample(usage=None, core_max=None, clock_mhz=3187.2, cores=4)
    assert ps.percent_calls == [(None, True)]  # non-blocking, per logical CPU


def test_usage_is_the_average_and_core_max_the_busiest():
    ps = FakePsutil([0.0] * 4, [10.0, 20.0, 30.0, 100.0], [5.0, 5.0, 5.0, 5.0], freq=scpufreq(4700.0, 800.0, 6000.0))
    cpu = PsutilCpu(ps)
    cpu.read()
    assert cpu.read() == CpuSample(usage=40.0, core_max=100.0, clock_mhz=4700.0, cores=4)
    assert cpu.read() == CpuSample(usage=5.0, core_max=5.0, clock_mhz=4700.0, cores=4)


def test_an_empty_list_later_gives_no_usage():
    ps = FakePsutil([0.0, 0.0], [], freq=None)
    cpu = PsutilCpu(ps)
    cpu.read()
    assert cpu.read() == CpuSample(cores=None)


def test_use_freq_off_never_asks_for_the_clock():
    ps = FakePsutil([0.0], [50.0], freq=AssertionError("cpu_freq must not be called"))
    cpu = PsutilCpu(ps, use_freq=False)
    cpu.read()
    assert cpu.read() == CpuSample(usage=50.0, core_max=50.0, clock_mhz=None, cores=1)
    assert ps.freq_calls == 0


@pytest.mark.parametrize(
    "freq",
    [
        None,  # psutil gives None where it cannot tell
        scpufreq(0.0, 0.0, 0.0),  # a zero clock means unknown
        NotImplementedError("cpu_freq not supported"),
        FileNotFoundError("/sys/devices/system/cpu/cpufreq"),
    ],
)
def test_no_clock(freq):
    cpu = PsutilCpu(FakePsutil([0.0], [25.0, 75.0], freq=freq))
    assert cpu.read().clock_mhz is None
    assert cpu.read() == CpuSample(usage=25.0 / 2 + 75.0 / 2, core_max=75.0, clock_mhz=None, cores=2)


def test_the_real_psutil_by_default():
    cpu = PsutilCpu()
    assert cpu._ps is psutil


def test_after_a_long_pause_the_first_call_has_no_usage_again():
    """psutil would give the average since the last call, minutes ago: shown as "--" instead, like the first call."""
    from system_monitor.domain.rates import MAX_GAP

    now = [0.0]
    ps = FakePsutil([0.0, 0.0], [40.0, 60.0], [10.0, 30.0], [20.0, 20.0], freq=None)
    cpu = PsutilCpu(ps, use_freq=False, clock=lambda: now[0])
    cpu.read()
    now[0] = 1.0
    assert cpu.read().usage == 50.0
    now[0] = 1.0 + MAX_GAP + 1
    assert cpu.read().usage is None
    now[0] += 1
    assert cpu.read().usage == 20.0
