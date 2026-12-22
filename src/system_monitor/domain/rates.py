"""Rates from cumulative counters (bytes received, bytes read): pure, the caller passes the clock."""

from __future__ import annotations

from dataclasses import dataclass

MAX_GAP = 15.0  # seconds: a longer pause (polling stopped while no key showed it) restarts the rates
MIN_GAP = 0.1  # seconds: a reading sooner than this after the previous one is noise; the older one stays the base


@dataclass
class RateMeter:
    """Turns successive counter readings into per-second rates. The first reading gives None (no interval yet);
    a counter that went backwards (a wrap, an adapter reset) or a gap longer than `max_gap` (an average over minutes
    would be shown as the current rate) restarts the meter."""

    _last: dict[str, tuple[float, float]] | None = None
    max_gap: float = MAX_GAP
    min_gap: float = MIN_GAP

    def rate(self, name: str, counter: float, now: float) -> float | None:
        """The rate since the previous reading of `name`. A reading less than `min_gap` after it gives None and keeps
        the previous one as the base (a few milliseconds of counters are noise, and a read repeated at once must not
        spoil the next one)."""
        if self._last is None:
            self._last = {}
        previous = self._last.get(name)
        if previous is not None and 0 <= now - previous[1] < self.min_gap:
            return None
        self._last[name] = (counter, now)
        if previous is None:
            return None
        last_counter, last_time = previous
        elapsed = now - last_time
        if elapsed <= 0 or elapsed > self.max_gap or counter < last_counter:
            return None
        return (counter - last_counter) / elapsed

    def forget(self, keep: set[str]) -> None:
        """Drop the counters not in `keep` (adapters or drives that went away)."""
        if self._last:
            self._last = {k: v for k, v in self._last.items() if k in keep}
