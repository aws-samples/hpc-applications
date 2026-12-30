"""The LAMMPS recorder records LAMMPS's Total wall time as the time, and the Loop time apart.

A record's time was the time given, which the launchers take from LAMMPS's Loop time line, or else the log's Loop
time: the loop alone, without the setup and the final output that LAMMPS's own Total wall time line covers.
apps/LAMMPS/dynamodb/record-benchmark.sh reads the log it already read (the first of log.lammps, log.run and *.log in
the run directory with a "Loop time of" line); when that log has a "Total wall time: H:MM:SS" line above 0 s, that
line, in seconds, is now time_to_solution_seconds, and the time given (--time-to-solution or TIME_TO_SOLUTION), or
else the log's Loop time, is kept as loop_seconds. Without that line a time given stays the time, and else the Loop
time, as before; the throughput still comes from the Loop time line. A --char or --metric loop_seconds given by the
caller wins. --help's --time-to-solution SEC and --run-dir DIR entries say so.

These tests run the LAMMPS recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. The logs are written by the tests, with synthetic values, in the layout of
LAMMPS's own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_lammps_total_wall.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

# The synthetic run's description without its time (the harness's RUN_ARGS give --time-to-solution 100).
NO_TIME_ARGS = tuple(arg for i, arg in enumerate(rh.RUN_ARGS)
                     if arg != "--time-to-solution" and rh.RUN_ARGS[i - 1] != "--time-to-solution")
GIVEN = 100
LOOP = 61.25


def log_text(total_wall: str | None, newline: str = "\n") -> str:
    """A LAMMPS log in LAMMPS's layout, with synthetic values, closed by `Total wall time: <total_wall>` if given."""
    lines = ["LAMMPS (2 Aug 2023 - Update 3)",
             "  using 1 OpenMP thread(s) per MPI task",
             "Setting up Verlet run ...",
             "   Step          Temp          E_pair         TotEng         Press",
             "         0   1.44          -6.7733681     -4.6134356     -5.0197073",
             "     15000   0.7           -5.68          -4.63           0.72",
             f"Loop time of {LOOP} on 192 procs for 15000 steps with 32000000 atoms",
             "",
             "Performance: 21159.184 tau/day, 244.898 timesteps/s, 7.837 Gatom-step/s",
             "99.1% CPU use with 192 MPI tasks x 1 OpenMP threads"]
    if total_wall is not None:
        lines.append(f"Total wall time: {total_wall}")
    return newline.join(lines) + newline


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(work, tools, log: str | None, *args, given: bool = True):
    """Record the synthetic run (with its time of 100 s unless given is False) with --no-put, after writing `log` as
    the run directory's log.lammps; the item saved, and the run's result."""
    if log is not None:
        (work / "run").mkdir(parents=True, exist_ok=True)
        (work / "run" / "log.lammps").write_bytes(log.encode())
    if given:
        result = rh.run_recorder("LAMMPS", work, tools, "--no-put", *args)
    else:
        result = rh.run_recorder("LAMMPS", work, tools, *NO_TIME_ARGS, "--no-put", *args, full=False)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


def test_the_total_wall_time_is_the_time_and_the_time_given_loop_seconds(tmp_path, tools):
    item, result = record(tmp_path, tools, log_text("0:01:05"))
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert (raw["time_to_solution_seconds"], raw["loop_seconds"]) == ({"N": "65"}, {"N": "100"}), raw
    assert item["timesteps_per_sec"] == pytest.approx(15000 / LOOP, abs=1e-4), item


def test_with_no_time_given_the_loop_time_is_loop_seconds(tmp_path, tools):
    item, _ = record(tmp_path, tools, log_text("0:01:05"), given=False)
    assert (item["time_to_solution_seconds"], item["loop_seconds"]) == (65, LOOP), item


def test_hours_over_99_are_read(tmp_path, tools):
    item, _ = record(tmp_path, tools, log_text("123:04:05"))
    assert (item["time_to_solution_seconds"], item["loop_seconds"]) == (123 * 3600 + 4 * 60 + 5, GIVEN), item


def test_a_log_with_crlf_line_endings_is_read(tmp_path, tools):
    item, _ = record(tmp_path, tools, log_text("0:01:05", newline="\r\n"))
    assert (item["time_to_solution_seconds"], item["loop_seconds"]) == (65, GIVEN), item


def test_the_callers_loop_seconds_wins(tmp_path, tools):
    item, result = record(tmp_path, tools, log_text("0:01:05"), "--metric", "loop_seconds=77")
    assert (item["time_to_solution_seconds"], item["loop_seconds"]) == (65, 77), item
    assert result.saved()[0].read_text().count('"loop_seconds"') == 1


def test_help_says_the_run_dir_log_gives_the_time(tmp_path, tools):
    result = rh.run(rh.recorder("LAMMPS"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("    --") or line.startswith("    -h")]
    at = next(k for k, i in enumerate(starts) if lines[i].split()[0] == "--run-dir")
    entry = " ".join(" ".join(lines[starts[at]:starts[at + 1]]).split())
    assert entry == ('--run-dir DIR Dir to read LAMMPS\'s log from (default: current dir): the first of log.lammps, '
                     'log.run and *.log there with a "Loop time of" line. Its "Total wall time: H:MM:SS" line is the '
                     'time, and a time given (or else the log\'s Loop time) is then kept as loop_seconds. Lets a '
                     'launch script call the recorder with no arguments.'), entry


def test_help_says_the_logs_total_wall_time_wins_over_the_time_given(tmp_path, tools):
    result = rh.run(rh.recorder("LAMMPS"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (at,) = [i for i, line in enumerate(lines) if line.startswith("    --time-to-solution SEC ")]
    assert lines[at] == "    --time-to-solution SEC    Wall-clock time; the log's Total wall time wins.", lines[at]
    assert lines[at + 1].startswith("    --"), lines[at + 1]


def test_a_log_with_no_total_wall_time_keeps_the_time_given(tmp_path, tools):
    """Guard: a log with no Total wall time line leaves the record as before."""
    item, _ = record(tmp_path, tools, log_text(None))
    assert item["time_to_solution_seconds"] == GIVEN and "loop_seconds" not in item, item


@pytest.mark.parametrize("total_wall", ["0:00:00", "1:2:3", "0:61:00", "0:01:05 (setup excluded)"])
def test_a_total_wall_time_of_zero_or_another_form_is_not_taken(total_wall, tmp_path, tools):
    """Guard: a Total wall time line of 0 s, or not in LAMMPS's H:MM:SS form, leaves the record as before."""
    item, _ = record(tmp_path, tools, log_text(total_wall))
    assert item["time_to_solution_seconds"] == GIVEN and "loop_seconds" not in item, item


def test_with_no_log_the_time_given_stays(tmp_path, tools):
    """Guard: with no log in the run directory, the record is as before."""
    item, _ = record(tmp_path, tools, None)
    assert item["time_to_solution_seconds"] == GIVEN and "loop_seconds" not in item, item
