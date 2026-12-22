"""Repeating callbacks on one background thread.

Derived from the MiraboxSpace StreamDock-Plugin-SDK (SDPythonSDK, MIT). See THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .logger import Logger


class Timer:
    def __init__(self, tick: float = 0.1):
        self._intervals: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._tick = tick
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            now = time.monotonic()
            with self._lock:
                due = [(key, job) for key, job in self._intervals.items() if now - job["last"] >= job["delay"]]
                for _, job in due:
                    job["last"] = now
            for key, job in due:
                try:
                    job["callback"]()
                except Exception as e:  # one failing callback must not stop the others
                    Logger.error(f"timer {key}: {e}")
            time.sleep(self._tick)

    def set_interval(self, key: str, delay_ms: float, callback: Callable[[], None]) -> None:
        """Call `callback` every `delay_ms` milliseconds (the first call after one delay)."""
        with self._lock:
            self._intervals[key] = {"delay": delay_ms / 1000, "callback": callback, "last": time.monotonic()}

    def clear_interval(self, key: str) -> None:
        with self._lock:
            self._intervals.pop(key, None)
