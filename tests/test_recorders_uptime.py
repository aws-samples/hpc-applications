"""Each recorder records how long each node had been up when the timed phase started, when the caller says so.

A record said nothing of how long its nodes had been up when the run started, although a run that starts soon after
its nodes boot can take longer. Each application's dynamodb/record-benchmark.sh now takes --node-uptimes S[,S...]
(or NODE_UPTIMES_SECONDS; the flag wins): one uptime in seconds per node, in the launcher's node order, separated by
commas, spaces or newlines. It stores them as node_uptimes_seconds, a list of numbers in the given order, and the
smallest as min_node_uptime_seconds. Each value must be a non-negative plain decimal (tested in the C locale), and
there must be one per node (num_instances); otherwise both fields are left out, with a WARN. Nothing is read on the
node (the recorder runs on one node, after the run), so with none given the record holds neither field, and nothing
is said. A --char or --metric of either name given by the caller wins, and the item holds each name once.

These tests run all twelve recorders with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_uptime.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

THREE_NODES = ("--num-nodes", "3", "--num-cores", "576")
NOT_SECONDS = ("-5", "1e3", "12s", "nan", ".5")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(app, work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder(app, work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


@pytest.mark.parametrize("app", rh.APPS)
def test_the_given_uptimes_are_recorded_with_their_minimum(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools, *THREE_NODES, "--node-uptimes", "412.5,388.02,900")
    assert item["node_uptimes_seconds"] == [412.5, 388.02, 900], item
    assert item["min_node_uptime_seconds"] == 388.02, item
    assert "uptime" not in result.stderr, result.stderr
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert raw["node_uptimes_seconds"] == {"L": [{"N": "412.5"}, {"N": "388.02"}, {"N": "900"}]}, raw
    assert raw["min_node_uptime_seconds"] == {"N": "388.02"}, raw


@pytest.mark.parametrize("app", rh.APPS)
def test_the_environment_gives_them_with_spaces_and_newlines(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, *THREE_NODES, env={"NODE_UPTIMES_SECONDS": " 412.5 388.02\n900\n"})
    assert item["node_uptimes_seconds"] == [412.5, 388.02, 900], item
    assert item["min_node_uptime_seconds"] == 388.02, item


@pytest.mark.parametrize("app", rh.APPS)
def test_the_flag_wins_over_the_environment(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, *THREE_NODES, "--node-uptimes", "700,800,600",
                     env={"NODE_UPTIMES_SECONDS": "1,2,3"})
    assert item["node_uptimes_seconds"] == [700, 800, 600], item
    assert item["min_node_uptime_seconds"] == 600, item


@pytest.mark.parametrize("app", rh.APPS)
def test_one_node_just_booted(app, tmp_path, tools):
    """The harness's run is on one node: one value, which is also the minimum, 0 included."""
    item, _ = record(app, tmp_path, tools, "--node-uptimes", "0")
    assert item["node_uptimes_seconds"] == [0], item
    assert item["min_node_uptime_seconds"] == 0, item


@pytest.mark.parametrize("word", NOT_SECONDS)
@pytest.mark.parametrize("app", rh.APPS)
def test_a_value_that_is_not_seconds_leaves_both_fields_out(app, word, tmp_path, tools):
    item, result = record(app, tmp_path, tools, *THREE_NODES, "--node-uptimes", f"412.5,{word},900")
    assert "node_uptimes_seconds" not in item and "min_node_uptime_seconds" not in item, item
    assert (f"WARN: node_uptimes_seconds: '{word}' is not a number of seconds; left out, with "
            "min_node_uptime_seconds.") in result.stderr, result.stderr


@pytest.mark.parametrize("values", ["412.5,388.02", "1,2,3,4"])
@pytest.mark.parametrize("app", rh.APPS)
def test_not_one_value_per_node_leaves_both_fields_out(app, values, tmp_path, tools):
    """A launcher that reads the uptime once per task, not once per node, gives more values than nodes."""
    item, result = record(app, tmp_path, tools, *THREE_NODES, "--node-uptimes", values)
    assert "node_uptimes_seconds" not in item and "min_node_uptime_seconds" not in item, item
    count = len(values.split(","))
    assert (f"WARN: node_uptimes_seconds: {count} values for 3 nodes, not one per node; left out, with "
            "min_node_uptime_seconds.") in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_char_given_by_the_caller_wins_and_the_minimum_is_still_recorded(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools, *THREE_NODES, "--char", "node_uptimes_seconds=x",
                          "--node-uptimes", "412.5,388.02,900")
    assert item["node_uptimes_seconds"] == "x", item
    assert item["min_node_uptime_seconds"] == 388.02, item
    (saved_file,) = result.saved()
    assert saved_file.read_text().count('"node_uptimes_seconds"') == 1, saved_file.read_text()


@pytest.mark.parametrize("value", ["", ",", " , \n"])
@pytest.mark.parametrize("app", rh.APPS)
def test_with_none_given_there_is_no_field_and_no_message(app, value, tmp_path, tools):
    """Guard: nothing is read on the node, so with no uptime given (or separators only) the record holds neither
    field, and nothing is said."""
    item, result = record(app, tmp_path, tools, *THREE_NODES, env={"NODE_UPTIMES_SECONDS": value})
    assert "node_uptimes_seconds" not in item and "min_node_uptime_seconds" not in item, item
    assert "uptime" not in result.stderr, result.stderr


@pytest.mark.parametrize("option, pair, key, expected", [
    ("--char", "node_uptimes_seconds=x", "node_uptimes_seconds", "x"),
    ("--metric", "min_node_uptime_seconds=7", "min_node_uptime_seconds", 7)])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_name_given_alone_by_the_caller_gives_one_key(app, option, pair, key, expected, tmp_path, tools):
    """Guard: a --char or --metric of either name is stored as given, once."""
    item, result = record(app, tmp_path, tools, option, pair)
    assert item[key] == expected, item
    (saved_file,) = result.saved()
    assert saved_file.read_text().count(f'"{key}"') == 1, saved_file.read_text()


@pytest.mark.parametrize("app", rh.APPS)
def test_help_names_the_option(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --node-uptimes S[,S...] ")]
    assert lines[start - 1].startswith("    --num-nodes N "), lines[start - 1]
    text = " ".join(line.strip() for line in lines[start:start + 7])
    assert "Each node's uptime in seconds when the timed phase started (or NODE_UPTIMES_SECONDS)" in text, text
    assert "min_node_uptime_seconds. Not read on the node." in text, text
