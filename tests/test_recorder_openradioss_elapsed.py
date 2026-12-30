"""The OpenRadioss recorder records the engine's own ELAPSED TIME as the time.

A record's time was the time given, which the launchers take around mpirun, or else the last line of the engine's
output that held "ELAPSED TIME", whose last number, on a progress line, is the time still to run. apps/OpenRadioss/
dynamodb/record-benchmark.sh now reads the last line of engine.log and the *0001*.out listings in the run directory
that is all "ELAPSED TIME = <s> s" ("=" or ":", the unit optional; the progress lines go on with "REMAINING TIME="
and do not match), the engine's closing line, as the time when there is one, and then keeps a time given
(--time-to-solution or TIME_TO_SOLUTION) as engine_seconds. Without such a line a time given stays the time, as
before. A --char or --metric engine_seconds given by the caller wins. --help says so under
--time-to-solution SEC and --run-dir DIR.

These tests run the OpenRadioss recorder with --no-put (the record is saved as a JSON file, and AWS is not called),
with the stubs of tests/recorder_harness.py. The engine outputs are written by the tests, with synthetic values, in
the layout of OpenRadioss's own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_openradioss_elapsed.py -q
"""

from __future__ import annotations

import json

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

ARGS = ("--instance-type", "hpc7a.96xlarge", "--os", "Amazon Linux 2023", "--num-cores", "192", "--num-nodes", "1",
        "--mpi", "openmpi", "--version", "1.0", "--case", "synthetic-case", "--source", "TestSuite")
PROGRESS = [" ELAPSED TIME=        118.40 s  REMAINING TIME=          2.10 s",
            " ELAPSED TIME=        120.80 s  REMAINING TIME=          0.70 s"]
CLOSING = " ELAPSED TIME     =        123.45 s"
RUN_DIR_HELP = ('Dir to read the engine\'s output from (default: current dir). The last line of engine.log and the '
                '*0001*.out listings there that is all "ELAPSED TIME = <s> s" is the time, and a time given is then '
                'kept as engine_seconds. Lets a launch script call the recorder with no arguments.')


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def write(work, name, lines, newline="\n"):
    """Write <work>/run/<name> with the given lines."""
    path = work / "run" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((newline.join(lines) + newline).encode())


def engine_log(work, closing=CLOSING, newline="\n"):
    write(work, "engine.log", [" OpenRadioss Engine", *PROGRESS, *([closing] if closing else []),
                               "    NORMAL TERMINATION"], newline=newline)


def record(work, tools, *args, given=True):
    """Record with --no-put, with a time given (100) unless given=False; the item saved, and the run's result."""
    if given:
        result = rh.run_recorder("OpenRadioss", work, tools, "--no-put", *args)
    else:
        result = rh.run_recorder("OpenRadioss", work, tools, "--no-put", *ARGS, *args, full=False)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


def test_the_closing_line_of_engine_log_is_the_time_and_a_time_given_is_kept(tmp_path, tools):
    engine_log(tmp_path)
    item, result = record(tmp_path, tools)
    assert (item["time_to_solution_seconds"], item["engine_seconds"]) == (123.45, 100), item
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert raw["time_to_solution_seconds"] == {"N": "123.45"} and raw["engine_seconds"] == {"N": "100"}, raw


def test_a_listing_alone_gives_the_time(tmp_path, tools):
    write(tmp_path, "SYNTH_0001.out", [" SYNTHETIC LISTING", *PROGRESS, CLOSING])
    item, _ = record(tmp_path, tools)
    assert (item["time_to_solution_seconds"], item["engine_seconds"]) == (123.45, 100), item


def test_the_colon_form_with_no_unit(tmp_path, tools):
    engine_log(tmp_path, closing=" ELAPSED TIME : 77.5")
    item, _ = record(tmp_path, tools)
    assert (item["time_to_solution_seconds"], item["engine_seconds"]) == (77.5, 100), item


def test_lines_that_end_in_a_carriage_return(tmp_path, tools):
    engine_log(tmp_path, newline="\r\n")
    item, _ = record(tmp_path, tools)
    assert (item["time_to_solution_seconds"], item["engine_seconds"]) == (123.45, 100), item


def test_progress_lines_alone_give_no_time(tmp_path, tools):
    """With no closing line and no time given there is no time: the remaining time is not taken for it."""
    engine_log(tmp_path, closing=None)
    item, result = record(tmp_path, tools, given=False)
    assert "time_to_solution_seconds" not in item and "engine_seconds" not in item, item
    assert "NOTE: no --time-to-solution given; this is the model's primary target metric." in result.stderr


@pytest.mark.parametrize("given, value", [(("--metric", "engine_seconds=5"), 5),
                                          (("--char", "engine_seconds=6"), "6")])
def test_the_callers_engine_seconds_wins(given, value, tmp_path, tools):
    engine_log(tmp_path)
    item, result = record(tmp_path, tools, *given)
    assert item["engine_seconds"] == value and item["time_to_solution_seconds"] == 123.45, item
    assert result.saved()[0].read_text().count('"engine_seconds"') == 1


def test_help_says_so_under_run_dir(tmp_path, tools):
    result = rh.run(rh.recorder("OpenRadioss"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --run-dir DIR ")]
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith(" " * 30))
    entry = " ".join(line.strip() for line in lines[start:end])
    assert RUN_DIR_HELP in entry, entry


def test_help_says_the_engines_elapsed_time_wins_over_the_time_given(tmp_path, tools):
    result = rh.run(rh.recorder("OpenRadioss"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (at,) = [i for i, line in enumerate(lines) if line.startswith("    --time-to-solution SEC ")]
    assert lines[at] == "    --time-to-solution SEC    Wall-clock time; the engine's ELAPSED TIME wins.", lines[at]
    assert lines[at + 1].startswith("    --"), lines[at + 1]


def test_with_no_engine_output_a_time_given_stays_the_time(tmp_path, tools):
    """Guard: a run directory with no engine output records the time given, as before."""
    item, _ = record(tmp_path, tools)
    assert item["time_to_solution_seconds"] == 100 and "engine_seconds" not in item, item


def test_each_name_is_recorded_once(tmp_path, tools):
    """Guard: the item names each attribute once."""
    engine_log(tmp_path)
    _, result = record(tmp_path, tools)
    def unique(pairs):
        names = [name for name, _ in pairs]
        assert len(names) == len(set(names)), names
        return dict(pairs)
    json.loads(result.saved()[0].read_text(), object_pairs_hook=unique)
