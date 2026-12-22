"""Parts of scripts/exe_smoke.py that can be checked without a binary: reading the log across a rotation, and the
check of the traced CPU readings."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("exe_smoke", ROOT / "scripts" / "exe_smoke.py")
exe_smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exe_smoke)


def test_log_tail_reads_what_was_written_since_the_offset(tmp_path):
    log = tmp_path / "plugin.log"
    assert exe_smoke.log_tail(log, 0) == ""
    log.write_text("old line\n", encoding="utf-8", newline="\n")
    offset = log.stat().st_size
    with log.open("a", encoding="utf-8", newline="\n") as f:
        f.write("reading cpu|: new\n")
    assert exe_smoke.log_tail(log, offset) == "reading cpu|: new\n"


def test_log_tail_follows_a_rotation(tmp_path):
    """The handler renamed plugin.log to plugin.log.1 during the run and started a new one: the new lines of both."""
    log = tmp_path / "plugin.log"
    log.write_text("x" * 100 + "\n", encoding="utf-8", newline="\n")
    offset = log.stat().st_size
    with log.open("a", encoding="utf-8", newline="\n") as f:
        f.write("before the rotation\n")
    log.rename(tmp_path / "plugin.log.1")
    log.write_text("after\n", encoding="utf-8", newline="\n")
    assert exe_smoke.log_tail(log, offset) == "before the rotation\nafter\n"
    (tmp_path / "plugin.log.1").unlink()
    assert exe_smoke.log_tail(log, offset) == "after\n"  # the rotated file already gone: the new one whole


def test_the_cpu_check_wants_one_plausible_reading():
    line = "reading cpu|: CpuSample(usage={u}, utility=None, core_max={c}, clock_mhz=None, cores=4)\n"
    exe_smoke.cpu_readings_are_plausible(line.format(u="None", c="None") + line.format(u="12.5", c="97.0"))
    with pytest.raises(exe_smoke.SmokeFailure, match="no plausible CPU reading"):
        exe_smoke.cpu_readings_are_plausible(line.format(u="0.0", c="0.0") * 3)
    with pytest.raises(exe_smoke.SmokeFailure, match="none"):
        exe_smoke.cpu_readings_are_plausible("nothing traced\n")
