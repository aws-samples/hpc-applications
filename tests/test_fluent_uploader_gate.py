"""The Fluent uploader records only a rated run, and stores no metric as 0.
A run is recorded only when the benchmark's output (<case>*.out) gives a positive Solver rating; otherwise the uploader
prints "ERROR: <case>*.out gives no positive Solver rating; nothing recorded.", writes no JSON and puts nothing, and
ends with status 1, or returns 1 when the job sources it, so the job goes on. Read case time, Read data time, the time
per iteration and the solver speed are each recorded only when the output gives them as numbers, with a NOTE for each
one it does not, never as 0.

These tests run the Fluent uploader with a synthetic job's environment and benchmark output against the stub table of
tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_fluent_uploader_gate.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

ERROR = "ERROR: synthetic_case*.out gives no positive Solver rating; nothing recorded.\n"
UNRATED = {"no-output": None, "rating-0": rh.FLUENT_OUT.replace("1000.0", "0"),
           "rating-not-a-number": rh.FLUENT_OUT.replace("1000.0", "N/A")}
# A job that sources the uploader, then goes on: it writes the status the uploader returned to its second argument.
SOURCING_JOB = '. "$1"\necho "$?" > "$2"\necho "the job goes on"\n'


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def puts(result: rh.Result) -> list[dict]:
    return [call for call in result.stubs.aws_calls() if "put-item" in call["args"]]


@pytest.mark.parametrize("fluent_out", list(UNRATED.values()), ids=list(UNRATED))
def test_a_run_with_no_positive_rating_is_not_recorded(fluent_out, tmp_path, tools):
    result = rh.run_uploader("fluent", tmp_path, tools, fluent_out=fluent_out)
    assert result.returncode == 1
    assert ERROR in result.stderr
    assert not rh.uploader_json("fluent", tmp_path).exists()
    assert puts(result) == []
    assert result.stubs.tables() == {}


def test_a_job_that_sources_the_uploader_gets_status_1_and_goes_on(tmp_path, tools):
    job = rh.write_executable(tmp_path / "job.sh", SOURCING_JOB)
    status = tmp_path / "status"
    result = rh.run_uploader("fluent", tmp_path, tools, str(rh.UPLOADERS["fluent"]), str(status), fluent_out=None,
                             script=job)
    assert result.returncode == 0, result.stderr
    assert status.read_text() == "1\n"
    assert "the job goes on" in result.stdout
    assert ERROR in result.stderr
    assert puts(result) == []


@pytest.mark.parametrize("line,metric", [("Read case time", "read_case"), ("Read data time", "read_data"),
                                         ("Solver wall time per iteration", "time_iteration"),
                                         ("Solver speed", "solver_speed")])
def test_a_metric_the_output_does_not_give_is_left_out(line, metric, tmp_path, tools):
    output = "".join(text for text in rh.FLUENT_OUT.splitlines(keepends=True) if line not in text)
    result = rh.run_uploader("fluent", tmp_path, tools, fluent_out=output)
    assert result.returncode == 0, result.stderr
    item = rh.uploader_item("fluent", tmp_path)
    assert metric not in item
    assert f"NOTE: {metric} not recorded: synthetic_case*.out gives no number for it.\n" in result.stderr
    assert item["solver_rating"] == 1000.0


def test_a_metric_that_is_not_a_number_is_left_out(tmp_path, tools):
    result = rh.run_uploader("fluent", tmp_path, tools, fluent_out=rh.FLUENT_OUT.replace("98.75", "n/a"))
    assert result.returncode == 0, result.stderr
    item = rh.uploader_item("fluent", tmp_path)
    assert "solver_speed" not in item
    assert "NOTE: solver_speed not recorded: synthetic_case*.out gives no number for it.\n" in result.stderr


def test_a_rated_run_records_every_metric(tmp_path, tools):
    result = rh.run_uploader("fluent", tmp_path, tools)
    assert result.returncode == 0, result.stderr
    item = rh.uploader_item("fluent", tmp_path)
    metrics = {"read_case": 12.5, "read_data": 3.25, "time_iteration": 0.875, "solver_speed": 98.75,
               "solver_rating": 1000.0}
    assert {key: item.get(key) for key in metrics} == metrics
    assert list(result.stubs.rows("Fluent_Benchmarks").values()) == [item]
    assert "gives no number" not in result.stderr
