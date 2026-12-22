"""The shared samplers: one poller per source (and drive, GPU, adapter or sensor source), whatever the number of
keys and knobs showing it.

A `Sampler` reads its source in the background while at least one key or knob follows it, at the fastest interval
any of them asked for, keeps the last `HISTORY` samples for the graphs, and hands every new `SourceView` to its
subscribers. It stops when the last one leaves; the history starts afresh when polling starts again, so a graph
never joins two separate periods. A failing read keeps the last sample (shown dimmed, "OFFLINE"); a source that is
not there at all ("NO ACCESS", "NOT FOUND", "NO SENSOR") shows why. A subscriber that raises is logged and skipped.

The `SamplerRegistry` keeps one sampler per key and builds the read for each from the `Machine`.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..domain.errors import MonitorError, NoAccess, NotAvailable, NotFound, SourceOffline
from . import use_cases
from .ports import Log, Machine, NullLog, Scheduler, SensorOptions, TaskRunner

HISTORY = 30  # samples kept for the graphs (30 s at the default 1 s)
KEY_PREFIX = "system-monitor"

WAITING = "waiting"  # nothing read yet
OK = "ok"
OFFLINE = "offline"  # the last read failed; `sample` is the last good one (or None)
MISSING = "missing"  # the source or the instance is not there; `reason` says why


@dataclass(frozen=True)
class SourceView:
    status: str = WAITING
    sample: Any = None  # the last good sample
    history: tuple[Any, ...] = ()  # the last HISTORY good samples, oldest first
    reason: str = ""  # the caption for OFFLINE and MISSING ("OFFLINE", "NO ACCESS", "NOT FOUND", "NO SENSOR")
    error: str = ""  # the message behind it


def start_thread(job: Callable[[], None]) -> None:
    """The default task runner: a daemon thread per job."""
    threading.Thread(target=job, daemon=True).start()


Update = Callable[[SourceView], SourceView]
Trace = Callable[[str, Any], None]  # (sampler name, sample) after every good read: a diagnostic (SYSTEM_MONITOR_TRACE)


def _missing(e: MonitorError) -> Update:
    return lambda old: SourceView(MISSING, reason=e.caption, error=str(e))


def _offline(e: Exception) -> Update:
    return lambda old: SourceView(OFFLINE, old.sample, old.history, SourceOffline.caption, str(e))


def _ok(sample: Any, size: int) -> Update:
    return lambda old: SourceView(OK, sample, (*old.history, sample)[-size:])


class Sampler:
    """One source polled for every key and knob that shows it."""

    def __init__(
        self,
        name: str,
        read: Callable[[], Any],
        run_in_background: TaskRunner = start_thread,
        log: Log | None = None,
        history: int = HISTORY,
        trace: Trace | None = None,
    ):
        self.name = name
        self._trace = trace
        self._read = read
        self._run = run_in_background
        self._log = log or NullLog()
        self._history_size = history
        self._lock = threading.Lock()
        self._subscribers: dict[str, tuple[Callable[[SourceView], None], float]] = {}
        self._scheduler: Scheduler | None = None
        self._interval: float | None = None
        self._view = SourceView()
        self._busy = False
        self._generation = 0  # counts polling periods: a read that began in an earlier one is dropped
        self._last_logged: str | None = None

    @property
    def poll_key(self) -> str:
        return f"{KEY_PREFIX}:{self.name}"

    @property
    def interval(self) -> float | None:
        with self._lock:
            return self._interval

    @property
    def subscribers(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._subscribers)

    def view(self) -> SourceView:
        with self._lock:
            return self._view

    def subscribe(
        self, key: str, callback: Callable[[SourceView], None], scheduler: Scheduler, interval: float
    ) -> None:
        """Get every new view, polled at least every `interval` seconds. The first subscriber starts the polling."""
        with self._lock:
            first = not self._subscribers
            self._subscribers[key] = (callback, interval)
            if first:
                self._scheduler = scheduler
                self._generation += 1
                self._view = SourceView()  # a fresh period: no old history in the graph
            view = self._view
        self._reschedule()
        self._show(key, callback, view)
        if first or view.status == WAITING:
            self.refresh()

    def unsubscribe(self, key: str) -> None:
        with self._lock:
            had = self._subscribers.pop(key, None) is not None
        if had:
            self._reschedule()

    def _reschedule(self) -> None:
        """Poll at the fastest interval asked for; stop when nobody follows."""
        with self._lock:
            scheduler = self._scheduler
            wanted = min((i for _, i in self._subscribers.values()), default=None)
            if wanted == self._interval:
                return
            self._interval = wanted
            if wanted is None:
                self._scheduler = None
        if scheduler is None:
            return
        scheduler.clear_interval(self.poll_key)
        if wanted is not None:
            scheduler.set_interval(self.poll_key, wanted * 1000, self.refresh)

    def refresh(self) -> None:
        """Read the source in the background and publish the result (skipped while a read is under way)."""
        with self._lock:
            if self._busy:
                return
            self._busy = True
            generation = self._generation

        def job() -> None:
            update: Update | None = None
            try:
                update = self._outcome()
            finally:
                stored = self._store(update, generation)  # also ends "busy", under the same lock
            if not stored and update is not None and self.subscribers:
                # polling restarted while this read was under way, and the new period's first read was skipped as
                # busy: read again now rather than show "--" until the next tick
                self.refresh()

        try:
            self._run(job)
        except Exception as e:  # no thread for the job: do not stay "busy" for ever
            with self._lock:
                self._busy = False
            self._log.error(f"{self.name}: cannot start a read: {e!r}")

    def _outcome(self) -> Update:
        """Read the source once: how the view changes."""
        try:
            sample = self._read()
        except (NoAccess, NotAvailable, NotFound) as e:
            self._log_once(f"{self.name}: {e}")
            return _missing(e)
        except Exception as e:  # SourceOffline and anything unexpected: keep the last sample
            self._log_once(f"{self.name}: {e}" if isinstance(e, MonitorError) else f"{self.name}: {e!r}")
            return _offline(e)
        if self._last_logged is not None:
            self._log.info(f"{self.name}: reading again")
        self._last_logged = None
        if self._trace is not None:
            try:
                self._trace(self.name, sample)
            except Exception:  # a diagnostic must never stop the readings
                pass
        return _ok(sample, self._history_size)

    def _store(self, update: Update | None, generation: int) -> bool:
        """Publish a read's result and end the read; False when it is dropped. Storing and ending "busy" happen under
        one lock, so a timer tick cannot start a newer read that would be stored before this older one."""
        with self._lock:
            self._busy = False
            if update is None or generation != self._generation or not self._subscribers:
                return False  # the read failed to finish, or polling stopped (or restarted) since it began
            old = self._view
            new = update(old)
            changed = new != old
            self._view = new
            callbacks = [(k, c) for k, (c, _) in self._subscribers.items()]
        if changed:
            for key, callback in callbacks:
                self._show(key, callback, new)
        return True

    def _show(self, key: str, callback: Callable[[SourceView], None], view: SourceView) -> None:
        try:
            callback(view)
        except Exception as e:  # one key that cannot be drawn or sent must not stop the others or the poller
            try:
                self._log.error(f"showing {key}: {e!r}")
            except Exception:  # nor a log that fails
                pass

    def _log_once(self, message: str) -> None:
        if message != self._last_logged:  # a source offline for hours: do not log the same line every second
            self._log.warning(message)
            self._last_logged = message


class Subscription:
    """One key or knob following one sampler."""

    def __init__(self, key: str, sampler: Sampler, interval: float, callback: Callable[[SourceView], None]):
        self.key = key
        self.sampler = sampler
        self.interval = interval
        self._callback = callback
        self.closed = False

    def view(self) -> SourceView:
        return self.sampler.view()

    def start(self, scheduler: Scheduler) -> None:
        self.sampler.subscribe(self.key, self._on_view, scheduler, self.interval)

    def _on_view(self, view: SourceView) -> None:
        if not self.closed:  # a late view of a source this key no longer shows is dropped
            self._callback(view)

    def refresh(self) -> None:
        self.sampler.refresh()

    def close(self) -> None:
        self.closed = True
        self.sampler.unsubscribe(self.key)


def _sensor_key(options: SensorOptions) -> str:
    return f"lhm:{options.lhm_port}" if options.lhm else "builtin"


class SamplerRegistry:
    """One sampler per source and instance, and the lists for the property inspector's menus."""

    def __init__(
        self,
        machine: Machine,
        run_in_background: TaskRunner = start_thread,
        log: Log | None = None,
        trace: Trace | None = None,
    ):
        self.machine = machine
        self._trace = trace
        self._run = run_in_background
        self._log = log or NullLog()
        self._lock = threading.Lock()
        self._samplers: dict[str, Sampler] = {}

    def sampler(self, source: str, instance: str = "", sensors: SensorOptions | None = None) -> Sampler:
        """The sampler of `source` ("cpu", "gpu", "memory", "disk", "network" or "sensors") for one instance (a
        GPU, volume or adapter id; "" = the default one). Sensor samplers are keyed by their source options."""
        options = sensors or SensorOptions()
        name = f"sensors|{_sensor_key(options)}" if source == "sensors" else f"{source}|{instance}"
        with self._lock:
            s = self._samplers.get(name)
            if s is None:
                read = self._reader(source, instance, options)
                s = self._samplers[name] = Sampler(name, read, self._run, self._log, trace=self._trace)
            return s

    def _reader(self, source: str, instance: str, options: SensorOptions) -> Callable[[], Any]:
        m = self.machine
        if source == "cpu":
            return m.cpu.read
        if source == "memory":
            return m.memory.read
        if source == "gpu":
            return lambda: m.gpus.read(instance)
        if source == "disk":
            return lambda: m.disks.read(instance)
        if source == "network":
            return lambda: m.network.read(instance)
        if source == "sensors":
            holder: list[Any] = []

            def read_sensors() -> Any:
                if not holder:  # built on the first read (in the background): LibreHardwareMonitor's client
                    holder.append(m.sensors(options))
                return holder[0].read()

            return read_sensors
        raise KeyError(f"unknown source {source!r}")

    def subscription(
        self,
        key: str,
        source: str,
        instance: str,
        interval: float,
        callback: Callable[[SourceView], None],
        sensors: SensorOptions | None = None,
    ) -> Subscription:
        """A subscription for one key or knob; call `start(scheduler)` on it, and `close()` when it goes."""
        return Subscription(key, self.sampler(source, instance, sensors), interval, callback)

    def list_instances(
        self,
        action: str,
        sensors: SensorOptions | None,
        callback: Callable[[list[use_cases.Choice], str | None], None],
    ) -> None:
        """The choices for an action's instance menu, in the background: `callback(choices, error)`."""

        def job() -> None:
            try:
                choices, error = use_cases.instances(self.machine, action, sensors or SensorOptions()), None
            except MonitorError as e:
                choices, error = [], f"{e.caption}: {e}"
            except Exception as e:
                self._log.warning(f"cannot list the choices of {action}: {e!r}")
                choices, error = [], str(e)
            callback(choices, error)

        self._run(job)
