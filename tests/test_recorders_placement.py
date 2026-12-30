"""Each recorder records the placement group the instances ran in and, given the run's instance ids, the network nodes
above them, from EC2's instance topology.

Instances split under two bottom-layer network nodes ran some cases measurably slower than instances under one, and
a record said nothing of where its instances ran. Each application's dynamodb/record-benchmark.sh now stores
`placement_group`: PLACEMENT_GROUP as given, else the instance metadata's placement/group-name, asked with the same
IMDSv2 requests and limits as the instance type. Only a placement group name counts (^[A-Za-z0-9._-]{1,255}$, tested
in the C locale): a given value of another form is left out with a WARN and the metadata is then not asked, and a
metadata answer of another form, or none, gives nothing and no message.

Given INSTANCE_IDS (the run's instance ids, space-, comma- or newline-separated, each ^i-[0-9a-f]{8,17}$), it calls
`aws ec2 describe-instance-topology --instance-ids ... --query 'Instances[].NetworkNodes' --output text`, at most 100
ids a call and in the run's Region when that is known, only when the row is put and the AWS CLI is on the PATH. Each
answer line whose first three fields are network node ids is one instance: network_nodes_layer1 to _layer3 count the
distinct nodes in each of those fields (layer 1 is the top of the network), network_nodes_layer4 the fourth when every
line has one, and network_instances_found the lines. Every case that stops the call, and a failed call, has its NOTE
(a failed call's names the error's code, never its message); the row is recorded either way, and no exit status
changes. A --char or --metric of one of these names given by the caller wins.

These tests run all twelve recorders with the stubs of tests/recorder_harness.py: a stub curl that answers the
instance metadata from a dict, and a stub aws that keeps a table and answers describe-instance-topology from a file
that holds the AWS CLI's text output. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_placement.py -q
"""
from __future__ import annotations

import json
import re
import subprocess

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

METADATA = {"placement/group-name": "synthetic-pg-1", "placement/region": "eu-north-1"}
GROUP_PATH = "http://169.254.169.254/latest/meta-data/placement/group-name"
IDS = [f"i-{n:017x}" for n in range(1, 5)]
TOP, MIDDLE = "nn-1111111111111111", "nn-2222222222222222"
BOTTOM = ("nn-3333333333333331", "nn-3333333333333332")
# Four instances under one layer-1 node and one layer-2 node, two under each of two layer-3 nodes.
TOPOLOGY = "".join(f"{TOP}\t{MIDDLE}\t{BOTTOM[i // 2]}\n" for i in range(4))
NETWORK_FIELDS = ("network_nodes_layer1", "network_nodes_layer2", "network_nodes_layer3", "network_nodes_layer4",
                  "network_instances_found")
REFUSED = ("\nAn error occurred (UnauthorizedOperation) when calling the DescribeInstanceTopology operation: You are "
           "not authorized to perform this operation. User: arn:aws:sts::000000000000:assumed-role/synthetic-role/"
           "i-00000000000000001 is not authorized to perform: ec2:DescribeInstanceTopology\n")
ROW_ID = "synthetic-row-1"
NOT_GROUP_NAMES = ("my group", "a;b", "x" * 256)


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def run(app, work, tools, *args, imds: dict | None = METADATA, env: dict | None = None, topology: str | None = TOPOLOGY,
        error: str | None = None, aws: bool = True):
    """Record the synthetic run under ROW_ID (put into the stub table unless args say otherwise)."""
    stubs = rh.Stubs(work, imds=imds, aws=aws)
    if error is not None:
        stubs.answer("ec2", "describe-instance-topology", error, error=True)
    elif topology is not None:
        stubs.answer("ec2", "describe-instance-topology", topology)
    result = rh.run_recorder(app, work, tools, "--id", ROW_ID, *args, env=env, stubs=stubs)
    assert result.returncode == 0, result.stderr
    return result


def stored(result: rh.Result) -> dict:
    return result.stubs.rows()[ROW_ID]


def saved(result: rh.Result) -> dict:
    (path,) = result.saved()
    text = path.read_text()
    for name in ("placement_group",) + NETWORK_FIELDS:
        assert text.count(f'"{name}"') <= 1, text
    return rh.plain(json.loads(text))


def topology_calls(result: rh.Result) -> list[dict]:
    return [c for c in result.stubs.aws_calls() if c["args"][:2] == ["ec2", "describe-instance-topology"]]


def call_ids(call: dict) -> list[str]:
    args = call["args"]
    i = args.index("--instance-ids") + 1
    ids = []
    while i < len(args) and not args[i].startswith("--"):
        ids.append(args[i])
        i += 1
    return ids


def option(call: dict, name: str):
    args = call["args"]
    return args[args.index(name) + 1] if name in args else None


def asked_for_the_group(result: rh.Result) -> bool:
    return any(GROUP_PATH in call for call in result.stubs.curl_calls())


def network(item: dict) -> dict:
    return {k: item[k] for k in NETWORK_FIELDS if k in item}


# The placement group.

@pytest.mark.parametrize("app", rh.APPS)
def test_the_metadata_placement_group_is_recorded(app, tmp_path, tools):
    result = run(app, tmp_path, tools, "--no-put")
    assert saved(result)["placement_group"] == "synthetic-pg-1"
    assert "WARN" not in result.stderr and "placement" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_given_placement_group_wins_and_the_metadata_is_not_asked(app, tmp_path, tools):
    result = run(app, tmp_path, tools, "--no-put", env={"PLACEMENT_GROUP": "given_pg.2"})
    assert saved(result)["placement_group"] == "given_pg.2"
    assert not asked_for_the_group(result), result.stubs.curl_calls()


@pytest.mark.parametrize("value", NOT_GROUP_NAMES)
@pytest.mark.parametrize("app", rh.APPS)
def test_a_given_value_that_is_not_a_placement_group_name_is_left_out_with_a_warn(app, value, tmp_path, tools):
    """The bad value is left out, and the metadata's placement group does not stand in for it."""
    result = run(app, tmp_path, tools, "--no-put", env={"PLACEMENT_GROUP": value})
    assert "placement_group" not in saved(result)
    assert f"WARN: placement_group: '{value}' is not a placement group name; left out." in result.stderr, \
        result.stderr
    assert not asked_for_the_group(result), result.stubs.curl_calls()


@pytest.mark.parametrize("imds", [{"placement/group-name": "<html><body>Request denied by proxy</body></html>"},
                                  {"placement/region": "eu-north-1"}, None], ids=["page", "no-group", "no-metadata"])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_page_or_no_answer_from_the_metadata_gives_no_placement_group(app, imds, tmp_path, tools):
    result = run(app, tmp_path, tools, "--no-put", imds=imds)
    assert "placement_group" not in saved(result)
    assert "placement" not in result.stderr and "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_placement_group_name_with_an_i_reads_in_a_turkish_locale(app, tmp_path, tools):
    """In a Turkish locale [a-z] leaves out i, so a placement group name and the ids are tested in the C locale."""
    if "tr_TR.utf8" not in subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split():
        pytest.skip("the tr_TR.UTF-8 locale is not installed")
    turkish = {"LC_ALL": "tr_TR.UTF-8"}
    result = run(app, tmp_path / "metadata", tools, "--no-put", imds={"placement/group-name": "hpc-pi-group"},
                 env=turkish)
    assert saved(result)["placement_group"] == "hpc-pi-group"
    result = run(app, tmp_path / "given", tools, env={**turkish, "PLACEMENT_GROUP": "ice", "INSTANCE_IDS": IDS[0]})
    assert stored(result)["placement_group"] == "ice"
    assert call_ids(topology_calls(result)[0]) == [IDS[0]]
    assert "WARN" not in result.stderr, result.stderr


# The network nodes.

@pytest.mark.parametrize("app", rh.APPS)
def test_the_network_nodes_of_four_instances(app, tmp_path, tools):
    """One layer-1 node, one layer-2 node and two layer-3 nodes over four instances: 1, 1, 2 and 4."""
    result = run(app, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)})
    item = stored(result)
    assert network(item) == {"network_nodes_layer1": 1, "network_nodes_layer2": 1, "network_nodes_layer3": 2,
                             "network_instances_found": 4}, item
    assert "network nodes" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_the_topology_call_carries_the_ids_the_region_the_query_and_the_time_limits(app, tmp_path, tools):
    # RUN_REGION names the Region the run was made in; this metadata gives none, so --region is RUN_REGION's.
    result = run(app, tmp_path / "region", tools, imds={"placement/group-name": "synthetic-pg-1"},
                 env={"INSTANCE_IDS": " ".join(IDS), "RUN_REGION": "eu-north-1"})
    (call,) = topology_calls(result)
    assert call_ids(call) == IDS
    assert option(call, "--region") == "eu-north-1", call
    assert (option(call, "--query"), option(call, "--output")) == ("Instances[].NetworkNodes", "text"), call
    assert (option(call, "--cli-connect-timeout"), option(call, "--cli-read-timeout")) == ("5", "10"), call
    assert call["env"]["AWS_CLI_SESSION_ID_DISABLED"] == "true", call
    # The call comes before the put, and the put still goes to the table's Region.
    calls = result.stubs.aws_calls()
    assert [c["args"][:2] for c in calls] == [["ec2", "describe-instance-topology"], ["dynamodb", "put-item"]]
    # With no Region known (no RUN_REGION, and no Region in the metadata), the AWS CLI finds its own: no --region.
    result = run(app, tmp_path / "no-region", tools, imds={"placement/group-name": "synthetic-pg-1"},
                 env={"INSTANCE_IDS": " ".join(IDS)})
    (call,) = topology_calls(result)
    assert "--region" not in call["args"], call


@pytest.mark.parametrize("app", rh.APPS)
def test_ids_may_be_comma_space_or_newline_separated_and_each_is_asked_once(app, tmp_path, tools):
    ids = f"{IDS[0]},{IDS[1]}\n{IDS[2]} , {IDS[3]}  {IDS[0]},"
    result = run(app, tmp_path, tools, env={"INSTANCE_IDS": ids})
    (call,) = topology_calls(result)
    assert call_ids(call) == IDS
    assert stored(result)["network_instances_found"] == 4


@pytest.mark.parametrize("app", rh.APPS)
def test_a_four_layer_topology_also_gives_layer4(app, tmp_path, tools):
    lines = [f"{TOP}\t{MIDDLE}\t{BOTTOM[0]}\tnn-444444444444444{i % 3}" for i in range(4)]
    result = run(app, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)}, topology="\n".join(lines) + "\n")
    assert network(stored(result)) == {"network_nodes_layer1": 1, "network_nodes_layer2": 1, "network_nodes_layer3": 1,
                                       "network_nodes_layer4": 3, "network_instances_found": 4}


@pytest.mark.parametrize("app", rh.APPS)
def test_layer4_is_left_out_unless_every_instance_has_one(app, tmp_path, tools):
    lines = TOPOLOGY.splitlines()
    lines[0] += "\tnn-4444444444444440"
    result = run(app, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)}, topology="\n".join(lines) + "\n")
    assert network(stored(result)) == {"network_nodes_layer1": 1, "network_nodes_layer2": 1, "network_nodes_layer3": 2,
                                       "network_instances_found": 4}


@pytest.mark.parametrize("app", rh.APPS)
def test_more_than_100_ids_take_one_call_per_100(app, tmp_path, tools):
    """The API takes at most 100 instance ids a call. The stub gives each call the same four lines: 8 in all."""
    ids = [f"i-{n:017x}" for n in range(1, 102)]
    result = run(app, tmp_path, tools, env={"INSTANCE_IDS": " ".join(ids)})
    first, second = topology_calls(result)
    assert (call_ids(first), call_ids(second)) == (ids[:100], ids[100:])
    assert network(stored(result)) == {"network_nodes_layer1": 1, "network_nodes_layer2": 1, "network_nodes_layer3": 2,
                                       "network_instances_found": 8}


@pytest.mark.parametrize("app", rh.APPS)
def test_a_refused_call_gives_a_note_with_its_code_and_the_row_is_stored(app, tmp_path, tools):
    result = run(app, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)}, error=REFUSED)
    assert ("NOTE: network nodes not recorded: DescribeInstanceTopology failed (UnauthorizedOperation); the node's "
            "role needs ec2:DescribeInstanceTopology.") in result.stderr, result.stderr
    assert "arn:aws" not in result.stderr and "000000000000" not in result.stderr, result.stderr
    item = stored(result)
    assert network(item) == {} and item["placement_group"] == "synthetic-pg-1", item


@pytest.mark.parametrize("app", rh.APPS)
def test_another_failure_gives_its_exit_status_and_no_role_hint(app, tmp_path, tools):
    result = run(app, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)},
                 error="\nCould not connect to the endpoint URL: \"https://ec2.eu-north-1.amazonaws.com/\"\n")
    assert "NOTE: network nodes not recorded: DescribeInstanceTopology failed (exit 254)." in result.stderr, \
        result.stderr
    assert "role needs" not in result.stderr and "endpoint" not in result.stderr, result.stderr
    assert network(stored(result)) == {}


@pytest.mark.parametrize("app", rh.APPS)
def test_an_answer_with_no_node_line_gives_a_note(app, tmp_path, tools):
    """An instance type without topology, or an instance that is not running, is described with no network nodes."""
    result = run(app, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)}, topology="None\nNone\n")
    assert ("NOTE: network nodes not recorded: DescribeInstanceTopology described none of the instances."
            in result.stderr), result.stderr
    assert network(stored(result)) == {}


@pytest.mark.parametrize("app", rh.APPS)
def test_a_value_that_is_not_an_instance_id_gives_a_warn_and_no_call(app, tmp_path, tools):
    result = run(app, tmp_path, tools, env={"INSTANCE_IDS": f"{IDS[0]} ip-10-0-0-1"})
    assert "WARN: instance-ids: 'ip-10-0-0-1' is not an instance id; left out." in result.stderr, result.stderr
    assert ("NOTE: network nodes not recorded: INSTANCE_IDS holds a value that is not an instance id."
            in result.stderr), result.stderr
    assert topology_calls(result) == []
    assert network(stored(result)) == {}


@pytest.mark.parametrize("mode", ["--no-put", "--dry-run", "no-aws"])
@pytest.mark.parametrize("app", rh.APPS)
def test_no_put_dry_run_and_no_aws_cli_call_no_aws(app, mode, tmp_path, tools):
    args = () if mode == "no-aws" else (mode,)
    result = run(app, tmp_path, tools, *args, env={"INSTANCE_IDS": " ".join(IDS)}, aws=mode != "no-aws")
    why = {"--no-put": "--no-put calls no AWS", "--dry-run": "--dry-run calls no AWS",
           "no-aws": "no AWS CLI on the PATH"}[mode]
    assert f"NOTE: network nodes not recorded: {why}." in result.stderr, result.stderr
    assert topology_calls(result) == []
    item = result.dry_run_item() if mode == "--dry-run" else saved(result)
    assert network(item) == {} and item["placement_group"] == "synthetic-pg-1", item


# Guards: what these tests leave as it was.

@pytest.mark.parametrize("app", rh.APPS)
def test_without_instance_ids_there_is_no_call_no_field_and_no_message(app, tmp_path, tools):
    result = run(app, tmp_path, tools)
    assert topology_calls(result) == []
    assert network(stored(result)) == {}
    assert "network nodes" not in result.stderr and "instance-ids" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_char_or_metric_of_one_of_these_names_wins(app, tmp_path, tools):
    result = run(app, tmp_path, tools, "--char", "placement_group=caller-pg", "--metric", "network_instances_found=7",
                 env={"INSTANCE_IDS": " ".join(IDS)})
    item = stored(result)
    assert (item["placement_group"], item["network_instances_found"]) == ("caller-pg", 7), item
    (saved_file,) = result.saved()
    text = saved_file.read_text()
    assert text.count('"placement_group"') == 1 and text.count('"network_instances_found"') == 1, text


@pytest.mark.parametrize("app", rh.APPS)
def test_help_names_both_variables(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    assert re.search(r"^ +PLACEMENT_GROUP +\S", result.stdout, re.M), result.stdout
    assert re.search(r"^ +INSTANCE_IDS +\S", result.stdout, re.M), result.stdout
