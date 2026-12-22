"""How numbers are written on a key or knob."""

import math

import pytest

from system_monitor.domain import values as v

GIB, TIB = 1024**3, 1024**4
MISSING = [None, math.nan, math.inf, -math.inf]


def test_the_markers():
    assert (v.NONE, v.NA, v.DEGREES) == ("--", "N/A", "\u00b0C")


@pytest.mark.parametrize(
    "value, text",
    [
        (0, "0.00"),
        (4.71, "4.71"),
        (9.994, "9.99"),
        (9.995, "10.0"),  # would be "10.00" (four digits) with two decimals
        (18.44, "18.4"),
        (99.94, "99.9"),
        (99.95, "100"),  # would be "100.0"
        (790.4, "790"),
        (1234, "1234"),  # never shortened
        (-4.71, "-4.71"),
        (-9.995, "-10.0"),
        (-99.95, "-100"),
    ],
)
def test_sig3(value, text):
    assert v.sig3(value) == text


@pytest.mark.parametrize(
    "value, text",
    [(32.5, "33"), (32.49, "32"), (2.5, "3"), (3.5, "4"), (0, "0"), (99.5, "100"), (-0.5, "0"), (-0.6, "-1"), (7, "7")],
)
def test_whole_rounds_half_up(value, text):
    assert v.whole(value) == text  # not to even, as round() would (2.5 -> 2)


def test_percent():
    assert v.percent(33.4) == ("33", "%")
    assert v.percent(0) == ("0", "%")
    assert v.percent(100) == ("100", "%")
    for value in MISSING:
        assert v.percent(value) == ("--", "%")


def test_temperature_has_the_degree_sign():
    assert v.temperature(37.2) == ("37", "\u00b0C")
    assert v.temperature(36.5) == ("37", "°C")
    for value in MISSING:
        assert v.temperature(value) == ("--", "°C")


@pytest.mark.parametrize(
    "mhz, shown",
    [
        (210, ("210", "MHz")),
        (999.4, ("999", "MHz")),
        (1000, ("1.00", "GHz")),
        (3200, ("3.20", "GHz")),
        (4712, ("4.71", "GHz")),
        (12345, ("12.3", "GHz")),
    ],
)
def test_clock(mhz, shown):
    assert v.clock(mhz) == shown


def test_clock_without_a_reading():
    for value in MISSING:
        assert v.clock(value) == ("--", "GHz")


@pytest.mark.parametrize(
    "n, shown",
    [
        (0, ("0", "B")),
        (1023, ("1023", "B")),
        (1024, ("1.00", "KB")),  # binary units: 1 KB = 1024 bytes
        (1536, ("1.50", "KB")),
        (1023 * 1024, ("1023", "KB")),
        (1024**2, ("1.00", "MB")),
        (int(18.4 * GIB), ("18.4", "GB")),
        (790 * GIB, ("790", "GB")),
        (1007 * GIB, ("1007", "GB")),  # stays in GB rather than "0.98 TB"
        (1024 * GIB, ("1.00", "TB")),
        (int(1.86 * TIB), ("1.86", "TB")),
        (1024**5, ("1.00", "PB")),
        (2000 * 1024**5, ("2000", "PB")),  # the largest unit
        (2.5 * GIB, ("2.50", "GB")),
    ],
)
def test_size(n, shown):
    assert v.size(n) == shown


def test_size_without_a_reading_and_as_text():
    for value in MISSING:
        assert v.size(value) == ("--", "GB")
    assert v.size_text(1024) == "1.00 KB"
    assert v.size_text(790 * GIB) == "790 GB"
    assert v.size_text(None) == "-- GB"


@pytest.mark.parametrize(
    "rate, shown",
    [
        (0, ("0", "B/s")),
        (999, ("999", "B/s")),
        (999.4, ("999", "B/s")),
        (999.5, ("1.00", "KB/s")),  # decimal units, and never "1000 B/s"
        (800_000, ("800", "KB/s")),
        (1_000_000, ("1.00", "MB/s")),
        (12_400_000, ("12.4", "MB/s")),
        (999_499_999, ("999", "MB/s")),
        (2.5e9, ("2.50", "GB/s")),
        (1e15, ("1000", "TB/s")),  # the largest unit
    ],
)
def test_rate_in_bytes(rate, shown):
    assert v.rate(rate) == shown
    assert v.rate(rate, bits=False) == shown


@pytest.mark.parametrize(
    "rate, shown",
    [
        (0, ("0", "b/s")),
        (100, ("800", "b/s")),
        (125, ("1.00", "kb/s")),
        (10_000, ("80.0", "kb/s")),
        (125_000, ("1.00", "Mb/s")),
        (1_250_000, ("10.0", "Mb/s")),
        (312_500_000, ("2.50", "Gb/s")),
        (125e9, ("1.00", "Tb/s")),
        (125e12, ("1000", "Tb/s")),  # the largest unit
    ],
)
def test_rate_in_bits(rate, shown):
    assert v.rate(rate, bits=True) == shown


def test_rate_without_a_reading_and_as_text():
    for value in MISSING:
        assert v.rate(value) == ("--", "MB/s")
        assert v.rate(value, bits=True) == ("--", "Mb/s")
    assert v.rate_text(1_200_000) == "1.20 MB/s"
    assert v.rate_text(125_000, bits=True) == "1.00 Mb/s"
    assert v.rate_text(None, True) == "-- Mb/s"


def test_rpm():
    assert v.rpm(1234.5) == ("1235", "rpm")
    assert v.rpm(0) == ("0", "rpm")
    for value in MISSING:
        assert v.rpm(value) == ("--", "rpm")


@pytest.mark.parametrize(
    "value, shown",
    [(4.62, ("4.6", "W")), (0, ("0.0", "W")), (9.94, ("9.9", "W")), (9.95, ("10", "W")), (20.9, ("21", "W"))],
)
def test_watts(value, shown):
    assert v.watts(value) == shown
    assert v.watts(450) == ("450", "W")


def test_watts_without_a_reading():
    for value in MISSING:
        assert v.watts(value) == ("--", "W")


@pytest.mark.parametrize(
    "text, unit, joined",
    [
        ("33", "%", "33 %"),
        ("4.71", "GHz", "4.71 GHz"),
        ("37", "°C", "37°C"),  # no space before the degree sign
        ("--", "%", "--"),
        ("--", "°C", "--"),
        ("N/A", "", "N/A"),
        ("N/A", "rpm", "N/A"),
    ],
)
def test_joined(text, unit, joined):
    assert v.joined(text, unit) == joined


@pytest.mark.parametrize(
    "text, shown",
    [
        ("Ethernet", "Ethernet"),
        ("  Wi-Fi   2 ", "Wi-Fi 2"),
        ("Ethernet\t2\n", "Ethernet 2"),
        ("Nuvoton NCT6798D", "Nuvoton NCT6798D"),
        ("37°C", "37°C"),
        ("~!@#$%^&*()_+{}|:<>?", "~!@#$%^&*()_+{}|:<>?"),
        ("イーサネット", "fallback"),  # localised: the built-in font would draw boxes
        ("Ethernet 2 (イーサネット)", "fallback"),
        ("café", "fallback"),
        ("\x7f", "fallback"),
        ("", "fallback"),
        ("   ", "fallback"),
    ],
)
def test_ascii_text(text, shown):
    assert v.ascii_text(text, "fallback") == shown


@pytest.mark.parametrize(
    "value, clamped",
    [(-5, 0.0), (0, 0.0), (50, 50.0), (100, 100.0), (112.3, 100.0), (None, None), (math.nan, None), (math.inf, None)],
)
def test_clamp_percent(value, clamped):
    assert v.clamp_percent(value) == clamped
    if clamped is not None:
        assert isinstance(v.clamp_percent(value), float)
