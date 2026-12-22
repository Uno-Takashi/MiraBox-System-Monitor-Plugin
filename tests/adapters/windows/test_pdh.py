"""The PDH counter set (adapters/windows/pdh.py) over a fake pdh.dll."""

import pytest

from system_monitor.adapters.windows import pdh as P
from system_monitor.adapters.windows.pdh import Counter, CounterSet, PdhError

from .fakes import Clock, FakePdh

UTILITY = "\\Processor Information(_Total)\\% Processor Utility"
FREQUENCY = "\\Processor Information(_Total)\\Processor Frequency"
IDLE = "\\PhysicalDisk(*)\\% Idle Time"
QUEUE = "\\PhysicalDisk(*)\\Current Disk Queue Length"

COUNTERS = (
    Counter("utility", UTILITY, rate=True, nocap=True),
    Counter("frequency", FREQUENCY),
    Counter("idle", IDLE, rate=True),
    Counter("queue", QUEUE),
)


def values() -> dict:
    return {
        UTILITY: {"": 65.1},
        FREQUENCY: {"": 3200.0},
        IDLE: {"0 D: E:": 0.5, "1 C:": 94.0, "_Total": 47.2},
        QUEUE: {"0 D: E:": 2.0, "1 C:": 0.0, "_Total": 2.0},
    }


def make(fake: FakePdh | None = None, clock: Clock | None = None) -> tuple[CounterSet, FakePdh, Clock]:
    fake = fake or FakePdh(values())
    clock = clock or Clock()
    return CounterSet(COUNTERS, lambda: fake, clock), fake, clock


def test_counter_properties():
    assert Counter("a", IDLE).wildcard and not Counter("a", UTILITY).wildcard
    assert Counter("a", UTILITY).format == P.PDH_FMT_DOUBLE
    assert Counter("a", UTILITY, nocap=True).format == P.PDH_FMT_DOUBLE | P.PDH_FMT_NOCAP100


def test_rate_counters_need_a_second_collection():
    counters, fake, clock = make()
    first = counters.read()
    assert first == {"utility": {}, "frequency": {"": 3200.0}, "idle": {}, "queue": values()[QUEUE]}
    clock.advance(1)
    second = counters.read()
    assert second["utility"] == {"": 65.1}
    assert second["idle"] == {"0 D: E:": 0.5, "1 C:": 94.0, "_Total": 47.2}
    assert fake.formats[UTILITY] == P.PDH_FMT_DOUBLE | P.PDH_FMT_NOCAP100
    assert fake.formats[IDLE] == P.PDH_FMT_DOUBLE
    assert fake.collections == 2 and len(fake.counters) == 4  # added once


def test_a_read_soon_after_another_reuses_the_collection():
    counters, fake, clock = make()
    counters.read()
    clock.advance(0.1)
    counters.read()
    assert fake.collections == 1
    clock.advance(0.2)
    counters.read()
    assert fake.collections == 2


def test_a_counter_the_system_lacks_stays_empty():
    fake = FakePdh(values())
    fake.missing.add(UTILITY)
    counters, _, clock = make(fake)
    counters.read()
    clock.advance(1)
    read = counters.read()
    assert read["utility"] == {} and read["frequency"] == {"": 3200.0}


@pytest.mark.parametrize("failure", ["status", "oserror", "attribute"])
def test_a_query_that_cannot_open_is_retried_later(failure):
    fake = FakePdh(values())
    loads = []

    def loader():
        loads.append(1)
        if failure == "oserror" and len(loads) == 1:
            raise OSError("pdh.dll not found")
        if failure == "attribute" and len(loads) == 1:
            raise AttributeError("WinDLL")
        return fake

    if failure == "status":
        fake.open_status = 0xC0000BB8
    clock = Clock()
    counters = CounterSet(COUNTERS, loader, clock)
    empty = {"utility": {}, "frequency": {}, "idle": {}, "queue": {}}
    assert counters.read() == empty
    clock.advance(10)
    assert counters.read() == empty and len(loads) == 1  # not retried yet
    fake.open_status = 0
    clock.advance(CounterSet.retry_seconds)
    assert counters.read()["frequency"] == {"": 3200.0}


def test_a_failed_collection_gives_nothing_and_does_not_count():
    counters, fake, clock = make()
    fake.collect_status = P.PDH_NO_DATA
    assert counters.read() == {"utility": {}, "frequency": {}, "idle": {}, "queue": {}}
    fake.collect_status = 0
    clock.advance(1)
    assert counters.read()["utility"] == {}  # still the first good collection
    clock.advance(1)
    assert counters.read()["utility"] == {"": 65.1}


def test_invalid_single_values():
    counters, fake, clock = make()
    fake.format_status[FREQUENCY] = P.PDH_INVALID_DATA
    assert counters.read()["frequency"] == {}
    del fake.format_status[FREQUENCY]
    fake.cstatus[FREQUENCY] = 0xC0000BBA
    clock.advance(1)
    assert counters.read()["frequency"] == {}
    fake.cstatus[FREQUENCY] = P.PDH_CSTATUS_NEW_DATA
    clock.advance(1)
    assert counters.read()["frequency"] == {"": 3200.0}


def test_array_items_without_a_valid_value_or_a_name_are_left_out():
    fake = FakePdh(values())
    fake.values[QUEUE] = {"0 D: E:": 1.0, None: 5.0, "1 C:": 3.0}
    fake.invalid[QUEUE] = {"1 C:"}
    counters, _, _ = make(fake)
    assert counters.read()["queue"] == {"0 D: E:": 1.0}


def test_arrays_without_instances_or_failing():
    fake = FakePdh(values())
    fake.values[QUEUE] = {}
    fake.format_status[IDLE] = 0xC0000BB9
    counters, _, clock = make(fake)
    counters.read()
    clock.advance(1)
    read = counters.read()
    assert read["queue"] == {} and read["idle"] == {}


def test_an_array_that_grows_between_the_calls_is_asked_again():
    fake = FakePdh(values())
    fake.grow = 1
    counters, _, _ = make(fake)
    assert counters.read()["queue"] == values()[QUEUE]


def test_an_array_that_keeps_growing_gives_up():
    fake = FakePdh(values())
    fake.grow = 10
    counters, _, _ = make(fake)
    assert counters.read()["queue"] == {}


def test_close_and_open_again():
    counters, fake, clock = make()
    counters.close()  # not open yet: nothing to do
    assert fake.closed == []
    counters.read()
    first = next(iter(fake.queries))
    counters.close()
    assert fake.closed == [first] and fake.queries == set()
    clock.advance(1)
    read = counters.read()  # a new query: the rate counters start again
    assert read["utility"] == {} and read["frequency"] == {"": 3200.0}
    assert len(fake.queries) == 1


def test_pdh_error_message():
    e = PdhError("PdhCollectQueryData", -1073738810)
    assert e.status == 0xC0000BC6 and "0xC0000BC6" in str(e) and isinstance(e, OSError)


def test_after_a_long_pause_rates_wait_for_the_next_collection():
    """Polling stopped while no key showed it: the first collection after the pause would give the average over
    minutes, so rate counters stay empty until the next one."""
    counters, fake, clock = make()
    counters.read()
    clock.advance(1)
    assert counters.read()["utility"] == {"": 65.1}
    clock.advance(CounterSet.max_gap + 1)
    again = counters.read()
    assert again["utility"] == {} and again["frequency"] == {"": 3200.0}
    clock.advance(1)
    assert counters.read()["utility"] == {"": 65.1}
