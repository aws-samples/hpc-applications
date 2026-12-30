"""The Fluent recorder takes the time from the iterations the harness timed, when the caller gives them.

A transient case runs several iterations in each time step: 25 time steps of 10 iterations are 250 iterations, and
the harness's MIUPS, so the time per iteration, is taken over those 250. The recorder multiplied the time per
iteration by --num-iterations, the 25 time steps asked for, so such a record held a tenth of the time the harness
measured. apps/Fluent/dynamodb/record-benchmark.sh now multiplies by the last --char timed_iterations=N given (a
positive whole number, tested in the C locale), and by --num-iterations as before without it. A timed count of
another form is not used, with a WARN, and the char itself is still stored as given. A time given by the caller wins.

These tests run the Fluent recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_fluent_timed_iterations.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")
# The harness's run description without its --time-to-solution: these tests let the recorder compute the time.

_TIME = rh.RUN_ARGS.index("--time-to-solution")
RUN_ARGS = rh.RUN_ARGS[:_TIME] + rh.RUN_ARGS[_TIME + 2:]
PER_ITERATION = ("--time-per-iteration", "0.4", "--num-iterations", "25")
NOT_POSITIVE_WHOLE_NUMBERS = ("25x", "0", "-3", "2.5")
TIMED_HELP = ("With --char timed_iterations=N (the iterations the harness timed: a transient case's time steps run "
              "several iterations each), the total is per-iter x that count.")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(work, tools, *args):
    """Record the run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder("Fluent", work, tools, *RUN_ARGS, "--no-put", *args, full=False)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


def test_the_time_covers_the_iterations_the_harness_timed(tmp_path, tools):
    item, result = record(tmp_path, tools, *PER_ITERATION, "--char", "timed_iterations=250")
    assert item["time_to_solution_seconds"] == 100, item
    assert "timed_iterations" not in result.stderr, result.stderr


def test_the_last_timed_count_given_is_used(tmp_path, tools):
    item, _ = record(tmp_path, tools, *PER_ITERATION, "--char", "timed_iterations=100",
                     "--char", "timed_iterations=250")
    assert item["time_to_solution_seconds"] == 100, item


@pytest.mark.parametrize("value", NOT_POSITIVE_WHOLE_NUMBERS)
def test_a_timed_count_of_another_form_is_not_used_with_a_warn(value, tmp_path, tools):
    item, result = record(tmp_path, tools, *PER_ITERATION, "--char", f"timed_iterations={value}")
    assert item["time_to_solution_seconds"] == 10, item
    assert (f"WARN: timed_iterations: '{value}' is not a positive whole number; the time uses --num-iterations."
            in result.stderr), result.stderr


def test_without_a_timed_count_the_time_uses_the_iterations_asked_for(tmp_path, tools):
    """Guard: a record without the char is as before, and nothing is said."""
    item, result = record(tmp_path, tools, *PER_ITERATION)
    assert item["time_to_solution_seconds"] == 10, item
    assert "timed_iterations" not in result.stderr, result.stderr


def test_a_time_given_by_the_caller_wins(tmp_path, tools):
    """Guard: the count is used only to compute a time the caller did not give."""
    item, _ = record(tmp_path, tools, "--time-to-solution", "77", *PER_ITERATION,
                     "--char", "timed_iterations=250")
    assert item["time_to_solution_seconds"] == 77, item


def test_help_names_the_timed_count_in_the_num_iterations_entry(tmp_path, tools):
    result = rh.run(rh.recorder("Fluent"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --num-iterations N ")]
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith(" " * 30))
    entry = " ".join(line.strip() for line in lines[start:end])
    assert TIMED_HELP in entry, entry
