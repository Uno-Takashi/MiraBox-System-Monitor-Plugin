"""The shared samplers on the in-memory fakes: polling, history, statuses, publishing, sharing, the registry."""

import threading

import pytest

from system_monitor.application.monitor import (
    HISTORY,
    KEY_PREFIX,
    MISSING,
    OFFLINE,
    OK,
    WAITING,
    Sampler,
    SamplerRegistry,
    SourceView,
    Subscription,
    start_thread,
)
from system_monitor.application.ports import NullLog, SensorOptions
from system_monitor.application.use_cases import Choice
from system_monitor.domain.errors import MonitorError, NoAccess, NotAvailable, NotFound, SourceOffline
from system_monitor.domain.samples import CpuSample, DiskSample, GpuSample, NetworkSample
from tests.application.fakes import (
    C_DRIVE,
    D_DRIVE,
    ETHERNET,
    RTX,
    SNAPSHOT,
    BrokenLog,
    FakeScheduler,
    Jobs,
    RecordingLog,
    Script,
    make_machine,
)

KEY = f"{KEY_PREFIX}:cpu|"


def rig(*results, history=HISTORY):
    """A sampler over a scripted read, with a queued task runner, a log and a scheduler."""
    read, jobs, log = Script(*(results or (1,))), Jobs(), RecordingLog()
    return Sampler("cpu|", read, jobs, log, history), read, jobs, log, FakeScheduler()


# --- the view and the task runner ---


def test_the_view_starts_waiting_with_nothing():
    assert SourceView() == SourceView(WAITING, None, (), "", "")


def test_start_thread_runs_the_job_on_a_daemon_thread():
    done, daemon = threading.Event(), []

    def job():
        daemon.append(threading.current_thread().daemon)
        done.set()

    start_thread(job)
    assert done.wait(5) and daemon == [True]


def test_the_null_log_drops_everything():
    log = NullLog()
    assert (log.info("i"), log.warning("w"), log.error("e")) == (None, None, None)


# --- polling ---


def test_the_first_subscriber_starts_polling_and_the_last_stops_it():
    s, read, jobs, _, scheduler = rig(1)
    seen = []
    assert s.poll_key == KEY and s.interval is None and s.subscribers == ()
    s.subscribe("a", seen.append, scheduler, 1.0)
    assert seen == [SourceView()]  # shown at once, still waiting
    assert scheduler.calls == [("clear", KEY), ("set", KEY, 1000.0)] and s.interval == 1.0
    assert len(jobs.queue) == 1  # and read at once, in the background
    jobs.run()
    assert seen[-1] == SourceView(OK, 1, (1,)) and s.view() == seen[-1]
    s.subscribe("b", seen.append, scheduler, 1.0)  # has a reading: shown, no second read
    assert seen[-1] == SourceView(OK, 1, (1,)) and not jobs.queue and s.subscribers == ("a", "b")
    s.unsubscribe("a")
    assert KEY in scheduler.intervals
    s.unsubscribe("never")  # not following: nothing happens
    s.unsubscribe("b")
    assert scheduler.intervals == {} and s.subscribers == () and s.interval is None
    assert scheduler.calls[-1] == ("clear", KEY) and len(scheduler.calls) == 3
    assert read.calls == 1


def test_the_timer_refreshes():
    s, read, jobs, _, scheduler = rig(1, 2)
    s.subscribe("a", lambda v: None, scheduler, 2.0)
    jobs.run()
    scheduler.tick(KEY)
    jobs.run()
    assert s.view().sample == 2 and read.calls == 2


def test_the_interval_is_the_fastest_subscribers_and_follows_it():
    s, _, jobs, _, scheduler = rig()
    s.subscribe("slow", lambda v: None, scheduler, 2.0)
    s.subscribe("fast", lambda v: None, scheduler, 0.5)
    assert scheduler.intervals[KEY][0] == 500.0 and s.interval == 0.5
    calls = len(scheduler.calls)
    s.subscribe("mid", lambda v: None, scheduler, 1.0)  # slower than the fastest: no change
    assert len(scheduler.calls) == calls
    s.unsubscribe("fast")
    assert scheduler.intervals[KEY][0] == 1000.0 and scheduler.calls[-2:] == [("clear", KEY), ("set", KEY, 1000.0)]
    s.subscribe("mid", lambda v: None, scheduler, 5.0)  # the same key again: its new interval replaces the old
    assert scheduler.intervals[KEY][0] == 2000.0 and s.subscribers == ("slow", "mid")
    s.unsubscribe("mid")
    s.unsubscribe("slow")
    assert scheduler.intervals == {}


def test_a_later_subscribers_scheduler_is_not_used():
    s, _, _, _, scheduler = rig()
    other = FakeScheduler()
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    s.subscribe("b", lambda v: None, other, 0.5)
    assert scheduler.intervals[KEY][0] == 500.0 and other.calls == []


def test_without_a_timer_it_reads_once_and_does_not_poll():
    s, read, jobs, _, _ = rig(1)
    seen = []
    s.subscribe("a", seen.append, None, 1.0)  # type: ignore[arg-type]
    jobs.run()
    assert seen[-1] == SourceView(OK, 1, (1,)) and s.interval == 1.0 and read.calls == 1
    s.unsubscribe("a")
    assert s.interval is None


def test_a_read_under_way_is_not_doubled():
    s, read, jobs, _, scheduler = rig()
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    s.refresh()
    s.subscribe("b", lambda v: None, scheduler, 1.0)  # still waiting: asks for a read, but one is under way
    assert len(jobs.queue) == 1
    jobs.run()
    s.refresh()
    assert len(jobs.queue) == 1  # free again
    jobs.run()
    assert read.calls == 2


def test_the_history_keeps_the_last_samples_oldest_first():
    s, read, jobs, _, scheduler = rig(*range(HISTORY + 5))
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    for _ in range(HISTORY + 4):
        jobs.run()
        s.refresh()
    jobs.run()
    assert HISTORY == 30 and s.view().history == tuple(range(5, HISTORY + 5)) and s.view().sample == HISTORY + 4


def test_the_history_size_can_be_set():
    s, read, jobs, _, scheduler = rig(1, 2, 3, history=2)
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    for _ in range(2):
        jobs.run()
        s.refresh()
    jobs.run()
    assert s.view().history == (2, 3) and read.calls == 3


def test_the_history_starts_afresh_when_polling_starts_again():
    s, _, jobs, _, scheduler = rig(1, 2, 3)
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    jobs.run()
    s.refresh()
    jobs.run()
    assert s.view().history == (1, 2)
    s.unsubscribe("a")
    assert s.view().history == (1, 2)  # kept while nobody follows
    seen = []
    s.subscribe("b", seen.append, scheduler, 1.0)
    assert seen == [SourceView()]  # a fresh period: no old history in the graph
    jobs.run()
    assert s.view() == SourceView(OK, 3, (3,))
    assert scheduler.intervals[KEY][0] == 1000.0


# --- statuses ---


def test_waiting_ok_offline_and_back():
    s, read, jobs, log, scheduler = rig(1, 2)
    seen = []
    s.subscribe("a", seen.append, scheduler, 1.0)
    jobs.run()
    s.refresh()
    jobs.run()
    assert seen[-1] == SourceView(OK, 2, (1, 2))
    read.results = [SourceOffline("LibreHardwareMonitor does not answer")]
    s.refresh()
    jobs.run()
    # the last sample and its history are kept (shown dimmed)
    assert seen[-1] == SourceView(OFFLINE, 2, (1, 2), "OFFLINE", "LibreHardwareMonitor does not answer")
    read.results = [3]
    s.refresh()
    jobs.run()
    assert seen[-1] == SourceView(OK, 3, (1, 2, 3))
    assert [v.status for v in seen] == [WAITING, OK, OK, OFFLINE, OK]


def test_offline_before_any_sample():
    s, _, jobs, _, scheduler = rig(SourceOffline("closed"))
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    jobs.run()
    assert s.view() == SourceView(OFFLINE, None, (), "OFFLINE", "closed")


@pytest.mark.parametrize(
    "error, caption",
    [
        (NoAccess("needs LibreHardwareMonitor"), "NO ACCESS"),
        (NotAvailable("no NVIDIA GPU"), "NO SENSOR"),
        (NotFound("D:\\ is not there"), "NOT FOUND"),
    ],
)
def test_a_source_that_is_not_there_shows_why(error, caption):
    s, read, jobs, _, scheduler = rig(1, error)
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    jobs.run()
    s.refresh()
    jobs.run()
    assert s.view() == SourceView(MISSING, reason=caption, error=str(error))  # no sample, no history
    read.results = [2]
    s.refresh()
    jobs.run()
    assert s.view() == SourceView(OK, 2, (2,))


@pytest.mark.parametrize(
    "error, message",
    [
        (RuntimeError("driver restarting"), "cpu|: RuntimeError('driver restarting')"),
        (MonitorError("odd reply"), "cpu|: odd reply"),
        (OSError(5, "I/O error"), "cpu|: OSError(5, 'I/O error')"),
    ],
)
def test_other_failures_count_as_offline(error, message):
    s, _, jobs, log, scheduler = rig(1, error)
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    jobs.run()
    s.refresh()
    jobs.run()
    assert s.view() == SourceView(OFFLINE, 1, (1,), "OFFLINE", str(error))
    assert log.lines == [("warning", message)]


# --- reads that began in another polling period ---


def test_a_read_that_began_before_polling_stopped_is_dropped():
    s, read, jobs, _, scheduler = rig(1)
    seen = []
    s.subscribe("a", seen.append, scheduler, 1.0)
    s.unsubscribe("a")
    jobs.run()
    assert read.calls == 1 and s.view() == SourceView() and seen == [SourceView()] and not jobs.queue


def test_a_read_without_subscribers_is_not_kept():
    s, read, jobs, _, _ = rig(1)
    s.refresh()
    jobs.run()
    assert read.calls == 1 and s.view() == SourceView() and not jobs.queue


def test_a_read_that_began_before_polling_restarted_is_dropped_and_read_again():
    s, read, jobs, _, scheduler = rig("old", "new")
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    s.unsubscribe("a")  # the page changes...
    seen = []
    s.subscribe("a", seen.append, scheduler, 1.0)  # ...and back, while the first read is still under way
    assert len(jobs.queue) == 1  # the new period's own read was skipped as busy
    jobs.run_one()
    assert seen == [SourceView()] and len(jobs.queue) == 1  # "old" dropped, read again at once
    jobs.run()
    assert seen == [SourceView(), SourceView(OK, "new", ("new",))] and read.calls == 2


def test_a_dropped_read_is_not_read_again_when_the_new_period_is_reading_already():
    s, read, jobs, _, scheduler = rig("old", "new")
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    store = s._store

    def restart_then_store(update, generation):
        # the page changes and back after the first read has finished but before its result is stored: the new
        # period's own read starts at once (the sampler is no longer busy)
        s._store = store
        s.unsubscribe("a")
        s.subscribe("a", lambda v: None, scheduler, 1.0)
        return store(update, generation)

    s._store = restart_then_store
    jobs.run_one()
    assert len(jobs.queue) == 1  # the new period's read only, not a second one for the dropped result
    jobs.run()
    assert s.view() == SourceView(OK, "new", ("new",)) and read.calls == 2


# --- publishing ---


def test_an_unchanged_view_is_not_published_again():
    s, read, jobs, _, scheduler = rig(5, history=1)
    seen = []
    s.subscribe("a", seen.append, scheduler, 1.0)
    jobs.run()
    s.refresh()
    jobs.run()
    assert seen == [SourceView(), SourceView(OK, 5, (5,))] and read.calls == 2
    read.results = [SourceOffline("gone")]
    for _ in range(2):
        s.refresh()
        jobs.run()
    assert len(seen) == 3


def test_every_subscriber_gets_every_new_view():
    s, _, jobs, _, scheduler = rig(1)
    a, b = [], []
    s.subscribe("a", a.append, scheduler, 1.0)
    s.subscribe("b", b.append, scheduler, 1.0)
    jobs.run()
    assert a[-1] == b[-1] == SourceView(OK, 1, (1,))


def test_a_subscriber_that_raises_is_logged_and_does_not_stop_the_others():
    s, _, jobs, log, scheduler = rig(1)
    seen = []

    def broken(view):
        raise ValueError("cannot draw")

    s.subscribe("broken", broken, scheduler, 1.0)
    s.subscribe("fine", seen.append, scheduler, 1.0)
    jobs.run()
    assert seen[-1] == SourceView(OK, 1, (1,)) and s.view().status == OK
    assert log.lines == [("error", "showing broken: ValueError('cannot draw')")] * 2  # on subscribing and after


def test_a_log_that_fails_too_is_ignored():
    s = Sampler("cpu|", Script(1), Jobs(), BrokenLog())

    def broken(view):
        raise ValueError("cannot draw")

    s.subscribe("broken", broken, FakeScheduler(), 1.0)  # does not raise
    assert s.subscribers == ("broken",)


def test_failures_are_logged_once_each_and_the_recovery_once():
    s, read, jobs, log, scheduler = rig(
        1, SourceOffline("e1"), SourceOffline("e1"), RuntimeError("e2"), NoAccess("e3"), NoAccess("e3"), 2, 3
    )
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    for _ in range(7):
        jobs.run()
        s.refresh()
    jobs.run()
    assert log.lines == [
        ("warning", "cpu|: e1"),
        ("warning", "cpu|: RuntimeError('e2')"),
        ("warning", "cpu|: e3"),
        ("info", "cpu|: reading again"),
    ]


def test_without_a_log_nothing_is_logged():
    s = Sampler("cpu|", Script(SourceOffline("gone")), Jobs())
    s.subscribe("a", lambda v: None, FakeScheduler(), 1.0)
    s._run.run()
    assert s.view().status == OFFLINE


# --- subscriptions ---


def test_a_subscription_follows_its_sampler():
    s, read, jobs, _, scheduler = rig(1, 2)
    seen = []
    sub = Subscription("key", s, 2.0, seen.append)
    assert (sub.key, sub.sampler, sub.interval, sub.closed) == ("key", s, 2.0, False)
    sub.start(scheduler)
    assert s.subscribers == ("key",) and s.interval == 2.0
    jobs.run()
    assert sub.view() == SourceView(OK, 1, (1,)) and seen[-1] == sub.view()
    sub.refresh()
    jobs.run()
    assert seen[-1].sample == 2 and read.calls == 2
    sub.close()
    assert sub.closed and s.subscribers == () and scheduler.intervals == {}


def test_a_closed_subscription_drops_late_views():
    s, read, jobs, _, scheduler = rig(1, 2)
    late, first = [], []
    keeper = Subscription("keeper", s, 1.0, first.append)
    leaving = Subscription("leaving", s, 1.0, late.append)
    keeper.start(scheduler)
    leaving.start(scheduler)
    jobs.run()
    count = len(late)
    keeper._callback = lambda view: (first.append(view), leaving.close())  # closes the other during a publish
    keeper.refresh()
    jobs.run()
    assert first[-1].sample == 2 and leaving.closed and len(late) == count  # the view in flight was dropped


# --- the registry ---


def registry(**parts):
    machine, jobs, log = make_machine(**parts), Jobs(), RecordingLog()
    return SamplerRegistry(machine, jobs, log), machine, jobs, log


def test_one_sampler_per_source_and_instance():
    reg, *_ = registry()
    assert reg.sampler("cpu") is reg.sampler("cpu", "")
    assert reg.sampler("disk", "C:\\") is reg.sampler("disk", "C:\\")
    assert reg.sampler("disk", "C:\\") is not reg.sampler("disk", "D:\\")
    assert reg.sampler("gpu", "C:\\") is not reg.sampler("disk", "C:\\")
    assert reg.sampler("disk", "D:\\").name == "disk|D:\\" and reg.sampler("cpu").name == "cpu|"


def test_one_sensor_sampler_per_sensor_source():
    reg, *_ = registry()
    builtin = reg.sampler("sensors")
    assert builtin is reg.sampler("sensors", "", SensorOptions()) is reg.sampler("sensors", "/lpc/fan/1")
    lhm = reg.sampler("sensors", sensors=SensorOptions(lhm=True))
    assert lhm is reg.sampler("sensors", sensors=SensorOptions(lhm=True, lhm_port=8085))
    other_port = reg.sampler("sensors", sensors=SensorOptions(lhm=True, lhm_port=9000))
    assert len({id(builtin), id(lhm), id(other_port)}) == 3
    assert (builtin.name, lhm.name, other_port.name) == ("sensors|builtin", "sensors|lhm:8085", "sensors|lhm:9000")
    assert reg.sampler("sensors", sensors=SensorOptions(lhm=False, lhm_port=9000)) is builtin


def read_once(sampler, jobs):
    sampler.subscribe("k", lambda v: None, FakeScheduler(), 1.0)
    jobs.run()
    return sampler.view()


def test_each_source_reads_its_gateway():
    reg, machine, jobs, _ = registry()
    assert read_once(reg.sampler("cpu"), jobs).sample == machine.cpu.sample
    assert read_once(reg.sampler("memory"), jobs).sample == machine.memory.sample
    assert read_once(reg.sampler("gpu", RTX.id), jobs).sample == GpuSample(RTX)
    assert read_once(reg.sampler("disk", D_DRIVE.id), jobs).sample == DiskSample(D_DRIVE)
    assert read_once(reg.sampler("disk"), jobs).sample == DiskSample(C_DRIVE)
    assert read_once(reg.sampler("network", ETHERNET.id), jobs).sample == NetworkSample(ETHERNET)
    assert read_once(reg.sampler("sensors"), jobs).sample == SNAPSHOT
    assert (machine.cpu.reads, machine.memory.reads) == (1, 1)
    assert machine.gpus.reads == [RTX.id] and machine.disks.reads == [D_DRIVE.id, ""]
    assert machine.network.reads == [ETHERNET.id]
    gone = read_once(reg.sampler("network", "wlan9"), jobs)
    assert gone == SourceView(MISSING, reason="NOT FOUND", error="wlan9 is not there")


def test_the_sensor_gateway_is_built_on_the_first_read_and_kept():
    reg, machine, jobs, _ = registry()
    options = SensorOptions(lhm=True, lhm_port=8086)
    s = reg.sampler("sensors", sensors=options)
    assert machine.sensors.built == []  # not when the sampler is made: in the background, on the first read
    read_once(s, jobs)
    s.refresh()
    jobs.run()
    assert machine.sensors.built == [options] and machine.sensors.reads == 2


def test_a_sensor_source_that_cannot_be_built_is_tried_again():
    reg, machine, jobs, _ = registry()
    machine.sensors.fail = NoAccess("turn on LibreHardwareMonitor")
    s = reg.sampler("sensors")
    assert read_once(s, jobs) == SourceView(MISSING, reason="NO ACCESS", error="turn on LibreHardwareMonitor")
    machine.sensors.fail = None
    s.refresh()
    jobs.run()
    assert s.view() == SourceView(OK, SNAPSHOT, (SNAPSHOT,)) and machine.sensors.built == [SensorOptions()] * 2
    s.refresh()
    jobs.run()
    assert len(machine.sensors.built) == 2


def test_an_unknown_source_is_refused():
    reg, *_ = registry()
    with pytest.raises(KeyError, match="unknown source 'fans'"):
        reg.sampler("fans")
    with pytest.raises(KeyError):
        reg.sampler("fans")  # nothing half-made was kept


def test_a_subscription_from_the_registry():
    reg, machine, jobs, _ = registry()
    seen = []
    sub = reg.subscription("ctx", "disk", D_DRIVE.id, 2.0, seen.append)
    assert sub.sampler is reg.sampler("disk", D_DRIVE.id) and (sub.key, sub.interval) == ("ctx", 2.0)
    sensors = reg.subscription("ctx2", "sensors", "", 2.0, seen.append, SensorOptions(lhm=True))
    assert sensors.sampler is reg.sampler("sensors", sensors=SensorOptions(lhm=True))
    sub.start(FakeScheduler())
    jobs.run()
    assert seen[-1] == SourceView(OK, DiskSample(D_DRIVE), (DiskSample(D_DRIVE),))


def test_the_registry_defaults_to_threads_and_no_log():
    reg = SamplerRegistry(make_machine())
    assert reg._run is start_thread and isinstance(reg._log, NullLog)
    assert reg.sampler("cpu")._run is start_thread


def test_listing_the_instances_in_the_background():
    reg, machine, jobs, _ = registry()
    got = []
    reg.list_instances("disk", None, lambda choices, error: got.append((choices, error)))
    assert got == []  # in the background
    jobs.run()
    assert got == [([Choice("C:\\", "C: (system)"), Choice("D:\\", "D:")], None)]


def test_listing_the_sensors_uses_the_options_given_or_the_default():
    reg, machine, jobs, _ = registry()
    got = []
    reg.list_instances("sensors", None, lambda choices, error: got.append(error))
    reg.list_instances("sensors", SensorOptions(lhm=True), lambda choices, error: got.append(error))
    jobs.run()
    assert got == [None, None] and machine.sensors.built == [SensorOptions(), SensorOptions(lhm=True)]


def test_listing_an_expected_failure_gives_its_caption():
    reg, machine, jobs, log = registry()
    machine.sensors.fail = NoAccess("LibreHardwareMonitor is not running")
    got = []
    reg.list_instances("sensors", SensorOptions(lhm=True), lambda choices, error: got.append((choices, error)))
    jobs.run()
    assert got == [([], "NO ACCESS: LibreHardwareMonitor is not running")] and log.lines == []


def test_listing_an_unexpected_failure_is_logged():
    reg, machine, jobs, log = registry()
    machine.gpus.fail = RuntimeError("NVML crashed")
    got = []
    reg.list_instances("gpu", None, lambda choices, error: got.append((choices, error)))
    jobs.run()
    assert got == [([], "NVML crashed")]
    assert log.lines == [("warning", "cannot list the choices of gpu: RuntimeError('NVML crashed')")]


def test_cpu_sample_flows_to_a_subscriber_untouched():
    sample = CpuSample(usage=32.8, utility=65.1, core_max=53.8, clock_mhz=4712.0, cores=32)
    reg, machine, jobs, _ = registry()
    machine.cpu.sample = sample
    seen = []
    reg.subscription("ctx", "cpu", "", 1.0, seen.append).start(FakeScheduler())
    jobs.run()
    assert seen[-1].sample is sample


# --- robustness: no out-of-order results, no sampler stuck as busy ---


def test_a_tick_while_a_result_is_being_stored_does_not_start_a_second_read():
    """Storing a result and ending the read happen under one lock: a newer read cannot overtake an older one."""
    s, read, jobs, _, scheduler = rig()
    s.subscribe("a", lambda v: None, scheduler, 1.0)
    original = s._store

    def store(update, generation):
        s.refresh()  # a timer tick right before the result is stored: still busy, skipped
        return original(update, generation)

    s._store = store
    jobs.run()
    assert read.calls == 1 and s.view().status == OK


def test_a_task_runner_that_cannot_start_the_job_does_not_leave_the_sampler_busy():
    log = RecordingLog()
    fails = [True]

    def runner(job):
        if fails.pop(0) if fails else False:
            raise RuntimeError("can't start new thread")
        job()

    s = Sampler("cpu|", Script(1), runner, log)
    s.subscribe("a", lambda v: None, FakeScheduler(), 1.0)  # the first read cannot start
    assert any(level == "error" and "cannot start a read" in m for level, m in log.lines)
    s.refresh()  # not stuck as busy: this one runs
    assert s.view().status == OK


def test_a_log_that_raises_while_reading_still_ends_the_read():
    class LogThatRaises(RecordingLog):
        def warning(self, message: str) -> None:
            raise OSError("the log file is gone")

    jobs = Jobs()
    s = Sampler("cpu|", Script(SourceOffline("down"), 1), jobs, LogThatRaises())
    s.subscribe("a", lambda v: None, FakeScheduler(), 1.0)
    with pytest.raises(OSError):
        jobs.run()  # the job's thread would end with this error
    s.refresh()  # but the sampler is not stuck as busy
    jobs.run()
    assert s.view().status == OK


def test_a_trace_sees_every_good_reading_and_cannot_stop_them():
    seen = []

    def trace(name, sample):
        seen.append((name, sample))
        raise RuntimeError("a broken diagnostic")

    jobs = Jobs()
    s = Sampler("cpu|", Script(1, SourceOffline("down"), 3), jobs, RecordingLog(), trace=trace)
    s.subscribe("a", lambda v: None, FakeScheduler(), 1.0)
    jobs.run()
    s.refresh()
    jobs.run()
    s.refresh()
    jobs.run()
    assert seen == [("cpu|", 1), ("cpu|", 3)] and s.view().status == OK
