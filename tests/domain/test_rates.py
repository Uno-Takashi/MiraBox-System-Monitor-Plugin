"""Rates from cumulative counters."""

from system_monitor.domain.rates import MAX_GAP, MIN_GAP, RateMeter


def test_the_first_reading_gives_no_rate():
    assert RateMeter().rate("eth0", 1000.0, 10.0) is None


def test_a_rate_per_second():
    meter = RateMeter()
    meter.rate("eth0", 1000.0, 10.0)
    assert meter.rate("eth0", 3000.0, 12.0) == 1000.0
    assert meter.rate("eth0", 3500.0, 12.5) == 1000.0
    assert meter.rate("eth0", 3500.0, 13.5) == 0.0  # idle


def test_each_counter_on_its_own():
    meter = RateMeter()
    meter.rate("rx", 0.0, 0.0)
    assert meter.rate("tx", 0.0, 1.0) is None  # its own first reading
    assert meter.rate("rx", 100.0, 1.0) == 100.0
    assert meter.rate("tx", 50.0, 2.0) == 50.0


def test_a_counter_that_went_backwards_restarts_the_meter():
    meter = RateMeter()
    meter.rate("eth0", 5000.0, 1.0)
    assert meter.rate("eth0", 100.0, 2.0) is None  # a wrap or an adapter reset: no rate...
    assert meter.rate("eth0", 600.0, 3.0) == 500.0  # ...then from the new value


def test_no_time_elapsed_gives_no_rate():
    meter = RateMeter()
    meter.rate("eth0", 0.0, 5.0)
    assert meter.rate("eth0", 100.0, 5.0) is None
    assert meter.rate("eth0", 200.0, 4.0) is None  # the clock went back
    assert meter.rate("eth0", 300.0, 5.0) == 100.0


def test_forget_drops_the_counters_not_kept():
    meter = RateMeter()
    meter.forget({"eth0"})  # nothing read yet: fine
    meter.rate("eth0", 0.0, 0.0)
    meter.rate("wlan0", 0.0, 0.0)
    meter.forget({"eth0", "never"})
    assert meter.rate("eth0", 10.0, 1.0) == 10.0
    assert meter.rate("wlan0", 10.0, 1.0) is None  # forgotten: starts again
    meter.forget(set())
    meter.forget(set())  # empty already: fine
    assert meter.rate("eth0", 20.0, 2.0) is None


def test_a_long_gap_restarts_the_meter():
    meter = RateMeter()
    assert meter.rate("x", 0, 0.0) is None
    assert meter.rate("x", 100, 1.0) == 100.0
    assert meter.rate("x", 10_000, 1.0 + MAX_GAP + 1) is None  # not the average over the pause
    assert meter.rate("x", 10_200, 3.0 + MAX_GAP) == 200.0  # and from there on as before
    assert RateMeter(max_gap=1.0).rate("y", 0, 0.0) is None


def test_a_reading_sooner_than_min_gap_keeps_the_older_base():
    meter = RateMeter()
    meter.rate("x", 0, 0.0)
    assert meter.rate("x", 7, 0.005) is None  # a few milliseconds: noise, the base stays
    assert meter.rate("x", 1000, 1.0) == 1000.0  # measured from t=0
    assert MIN_GAP == 0.1
