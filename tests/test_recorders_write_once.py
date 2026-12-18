"""Each recorder writes a row once.

Each application's dynamodb/record-benchmark.sh puts its record with the condition attribute_not_exists(record_id), so
DynamoDB refuses a put for a record id the table already holds and leaves that row as it was. The recorder then says
so: by default a NOTE (the JSON is kept, exit 0), with --put an ERROR (exit 1). Any other refused write keeps its own
message. A replay of a run builds a new record id from the second of the call unless --id gives the recorded one, so
the condition lets such a replay through as a second row: --help says to replay with the recorded --id, or --no-put.

These tests run all twelve recorders against the stub table of tests/recorder_harness.py, which refuses a second put of
an id only when the put carries the condition, as DynamoDB does. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_write_once.py -q
"""
from __future__ import annotations

import time

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

ROW_ID = "synthetic-row-1"
RULE = ("A row is written once. To replay a run that has a row, give its record id here (the table then refuses "
        "the put) or use --no-put.")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def table_of(result: rh.Result) -> str:
    (call,) = result.stubs.aws_calls()[-1:]
    args = call["args"]
    return args[args.index("--table-name") + 1]


def first_and_second(app, tmp_path, tools, *second_args, aws_mode="table"):
    """Record the run under ROW_ID, then again under the same id with another time (and second_args)."""
    first = rh.run_recorder(app, tmp_path / "first", tools, "--id", ROW_ID)
    assert first.returncode == 0, first.stderr
    second = rh.run_recorder(app, tmp_path / "second", tools, "--id", ROW_ID, "--time-to-solution", "200",
                             *second_args, stubs=first.stubs)
    return first, second


@pytest.mark.parametrize("app", rh.APPS)
def test_the_put_carries_the_condition(app, tmp_path, tools):
    result = rh.run_recorder(app, tmp_path, tools)
    assert result.returncode == 0, result.stderr
    (call,) = result.stubs.aws_calls()
    args = call["args"]
    assert args[args.index("--condition-expression") + 1] == rh.CONDITION


@pytest.mark.parametrize("app", rh.APPS)
def test_a_second_put_of_a_record_id_is_refused_and_says_so(app, tmp_path, tools):
    first, second = first_and_second(app, tmp_path, tools)
    table = table_of(second)
    assert second.returncode == 0, second.stderr
    assert (f"NOTE: {table} already holds record_id={ROW_ID}; nothing was written (a row is written once)."
            in second.stderr)
    (saved,) = second.saved()
    assert f"The JSON is kept at {saved}." in second.stderr
    assert second.saved_item()[rh.given_time_attribute(app)] == 200
    assert first.stubs.rows(table)[ROW_ID][rh.given_time_attribute(app)] == 100
    assert "Stored in DynamoDB" not in second.stdout


@pytest.mark.parametrize("app", rh.APPS)
def test_with_put_a_second_put_of_a_record_id_is_an_error(app, tmp_path, tools):
    first, second = first_and_second(app, tmp_path, tools, "--put")
    table = table_of(second)
    assert second.returncode == 1, second.stderr
    assert (f"ERROR: {table} already holds record_id={ROW_ID}; nothing was written (a row is written once)."
            in second.stderr)
    assert first.stubs.rows(table)[ROW_ID][rh.given_time_attribute(app)] == 100


@pytest.mark.parametrize("app", rh.APPS)
def test_a_first_put_is_stored(app, tmp_path, tools):
    result = rh.run_recorder(app, tmp_path, tools, "--id", ROW_ID)
    assert result.returncode == 0, result.stderr
    assert f"Stored in DynamoDB: table={table_of(result)} record_id={ROW_ID}" in result.stdout
    assert result.stubs.rows()[ROW_ID] == result.saved_item()


@pytest.mark.parametrize("app", rh.APPS)
def test_another_refused_write_keeps_its_message(app, tmp_path, tools):
    default = rh.run_recorder(app, tmp_path / "default", tools, aws_mode="deny")
    assert default.returncode == 0, default.stderr
    assert "NOTE: could not write to DynamoDB" in default.stderr
    forced = rh.run_recorder(app, tmp_path / "put", tools, "--put", aws_mode="deny")
    assert forced.returncode == 1, forced.stderr
    assert "ERROR: put-item failed" in forced.stderr
    assert "already holds" not in default.stderr + forced.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_replay_without_its_record_id_is_a_second_row(app, tmp_path, tools):
    """The limit the rule names: a replay builds a new record id (from the second of the call), so it is stored."""
    first = rh.run_recorder(app, tmp_path / "first", tools)
    assert first.returncode == 0, first.stderr
    time.sleep(1.05 - time.time() % 1)
    replay = rh.run_recorder(app, tmp_path / "replay", tools, stubs=first.stubs)
    assert replay.returncode == 0, replay.stderr
    assert len(first.stubs.rows()) == 2


@pytest.mark.parametrize("app", rh.APPS)
def test_help_names_the_rule_on_the_id_line(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help", aws=False)
    assert result.returncode == 0, result.stderr
    assert RULE in " ".join(result.stdout.split())
