"""The NAMD recorder records the time as seconds per simulated nanosecond, 86,400 x days/ns.

A NAMD record's time was NAMD's WallClock, the wall-clock time of the whole run, which grows with the number of steps
the run takes, so runs of one case with different step counts did not compare. apps/NAMD/dynamodb/record-benchmark.sh
now records time_to_solution_seconds as 86,400 x days/ns (--days-per-ns or DAYS_PER_NS, the flag wins, or else the
last "Benchmark time:" line of namd.out), to four decimals with the trailing zeros taken off, when the days/ns is
above 0, and keeps NAMD's WallClock (--time-to-solution or TIME_TO_SOLUTION, which x86/namd-benchmark.sbatch sets to
it, or else namd.out's "WallClock:" line) as wallclock_seconds. With no days/ns above 0 there is no time, and a NOTE
says so. A --char or --metric wallclock_seconds given by the caller wins.

These tests run the NAMD recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with the
stubs of tests/recorder_harness.py. The namd.out files are written by the tests, with synthetic values, in the layout
of NAMD's own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_namd_rate.py -q
"""

from __future__ import annotations

import json

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

ARGS = ("--instance-type", "hpc7a.96xlarge", "--os", "Amazon Linux 2023", "--num-cores", "192", "--num-nodes", "1",
        "--mpi", "openmpi", "--version", "1.0", "--case", "synthetic-case", "--source", "TestSuite")
NOTE = ("NOTE: time_to_solution_seconds not recorded: no days/ns above 0 given or in namd.out (the time is 86,400 x "
        "days/ns).")
DAYS_PER_NS_HELP = ("The record's time, time_to_solution_seconds, is 86,400 x days/ns (seconds per simulated ns) "
                    "when the days/ns is above 0; NAMD's WallClock (--time-to-solution, or namd.out's WallClock: "
                    "line) is kept as wallclock_seconds.")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def namd_out(work, days="0.625", wallclock="321.250000"):
    """A namd.out in <work>/run: an earlier "Benchmark time:" line, then the last one with `days`, and the closing
    WallClock: line with `wallclock`."""
    lines = ["Info: NAMD 9.8.7 for Linux-AVX512-MPI-smp", "Info: 456789 ATOMS",
             "Info: Initial time: 96 CPUs 0.2 s/step 2.3 days/ns 500 MB memory",
             "Info: Benchmark time: 96 CPUs 0.1 s/step 0.75 days/ns 500 MB memory",
             f"Info: Benchmark time: 96 CPUs 0.1 s/step {days} days/ns 500 MB memory",
             f"WallClock: {wallclock}  CPUTime: 300.000000  Memory: 500.000000 MB"]
    run_dir = work / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "namd.out").write_text("\n".join(lines) + "\n")


def record(work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder("NAMD", work, tools, "--no-put", *ARGS, *args, full=False, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


@pytest.mark.parametrize("days, time", [("0.625", "54000"), ("1.5e-05", "1.296"), ("2.5E-3", "216"),
                                        ("0.0123456", "1066.6598")])
def test_namd_out_gives_the_time_from_its_days_per_ns_and_keeps_the_wallclock(days, time, tmp_path, tools):
    namd_out(tmp_path, days=days)
    _, result = record(tmp_path, tools)
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert raw["time_to_solution_seconds"] == {"N": time}, raw
    assert raw["wallclock_seconds"] == {"N": "321.250000"}, raw
    assert NOTE not in result.stderr, result.stderr


def test_the_flags_and_the_variables_give_the_time_and_the_wallclock(tmp_path, tools):
    item, _ = record(tmp_path / "flags", tools, "--days-per-ns", "0.5", "--time-to-solution", "99")
    assert (item["time_to_solution_seconds"], item["wallclock_seconds"]) == (43200, 99), item
    launcher = {"DAYS_PER_NS": "0.25", "TIME_TO_SOLUTION": "12.500000"}
    item, _ = record(tmp_path / "variables", tools, env=launcher)
    assert (item["time_to_solution_seconds"], item["wallclock_seconds"]) == (21600, 12.5), item
    item, _ = record(tmp_path / "both", tools, "--days-per-ns", "0.5", env=launcher)
    assert (item["time_to_solution_seconds"], item["wallclock_seconds"]) == (43200, 12.5), item


def test_a_days_per_ns_of_0_gives_no_time_and_a_note_and_the_wallclock_is_kept(tmp_path, tools):
    namd_out(tmp_path, days="0")
    item, result = record(tmp_path, tools)
    assert "time_to_solution_seconds" not in item and item["wallclock_seconds"] == 321.25, item
    assert NOTE in result.stderr.splitlines(), result.stderr


def test_with_no_days_per_ns_a_time_given_is_the_wallclock_and_a_note_says_so(tmp_path, tools):
    item, result = record(tmp_path, tools, "--time-to-solution", "99")
    assert "time_to_solution_seconds" not in item and item["wallclock_seconds"] == 99, item
    assert NOTE in result.stderr.splitlines(), result.stderr


@pytest.mark.parametrize("given, value", [(("--metric", "wallclock_seconds=5"), 5),
                                          (("--char", "wallclock_seconds=6"), "6")])
def test_the_callers_wallclock_seconds_wins(given, value, tmp_path, tools):
    namd_out(tmp_path)
    item, result = record(tmp_path, tools, *given)
    assert item["wallclock_seconds"] == value and item["time_to_solution_seconds"] == 54000, item
    assert result.saved()[0].read_text().count('"wallclock_seconds"') == 1


def test_help_places_the_rule_under_days_per_ns(tmp_path, tools):
    result = rh.run(rh.recorder("NAMD"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --days-per-ns X ")]
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith(" " * 30))
    entry = " ".join(line.strip() for line in lines[start:end])
    assert DAYS_PER_NS_HELP in entry, entry


def test_the_rate_is_as_before_and_each_name_is_recorded_once(tmp_path, tools):
    """Guard: the days/ns and ns/day are read as before, and the item names each attribute once."""
    namd_out(tmp_path)
    item, result = record(tmp_path, tools, "--time-to-solution", "99")
    assert (item["days_per_ns"], item["ns_per_day"]) == (0.625, 1.6), item
    def unique(pairs):
        names = [name for name, _ in pairs]
        assert len(names) == len(set(names)), names
        return dict(pairs)
    json.loads(result.saved()[0].read_text(), object_pairs_hook=unique)
