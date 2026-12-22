"""PsutilCpu (adapters/system/cpu.py): usage since the previous reading from psutil.cpu_times, the busiest CPU, the
clock; and why it must not use psutil.cpu_percent(interval=None) from the samplers' threads."""

import threading
from collections import namedtuple

import psutil
import pytest

from system_monitor.adapters.system import PsutilCpu
from system_monitor.adapters.system.cpu import busy_percent
from system_monitor.application.monitor import OK, Sampler, start_thread
from system_monitor.domain.rates import MAX_GAP
from system_monitor.domain.samples import CpuSample

scpufreq = namedtuple("scpufreq", "current min max")  # psutil's cpu_freq() result
wintimes = namedtuple("scputimes", "user system idle interrupt dpc")  # psutil.cpu_times() on Windows
linuxtimes = namedtuple("scputimes", "user nice system idle iowait irq softirq steal guest guest_nice")


def win(busy: float, idle: float) -> wintimes:
    return wintimes(busy * 0.6, busy * 0.3, idle, busy * 0.05, busy * 0.05)


class FakePsutil:
    """cpu_times(percpu=True) answers the next list of per-CPU times; cpu_freq answers `freq` (or raises it)."""

    def __init__(self, *times: list, freq: object = None):
        self.times = list(times)
        self.freq = freq
        self.times_calls: list[bool] = []
        self.freq_calls = 0

    def cpu_times(self, percpu: bool = False) -> list:
        self.times_calls.append(percpu)
        return self.times.pop(0)

    def cpu_freq(self) -> object:
        self.freq_calls += 1
        if isinstance(self.freq, Exception):
            raise self.freq
        return self.freq


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 1.0  # one second between readings
        return self.now


def test_busy_percent_is_psutils_arithmetic():
    assert busy_percent(win(0, 0), win(30, 70)) == pytest.approx(30.0)
    assert busy_percent(win(10, 10), win(10, 10)) == 0.0  # no time passed
    # Linux: iowait counts as idle, guest times are already inside user and nice
    before = linuxtimes(0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    after = linuxtimes(20, 5, 5, 50, 20, 0, 0, 0, 10, 5)
    assert busy_percent(before, after) == pytest.approx(30.0)
    # a counter that went backwards counts as zero, not as negative time; never above 100
    assert busy_percent(win(50, 50), win(40, 50)) == 0.0
    assert busy_percent(wintimes(0, 0, 10, 0, 0), wintimes(10, 0, 5, 0, 0)) == 100.0


def test_the_first_reading_has_no_usage():
    """Nothing to compare with: "no value yet", not 0 %."""
    ps = FakePsutil([win(0, 0)] * 4, freq=scpufreq(3187.2, 0.0, 0.0))
    assert PsutilCpu(ps, clock=Clock()).read() == CpuSample(usage=None, core_max=None, clock_mhz=3187.2, cores=4)
    assert ps.times_calls == [True]  # per logical CPU


def test_usage_is_the_average_and_core_max_the_busiest():
    zero = [win(0, 0)] * 4
    second = [win(10, 90), win(20, 80), win(30, 70), win(100, 0)]
    third = [win(15, 185), win(25, 175), win(35, 165), win(105, 95)]
    cpu = PsutilCpu(FakePsutil(zero, second, third, freq=scpufreq(4700.0, 800.0, 6000.0)), clock=Clock())
    cpu.read()
    assert cpu.read() == CpuSample(usage=pytest.approx(40.0), core_max=100.0, clock_mhz=4700.0, cores=4)
    assert cpu.read() == CpuSample(usage=pytest.approx(5.0), core_max=pytest.approx(5.0), clock_mhz=4700.0, cores=4)


def test_no_cpus_or_a_changed_cpu_count_gives_no_usage():
    cpu = PsutilCpu(FakePsutil([win(0, 0)], [], [win(5, 5)] * 2, [win(10, 10)] * 2, freq=None), clock=Clock())
    cpu.read()
    assert cpu.read() == CpuSample(cores=None)  # nothing listed
    assert cpu.read() == CpuSample(cores=2)  # CPUs came online: start again
    assert cpu.read().usage == pytest.approx(50.0)


def test_use_freq_off_never_asks_for_the_clock():
    ps = FakePsutil([win(0, 0)], [win(50, 50)], freq=AssertionError("cpu_freq must not be called"))
    cpu = PsutilCpu(ps, use_freq=False, clock=Clock())
    cpu.read()
    assert cpu.read() == CpuSample(usage=pytest.approx(50.0), core_max=pytest.approx(50.0), cores=1)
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
    cpu = PsutilCpu(FakePsutil([win(0, 0)] * 2, [win(25, 75), win(75, 25)], freq=freq), clock=Clock())
    assert cpu.read().clock_mhz is None
    assert cpu.read() == CpuSample(usage=pytest.approx(50.0), core_max=pytest.approx(75.0), cores=2)


def test_after_a_long_pause_the_first_reading_has_no_usage_again():
    """The average since the last reading, minutes ago, would be shown as the current usage: "--" instead."""
    now = [0.0]
    ps = FakePsutil([win(0, 0)], [win(50, 50)], [win(60, 1000)], [win(80, 1080)], freq=None)
    cpu = PsutilCpu(ps, use_freq=False, clock=lambda: now[0])
    cpu.read()
    now[0] = 1.0
    assert cpu.read().usage == pytest.approx(50.0)
    now[0] = 1.0 + MAX_GAP + 1
    assert cpu.read().usage is None
    now[0] += 1
    assert cpu.read().usage == pytest.approx(20.0)


def test_the_real_psutil_by_default():
    cpu = PsutilCpu()
    assert cpu._ps is psutil
    cpu.read()
    sample = cpu.read()
    assert sample.cores == psutil.cpu_count() and 0.0 <= (sample.usage or 0.0) <= 100.0


class ThreadKeyedPsutil:
    """psutil as it behaves on Windows: cpu_percent(interval=None) compares with the times it saw last *in the calling
    thread* (a new thread, with a new id, gets 0.0), while cpu_times() just reads the counters, which grow by 30 %
    busy per reading. (Linux reuses thread ids, which hid the problem there.)"""

    def __init__(self) -> None:
        self.readings = 0
        self.seen = threading.local()  # per thread, like psutil's dict keyed by thread id (new ids on Windows)
        self.lock = threading.Lock()

    def cpu_times(self, percpu: bool = False) -> list:
        with self.lock:
            self.readings += 1
            n = self.readings
        return [win(30.0 * n, 70.0 * n)] * 2

    def cpu_percent(self, interval: object = None, percpu: bool = False) -> list:
        first = not getattr(self.seen, "before", False)
        self.seen.before = True
        return [0.0, 0.0] if first else [30.0, 30.0]

    def cpu_freq(self) -> None:
        return None


def test_readings_from_the_samplers_new_threads_see_the_real_usage():
    """Every sampler read runs on a new thread (start_thread). Before the fix the gateway used psutil.cpu_percent,
    whose previous times are per thread: every reading was about 0 %. Now the times are compared here."""
    gateway = PsutilCpu(
        ThreadKeyedPsutil(), clock=Clock()
    )  # a second between readings (the reads themselves are quick)
    done = threading.Event()
    views = []

    def on_view(view):
        views.append(view)
        if view.status == OK and len(view.history) >= 3:
            done.set()

    class Scheduler:
        def set_interval(self, key, delay_ms, callback):
            pass

        def clear_interval(self, key):
            pass

    sampler = Sampler("cpu|", gateway.read, start_thread)
    sampler.subscribe("key", on_view, Scheduler(), 1.0)
    for _ in range(4):  # one read at a time, each on its own thread
        before = len(views)
        sampler.refresh()
        for _ in range(500):
            if len(views) > before or done.is_set():
                break
            threading.Event().wait(0.01)
    assert done.wait(5)
    usage = [s.usage for s in sampler.view().history if s.usage is not None]
    assert usage and all(u == pytest.approx(30.0) for u in usage)
    assert all(s.core_max == pytest.approx(30.0) for s in sampler.view().history if s.usage is not None)


def test_a_reading_right_after_the_previous_keeps_the_older_base():
    """A few milliseconds of CPU time give 0 % or quantised noise (the sampler reads again at once after a dropped
    read): None, and the next reading is measured from the older base."""
    now = [0.0]
    ps = FakePsutil([win(0, 0)] * 2, [win(0.004, 0.001)] * 2, [win(40, 60)] * 2, freq=None)
    cpu = PsutilCpu(ps, use_freq=False, clock=lambda: now[0])
    cpu.read()
    now[0] = 0.005
    assert cpu.read().usage is None  # too soon: no value, base kept
    now[0] = 1.0
    assert cpu.read().usage == pytest.approx(40.0)  # from the first reading, not the noisy one


def test_a_reading_in_which_no_cpu_time_passed_keeps_the_older_base():
    now = [0.0]
    ps = FakePsutil([win(10, 10)], [win(10, 10)], [win(40, 40)], freq=None)
    cpu = PsutilCpu(ps, use_freq=False, clock=lambda: now[0])
    cpu.read()
    now[0] = 1.0
    assert cpu.read().usage is None  # the counters did not move (a coarse clock): no 0 %, base kept
    now[0] = 2.0
    assert cpu.read().usage == pytest.approx(50.0)
