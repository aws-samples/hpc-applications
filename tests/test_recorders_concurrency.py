"""Each recorder records the jobs on the cluster when the timed phase started and ended, when the caller says so.

A record said nothing of the other work on the cluster during the run, although jobs that share the file system or
the network can change a run's time. Each application's dynamodb/record-benchmark.sh now takes
--concurrency-at-start N and --concurrency-at-end N (or CONCURRENCY_AT_START and CONCURRENCY_AT_END; each flag wins
over its variable) and stores them as concurrency_at_start and concurrency_at_end: the jobs running on the cluster at
those two times, this one included (squeue -h -t RUNNING,COMPLETING | wc -l). Only a whole number counts (tested in
the C locale): a value of another form is left out, with a WARN, and the other field is kept. Nothing is read on the
node, so with none given the record holds neither field, and nothing is said. A --char or --metric of either name
given by the caller wins, and the item holds each name once.

These tests run all twelve recorders with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_concurrency.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NOT_WHOLE_NUMBERS = ("-1", "2.5", "two", " 3")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(app, work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder(app, work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


@pytest.mark.parametrize("app", rh.APPS)
def test_both_flags_are_recorded(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools, "--concurrency-at-start", "3", "--concurrency-at-end", "1")
    assert item["concurrency_at_start"] == 3 and item["concurrency_at_end"] == 1, item
    assert "concurrency" not in result.stderr, result.stderr
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert raw["concurrency_at_start"] == {"N": "3"} and raw["concurrency_at_end"] == {"N": "1"}, raw


@pytest.mark.parametrize("app", rh.APPS)
def test_both_variables_are_recorded(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, env={"CONCURRENCY_AT_START": "12", "CONCURRENCY_AT_END": "7"})
    assert item["concurrency_at_start"] == 12 and item["concurrency_at_end"] == 7, item


@pytest.mark.parametrize("app", rh.APPS)
def test_the_flags_win_over_the_variables(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, "--concurrency-at-start", "2", "--concurrency-at-end", "5",
                     env={"CONCURRENCY_AT_START": "12", "CONCURRENCY_AT_END": "7"})
    assert item["concurrency_at_start"] == 2 and item["concurrency_at_end"] == 5, item


@pytest.mark.parametrize("value", NOT_WHOLE_NUMBERS)
@pytest.mark.parametrize("bad, good", [("start", "end"), ("end", "start")])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_value_that_is_not_a_whole_number_is_left_out_and_the_other_is_kept(app, bad, good, value, tmp_path, tools):
    item, result = record(app, tmp_path, tools, f"--concurrency-at-{bad}", value, f"--concurrency-at-{good}", "2")
    assert f"concurrency_at_{bad}" not in item, item
    assert item[f"concurrency_at_{good}"] == 2, item
    assert (f"WARN: concurrency_at_{bad}: '{value}' is not a whole number of jobs; left out."
            in result.stderr), result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_metric_given_by_the_caller_wins_and_the_other_is_still_recorded(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools, "--metric", "concurrency_at_start=4",
                          "--concurrency-at-start", "9", "--concurrency-at-end", "2")
    assert item["concurrency_at_start"] == 4 and item["concurrency_at_end"] == 2, item
    (saved_file,) = result.saved()
    assert saved_file.read_text().count('"concurrency_at_start"') == 1, saved_file.read_text()


@pytest.mark.parametrize("app", rh.APPS)
def test_with_none_given_there_is_no_field_and_no_message(app, tmp_path, tools):
    """Guard: nothing is read on the node, so with neither given the record holds neither field, and nothing is
    said."""
    item, result = record(app, tmp_path, tools)
    assert "concurrency_at_start" not in item and "concurrency_at_end" not in item, item
    assert "concurrency" not in result.stderr, result.stderr


@pytest.mark.parametrize("option, pair, key, expected", [
    ("--metric", "concurrency_at_start=4", "concurrency_at_start", 4),
    ("--char", "concurrency_at_end=x", "concurrency_at_end", "x")])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_name_given_alone_by_the_caller_gives_one_key(app, option, pair, key, expected, tmp_path, tools):
    """Guard: a --char or --metric of either name is stored as given, once."""
    item, result = record(app, tmp_path, tools, option, pair)
    assert item[key] == expected, item
    (saved_file,) = result.saved()
    assert saved_file.read_text().count(f'"{key}"') == 1, saved_file.read_text()


@pytest.mark.parametrize("app", rh.APPS)
def test_help_names_both_options(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --concurrency-at-start N ")]
    assert lines[start - 1].startswith("    --time-to-solution SEC "), lines[start - 1]
    assert lines[start + 5].startswith("    --concurrency-at-end N "), lines[start + 5]
    at_start = " ".join(line.strip() for line in lines[start:start + 5])
    assert ("Jobs running on the cluster when the timed phase started, this one included (or CONCURRENCY_AT_START; "
            "e.g. squeue -h -t RUNNING,COMPLETING | wc -l at the solver's start): a whole number. Not read on the "
            "node.") in at_start, at_start
    at_end = " ".join(line.strip() for line in lines[start + 5:start + 8])
    assert ("The same when the timed phase ended (or CONCURRENCY_AT_END): a whole number. Not read on the node."
            in at_end), at_end
