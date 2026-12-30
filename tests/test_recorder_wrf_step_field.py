"""The WRF recorder sums each step's own time when no time is given.

With no time given, apps/WRF/dynamodb/record-benchmark.sh sums the "Timing for main" lines of the run directory's
rsl.error.0000 (or another rsl.error.* or log.wrf with steps). It took each line's ninth field, which is the step's
time on a fixed-time-step line ("Timing for main: time <date> on domain 1: <s> elapsed seconds") but not on an
adaptive-time-step line ("Timing for main (dt= <s>): time <date> on domain 1: <s> elapsed seconds", two fields
more), so a run with an adaptive time step summed to nothing or too little. The recorder now takes the number before
"elapsed seconds" on each line that ends with those words, as apps/WRF/lib/wrf-step-timing.sh reads it, after
taking a carriage return off the line.

These tests run the WRF recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with the
stubs of tests/recorder_harness.py. The rsl files are written by the tests, with synthetic values, in the layout of
WRF's own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_wrf_step_field.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

# The synthetic run's description without its time (the harness's RUN_ARGS give --time-to-solution 100).
NO_TIME_ARGS = tuple(arg for i, arg in enumerate(rh.RUN_ARGS)
                     if arg != "--time-to-solution" and rh.RUN_ARGS[i - 1] != "--time-to-solution")


def fixed_step(clock: str, seconds: str) -> str:
    return f"Timing for main: time 2026-01-15_00:{clock} on domain   1:    {seconds} elapsed seconds"


def adaptive_step(clock: str, seconds: str) -> str:
    return f"Timing for main (dt= 15.00): time 2026-01-15_00:{clock} on domain   1:    {seconds} elapsed seconds"


def rsl_text(steps: list[str], newline: str = "\n") -> str:
    """An rsl.error.0000 in WRF's layout, with synthetic values: the start, the given steps, a history write between
    them (never a step), and the end."""
    lines = ["taskid: 0 hostname: node-1",
             " Ntasks in X            8 , ntasks in Y           12",
             "WRF V4.6.1 MODEL",
             *steps[:1],
             "Timing for Writing wrfout_d01_2026-01-15_00:00:15 for domain        1:    3.21000 elapsed seconds",
             *steps[1:],
             "d01 2026-01-15_00:01:00 wrf: SUCCESS COMPLETE WRF"]
    return newline.join(lines) + newline


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(work, tools, rsl: str, *, given: bool = False):
    """Record the synthetic run with --no-put after writing `rsl` as the run directory's rsl.error.0000, with no time
    given (unless given is True: the harness's 100 s); the item saved."""
    (work / "run").mkdir(parents=True, exist_ok=True)
    (work / "run" / "rsl.error.0000").write_bytes(rsl.encode())
    if given:
        result = rh.run_recorder("WRF", work, tools, "--no-put")
    else:
        result = rh.run_recorder("WRF", work, tools, *NO_TIME_ARGS, "--no-put", full=False)
    assert result.returncode == 0, result.stderr
    return result.saved_item()

ADAPTIVE = [adaptive_step("00:15", "1.25000"), adaptive_step("00:30", "1.50000"), adaptive_step("00:45", "2.00000")]
FIXED = [fixed_step("00:15", "0.50000"), fixed_step("00:30", "0.75000")]


def test_adaptive_time_step_lines_are_summed(tmp_path, tools):
    item = record(tmp_path, tools, rsl_text(ADAPTIVE))
    assert item.get("time_to_solution_seconds") == 4.75, item


def test_a_mix_of_fixed_and_adaptive_lines_is_summed(tmp_path, tools):
    item = record(tmp_path, tools, rsl_text([*FIXED, adaptive_step("00:45", "1.25000")]))
    assert item.get("time_to_solution_seconds") == 2.5, item


def test_carriage_returns_are_taken_off(tmp_path, tools):
    item = record(tmp_path, tools, rsl_text(ADAPTIVE, newline="\r\n"))
    assert item.get("time_to_solution_seconds") == 4.75, item


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_fixed_time_step_lines_sum_as_before(newline, tmp_path, tools):
    """Guard: on fixed-time-step lines the ninth field and the number before "elapsed seconds" agree."""
    item = record(tmp_path, tools, rsl_text(FIXED, newline=newline))
    assert item.get("time_to_solution_seconds") == 1.25, item


def test_a_time_given_is_kept_and_nothing_is_read(tmp_path, tools):
    """Guard: with a time given, the rsl file is not read."""
    item = record(tmp_path, tools, rsl_text(ADAPTIVE), given=True)
    assert item.get("time_to_solution_seconds") == 100, item
