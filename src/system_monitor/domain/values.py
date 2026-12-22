"""How numbers are written on a key or knob: short, ASCII except the degree sign (which the built-in font has).

Sizes use binary units with the familiar names (1 GB = 1024^3 bytes), as Windows Explorer and Task Manager do;
rates use decimal units (1 Mb/s = 1,000,000 bits per second), as network tools do.
"""

from __future__ import annotations

import math

NONE = "--"  # no reading yet
NA = "N/A"  # this machine cannot give it

DEGREES = "\u00b0C"


def _finite(value: float | None) -> bool:
    return value is not None and not (isinstance(value, float) and (math.isnan(value) or math.isinf(value)))


def sig3(value: float) -> str:
    """Three significant digits at most: 4.71, 18.4, 790 (and 1234 stays 1234)."""
    a = abs(value)
    if a < 9.995:
        return f"{value:.2f}"
    if a < 99.95:
        return f"{value:.1f}"
    return f"{value:.0f}"


def whole(value: float) -> str:
    """Rounded half up to an integer, as people read gauges (32.5 -> 33)."""
    return str(int(math.floor(value + 0.5)))


def percent(value: float | None) -> tuple[str, str]:
    return (whole(value), "%") if _finite(value) else (NONE, "%")


def temperature(value: float | None) -> tuple[str, str]:
    return (whole(value), DEGREES) if _finite(value) else (NONE, DEGREES)


def clock(mhz: float | None) -> tuple[str, str]:
    if not _finite(mhz):
        return NONE, "GHz"
    if mhz >= 1000:
        return sig3(mhz / 1000), "GHz"
    return whole(mhz), "MHz"


_SIZES = ("B", "KB", "MB", "GB", "TB", "PB")


def size(n: float | None) -> tuple[str, str]:
    """Bytes in binary units: 790 GB, 1.86 TB, 18.4 GB."""
    if not _finite(n):
        return NONE, "GB"
    value, unit = float(n), 0
    while value >= 1024 and unit < len(_SIZES) - 1:  # 1007 GB stays "1007 GB" rather than "0.98 TB"
        value /= 1024
        unit += 1
    return (whole(value) if unit == 0 else sig3(value)), _SIZES[unit]


def size_text(n: float | None) -> str:
    text, unit = size(n)
    return f"{text} {unit}"


_BITS = ("b/s", "kb/s", "Mb/s", "Gb/s", "Tb/s")
_BYTES = ("B/s", "KB/s", "MB/s", "GB/s", "TB/s")


def rate(bytes_per_second: float | None, bits: bool = False) -> tuple[str, str]:
    """A throughput in decimal units, in bits (network) or bytes (disks) per second."""
    units = _BITS if bits else _BYTES
    if not _finite(bytes_per_second):
        return NONE, units[2]
    value, unit = float(bytes_per_second) * (8 if bits else 1), 0
    while value >= 999.5 and unit < len(units) - 1:
        value /= 1000
        unit += 1
    return (whole(value) if unit == 0 else sig3(value)), units[unit]


def rate_text(bytes_per_second: float | None, bits: bool = False) -> str:
    text, unit = rate(bytes_per_second, bits)
    return f"{text} {unit}"


def rpm(value: float | None) -> tuple[str, str]:
    return (whole(value), "rpm") if _finite(value) else (NONE, "rpm")


def watts(value: float | None) -> tuple[str, str]:
    if not _finite(value):
        return NONE, "W"
    return (f"{value:.1f}" if value < 9.95 else whole(value)), "W"


def joined(text: str, unit: str) -> str:
    """ "33 %" or "37°C" (no space before the degree sign)."""
    if text in (NONE, NA):
        return text
    return f"{text}{unit}" if unit == DEGREES else f"{text} {unit}"


def ascii_text(text: str, fallback: str) -> str:
    """`text` when every character can be drawn with the built-in font (printable ASCII and the degree sign), else
    `fallback`: localised adapter names ("イーサネット") would come out as boxes."""
    cleaned = " ".join(text.split())
    if cleaned and all(32 <= ord(c) < 127 or c == "\u00b0" for c in cleaned):
        return cleaned
    return fallback


def clamp_percent(value: float | None) -> float | None:
    if not _finite(value):
        return None
    return max(0.0, min(100.0, float(value)))
