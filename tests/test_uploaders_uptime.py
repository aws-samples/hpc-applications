"""The optional uploaders record each node's uptime when the timed phase started, as the recorders do.

NODE_UPTIMES_SECONDS, when the job gives it, holds one non-negative number of seconds per node, in the launcher's node
order, separated by commas, spaces or newlines (for example 412.5,388.02 on two nodes). It is recorded as
node_uptimes_seconds, a list of numbers as given, with the smallest as min_node_uptime_seconds. A word that is not a
number of seconds (^[0-9]+([.][0-9]+)?$), or not one value per node (SLURM_JOB_NUM_NODES), leaves both out, with a
WARN. Nothing is read on the node. The fields follow nodes in the GROMACS and LAMMPS records, and num_nodes in the
Fluent record.

These tests run the three uploaders with a synthetic job's environment against the stub table of
tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_uptime.py -q
"""

from __future__ import annotations

import json
import re

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NAMES = sorted(rh.UPLOADERS)
README = {"gromacs": "apps/Gromacs/dynamodb/README.md", "lammps": "apps/LAMMPS/dynamodb/README.md"}
FIELDS = ("node_uptimes_seconds", "min_node_uptime_seconds")
BAD_WORDS = ["-5", "1e3", "12s", "nan", ".5", "5."]


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def upload(name: str, work, tools, env: dict | None = None) -> tuple[rh.Result, dict]:
    """Run one uploader; it must end with status 0 and store the JSON it wrote. Returns the result and that record."""
    result = rh.run_uploader(name, work, tools, env=env)
    assert result.returncode == 0, result.stderr
    item = rh.uploader_item(name, work)
    assert list(result.stubs.rows(rh.UPLOADER_TABLES[name]).values()) == [item]
    return result, item


def uptimes(item: dict) -> dict:
    return {k: item[k] for k in FIELDS if k in item}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("given", ["412.5,388.02,401", "412.5 388.02\n401", " 412.5 , 388.02,\n401 ,"],
                         ids=["commas", "spaces-and-newlines", "mixed"])
def test_three_nodes_uptimes_are_recorded_with_the_smallest(name, given, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"NODE_UPTIMES_SECONDS": given, "SLURM_JOB_NUM_NODES": "3"})
    assert uptimes(item) == {"node_uptimes_seconds": [412.5, 388.02, 401], "min_node_uptime_seconds": 388.02}
    assert "WARN: node_uptimes_seconds" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_one_node_and_zero_seconds(name, tmp_path, tools):
    _, item = upload(name, tmp_path, tools, env={"NODE_UPTIMES_SECONDS": "0", "SLURM_JOB_NUM_NODES": "1"})
    assert uptimes(item) == {"node_uptimes_seconds": [0], "min_node_uptime_seconds": 0}


@pytest.mark.parametrize("name", NAMES)
def test_each_value_is_stored_as_given(name, tmp_path, tools):
    upload(name, tmp_path, tools, env={"NODE_UPTIMES_SECONDS": "10,9.50,11", "SLURM_JOB_NUM_NODES": "3"})
    raw = json.loads(rh.uploader_json(name, tmp_path).read_text())
    assert raw["node_uptimes_seconds"] == {"L": [{"N": "10"}, {"N": "9.50"}, {"N": "11"}]}, raw
    assert raw["min_node_uptime_seconds"] == {"N": "9.50"}, raw


@pytest.mark.parametrize("name", NAMES)
def test_the_fields_follow_the_node_count(name, tmp_path, tools):
    _, item = upload(name, tmp_path, tools, env={"NODE_UPTIMES_SECONDS": "400,500", "SLURM_JOB_NUM_NODES": "2"})
    keys = list(item)
    i = keys.index("num_nodes" if name == "fluent" else "nodes")
    assert keys[i + 1:i + 3] == list(FIELDS), keys


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("word", BAD_WORDS)
def test_a_word_that_is_not_a_number_of_seconds_leaves_both_out_with_a_warn(name, word, tmp_path, tools):
    result, item = upload(name, tmp_path, tools,
                          env={"NODE_UPTIMES_SECONDS": f"400,{word}", "SLURM_JOB_NUM_NODES": "2"})
    assert uptimes(item) == {}
    assert (f"WARN: node_uptimes_seconds: '{word}' is not a number of seconds; left out, with "
            "min_node_uptime_seconds.\n") in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("given", ["400,500", "400,500,600,700"], ids=["two", "four"])
def test_not_one_value_per_node_leaves_both_out_with_a_warn(name, given, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"NODE_UPTIMES_SECONDS": given, "SLURM_JOB_NUM_NODES": "3"})
    count = len(given.split(","))
    assert uptimes(item) == {}
    assert (f"WARN: node_uptimes_seconds: {count} values for 3 nodes, not one per node; left out, with "
            "min_node_uptime_seconds.\n") in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("env", [{}, {"NODE_UPTIMES_SECONDS": ""}, {"NODE_UPTIMES_SECONDS": " ,\n"}],
                         ids=["not-given", "empty", "separators-only"])
def test_without_uptimes_there_is_no_field_and_no_warn(name, env, tmp_path, tools):
    """A guard: it holds on the previous scripts too."""
    result, item = upload(name, tmp_path, tools, env=env)
    assert uptimes(item) == {}
    assert "node_uptimes_seconds" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", ["gromacs", "lammps"])
def test_each_readme_lists_both_fields_after_nodes(name):
    names = re.findall(r"^\| `([a-z0-9_]+)` \|", (rh.REPO / README[name]).read_text(), re.M)
    i = names.index("nodes")
    assert names[i + 1:i + 3] == list(FIELDS), names
