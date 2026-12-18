"""The optional uploaders record the placement group and the network nodes, as the recorders do.

PLACEMENT_GROUP, when the job gives it, else the instance metadata's placement/group-name (IMDSv2; each request gives
up after 5 seconds, 2 to connect), is recorded as placement_group when it is a placement group name
(^[A-Za-z0-9._-]{1,255}$, tested in the C locale). A given value of another form is left out with a WARN, and the
metadata is then not asked. INSTANCE_IDS, when the job gives it, is described by EC2's DescribeInstanceTopology, at
most 100 ids a call: network_nodes_layer1 to _layer3 count the distinct network nodes in each layer, _layer4 too when
every instance's topology has four layers, and network_instances_found the instances described. When the call cannot
be made or fails, a NOTE says why, and the row is recorded without them. The GROMACS and LAMMPS uploaders give the
call --region RUN_REGION, else REGION, when that is a Region name; the Fluent uploader, whose aws_region is a zone,
RUN_REGION alone.

These tests run the three uploaders with a synthetic job's environment against the stub metadata, the stub EC2 answer
and the stub table of tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_placement.py -q
"""

from __future__ import annotations

import re
import subprocess

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NAMES = sorted(rh.UPLOADERS)
GROMACS_AND_LAMMPS = ["gromacs", "lammps"]
README = {"gromacs": "apps/Gromacs/dynamodb/README.md", "lammps": "apps/LAMMPS/dynamodb/README.md"}
GROUP = "synthetic-pg-1"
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
NOT_GROUP_NAMES = {"space": "pg 1", "slash": "pg/1", "page": "<html><body>Forbidden</body></html>",
                   "too-long": "p" * 256}


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def run(name: str, work, tools, imds: dict | None = None, env: dict | None = None, topology: str | None = TOPOLOGY,
        error: str | None = None, aws: bool = True) -> rh.Result:
    """Run one uploader with the stub metadata imds and, for describe-instance-topology, the stub EC2 answer topology
    (or the failure error)."""
    stubs = rh.Stubs(work, imds=imds, aws=aws)
    if error is not None:
        stubs.answer("ec2", "describe-instance-topology", error, error=True)
    elif topology is not None:
        stubs.answer("ec2", "describe-instance-topology", topology)
    return rh.run_uploader(name, work, tools, env=env, stubs=stubs)


def stored(name: str, result: rh.Result) -> dict:
    """The record the uploader wrote; it must have ended with status 0 and stored that record."""
    assert result.returncode == 0, result.stderr
    item = rh.uploader_item(name, result.work)
    assert list(result.stubs.rows(rh.UPLOADER_TABLES[name]).values()) == [item]
    return item


def network(item: dict) -> dict:
    return {k: item[k] for k in NETWORK_FIELDS if k in item}


def requests_to(result: rh.Result, path: str) -> list[list[str]]:
    """The curl calls whose URL ends with path."""
    return [call for call in result.stubs.curl_calls() if any(a.endswith(path) for a in call)]


def option(args: list[str], name: str) -> str | None:
    return args[args.index(name) + 1] if name in args else None


def topology_calls(result: rh.Result) -> list[dict]:
    return [c for c in result.stubs.aws_calls() if c["args"][:2] == ["ec2", "describe-instance-topology"]]


def call_ids(call: dict) -> list[str]:
    """The instance ids a describe-instance-topology call names."""
    args = call["args"]
    ids = []
    for arg in args[args.index("--instance-ids") + 1:]:
        if arg.startswith("--"):
            break
        ids.append(arg)
    return ids
# The placement group.


@pytest.mark.parametrize("name", NAMES)
def test_the_metadata_placement_group_is_recorded(name, tmp_path, tools):
    result = run(name, tmp_path, tools, imds={"placement/group-name": GROUP})
    assert stored(name, result)["placement_group"] == GROUP
    assert "placement_group" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_the_group_request_carries_the_token_fails_on_an_http_error_and_gives_up_within_5_seconds(name, tmp_path,
                                                                                                   tools):
    result = run(name, tmp_path, tools, imds={"placement/group-name": GROUP})
    (call,) = requests_to(result, "/latest/meta-data/placement/group-name")
    assert "-fs" in call and "X-aws-ec2-metadata-token: stub-token" in call, call
    assert (option(call, "--connect-timeout"), option(call, "--max-time")) == ("2", "5"), call


@pytest.mark.parametrize("name", GROMACS_AND_LAMMPS)
def test_the_gromacs_and_lammps_uploaders_ask_for_a_token_with_the_same_limits_and_nothing_else(name, tmp_path,
                                                                                                tools):
    result = run(name, tmp_path, tools, imds={"placement/group-name": GROUP})
    (token,) = requests_to(result, "/latest/api/token")
    assert "-fs" in token and option(token, "-X") == "PUT", token
    assert "X-aws-ec2-metadata-token-ttl-seconds: 60" in token, token
    assert (option(token, "--connect-timeout"), option(token, "--max-time")) == ("2", "5"), token
    assert len(result.stubs.curl_calls()) == 2, result.stubs.curl_calls()


@pytest.mark.parametrize("name", NAMES)
def test_a_given_placement_group_wins_and_the_metadata_is_not_asked(name, tmp_path, tools):
    result = run(name, tmp_path, tools, imds={"placement/group-name": GROUP}, env={"PLACEMENT_GROUP": "given-pg-2"})
    assert stored(name, result)["placement_group"] == "given-pg-2"
    assert requests_to(result, "placement/group-name") == []
    if name != "fluent":
        # No token request either: the GROMACS and LAMMPS uploaders ask the metadata nothing else.
        assert result.stubs.curl_calls() == []


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("value", list(NOT_GROUP_NAMES.values()), ids=list(NOT_GROUP_NAMES))
def test_a_given_value_that_is_not_a_placement_group_name_is_left_out_with_a_warn(name, value, tmp_path, tools):
    result = run(name, tmp_path, tools, imds={"placement/group-name": GROUP}, env={"PLACEMENT_GROUP": value})
    assert "placement_group" not in stored(name, result)
    assert f"WARN: placement_group: '{value}' is not a placement group name; left out.\n" in result.stderr
    assert requests_to(result, "placement/group-name") == []


@pytest.mark.parametrize("name", NAMES)
def test_a_name_of_255_characters_is_kept(name, tmp_path, tools):
    result = run(name, tmp_path, tools, env={"PLACEMENT_GROUP": "p" * 255})
    assert stored(name, result)["placement_group"] == "p" * 255
    assert "WARN: placement_group" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_a_placement_group_name_with_an_i_reads_in_a_turkish_locale(name, tmp_path, tools):
    """In a Turkish locale [a-z] leaves out i, so a name is tested in the C locale."""
    if "tr_TR.utf8" not in subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split():
        pytest.skip("the tr_TR.UTF-8 locale is not installed")
    result = run(name, tmp_path, tools, env={"PLACEMENT_GROUP": "pg-iii-1", "LC_ALL": "tr_TR.UTF-8"})
    assert stored(name, result)["placement_group"] == "pg-iii-1"


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("imds", [None, {}, {"placement/group-name": "<html><body>404 - Not Found</body></html>"}],
                         ids=["no-token", "no-group", "a-page"])
def test_no_answer_from_the_metadata_gives_no_placement_group(name, imds, tmp_path, tools):
    """A guard: it holds on the previous scripts too. With no token, the group is not asked."""
    result = run(name, tmp_path, tools, imds=imds)
    assert "placement_group" not in stored(name, result)
    assert "WARN: placement_group" not in result.stderr, result.stderr
    if imds is None:
        assert requests_to(result, "placement/group-name") == []
# The network nodes.


@pytest.mark.parametrize("name", NAMES)
def test_the_network_nodes_of_four_instances(name, tmp_path, tools):
    """One layer-1 node, one layer-2 node and two layer-3 nodes over four instances: 1, 1, 2 and 4, and no layer 4."""
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)})
    assert network(stored(name, result)) == {"network_nodes_layer1": 1, "network_nodes_layer2": 1,
                                             "network_nodes_layer3": 2, "network_instances_found": 4}
    assert "network nodes" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_the_fields_follow_the_region_in_the_record(name, tmp_path, tools):
    result = run(name, tmp_path, tools, imds={"placement/group-name": GROUP}, env={"INSTANCE_IDS": " ".join(IDS)})
    keys = list(stored(name, result))
    i = keys.index("aws_region" if name == "fluent" else "region")
    assert keys[i + 1:i + 6] == ["placement_group", "network_nodes_layer1", "network_nodes_layer2",
                                 "network_nodes_layer3", "network_instances_found"], keys


@pytest.mark.parametrize("name", NAMES)
def test_the_call_carries_the_ids_the_query_and_the_time_limits_and_comes_before_the_put(name, tmp_path, tools):
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)})
    (call,) = topology_calls(result)
    args = call["args"]
    assert call_ids(call) == IDS
    assert (option(args, "--query"), option(args, "--output")) == ("Instances[].NetworkNodes", "text"), args
    assert (option(args, "--cli-connect-timeout"), option(args, "--cli-read-timeout")) == ("5", "10"), args
    assert call["env"]["AWS_CLI_SESSION_ID_DISABLED"] == "true", call
    # The call comes before the put (the Fluent uploader's put names --region before put-item).
    order = [op for c in result.stubs.aws_calls() for op in ("describe-instance-topology", "put-item")
             if op in c["args"]]
    assert order == ["describe-instance-topology", "put-item"], result.stubs.aws_calls()


@pytest.mark.parametrize("name", GROMACS_AND_LAMMPS)
@pytest.mark.parametrize("env, region", [({}, "us-east-2"), ({"RUN_REGION": "eu-north-1"}, "eu-north-1"),
                                         ({"RUN_REGION": "eu-north-1b"}, None), ({"REGION": "us-east-2b"}, None),
                                         ({"REGION": None}, None)],
                         ids=["region", "run-region-wins", "run-region-a-zone", "region-a-zone", "none"])
def test_the_gromacs_and_lammps_call_takes_run_region_else_region_when_it_is_a_region_name(name, env, region,
                                                                                           tmp_path, tools):
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS), **env})
    (call,) = topology_calls(result)
    assert option(call["args"], "--region") == region, call


@pytest.mark.parametrize("env, region", [({}, None), ({"REGION": "us-east-2"}, None),
                                         ({"RUN_REGION": "eu-north-1"}, "eu-north-1"),
                                         ({"RUN_REGION": "eu-north-1b"}, None)],
                         ids=["none", "region-not-read", "run-region", "run-region-a-zone"])
def test_the_fluent_call_takes_run_region_alone(env, region, tmp_path, tools):
    """The Fluent uploader's aws_region is the zone (here us-east-2b): it never names the call's Region."""
    result = run("fluent", tmp_path, tools, imds={"placement/availability-zone": "us-east-2b"},
                 env={"INSTANCE_IDS": " ".join(IDS), **env})
    (call,) = topology_calls(result)
    assert option(call["args"], "--region") == region, call


@pytest.mark.parametrize("name", NAMES)
def test_ids_may_be_comma_space_or_newline_separated_and_each_is_asked_once(name, tmp_path, tools):
    ids = f"{IDS[0]},{IDS[1]}\n{IDS[2]} , {IDS[3]}  {IDS[0]},"
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": ids})
    (call,) = topology_calls(result)
    assert call_ids(call) == IDS
    assert stored(name, result)["network_instances_found"] == 4


@pytest.mark.parametrize("name", NAMES)
def test_a_four_layer_topology_also_gives_layer4(name, tmp_path, tools):
    lines = [f"{TOP}\t{MIDDLE}\t{BOTTOM[0]}\tnn-444444444444444{i % 3}" for i in range(4)]
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)}, topology="\n".join(lines) + "\n")
    assert network(stored(name, result)) == {"network_nodes_layer1": 1, "network_nodes_layer2": 1,
                                             "network_nodes_layer3": 1, "network_nodes_layer4": 3,
                                             "network_instances_found": 4}


@pytest.mark.parametrize("name", NAMES)
def test_layer4_is_left_out_unless_every_instance_has_one(name, tmp_path, tools):
    lines = TOPOLOGY.splitlines()
    lines[0] += "\tnn-4444444444444440"
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)}, topology="\n".join(lines) + "\n")
    assert network(stored(name, result)) == {"network_nodes_layer1": 1, "network_nodes_layer2": 1,
                                             "network_nodes_layer3": 2, "network_instances_found": 4}


@pytest.mark.parametrize("name", NAMES)
def test_more_than_100_ids_take_one_call_per_100(name, tmp_path, tools):
    """The API takes at most 100 instance ids a call. The stub gives each call the same four lines: 8 in all."""
    ids = [f"i-{n:017x}" for n in range(1, 102)]
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": " ".join(ids)})
    first, second = topology_calls(result)
    assert (call_ids(first), call_ids(second)) == (ids[:100], ids[100:])
    assert network(stored(name, result)) == {"network_nodes_layer1": 1, "network_nodes_layer2": 1,
                                             "network_nodes_layer3": 2, "network_instances_found": 8}


@pytest.mark.parametrize("name", NAMES)
def test_a_refused_call_gives_a_note_with_its_code_and_the_role_hint_and_the_row_is_stored(name, tmp_path, tools):
    result = run(name, tmp_path, tools, imds={"placement/group-name": GROUP}, env={"INSTANCE_IDS": " ".join(IDS)},
                 error=REFUSED)
    assert ("NOTE: network nodes not recorded: DescribeInstanceTopology failed (UnauthorizedOperation); the node's "
            "role needs ec2:DescribeInstanceTopology.\n") in result.stderr, result.stderr
    assert "arn:aws" not in result.stderr and "000000000000" not in result.stderr, result.stderr
    item = stored(name, result)
    assert network(item) == {} and item["placement_group"] == GROUP, item


@pytest.mark.parametrize("name", NAMES)
def test_another_failure_gives_its_exit_status_and_no_role_hint(name, tmp_path, tools):
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)},
                 error="\nCould not connect to the endpoint URL: \"https://ec2.us-east-2.amazonaws.com/\"\n")
    assert "NOTE: network nodes not recorded: DescribeInstanceTopology failed (exit 254).\n" in result.stderr, \
        result.stderr
    assert "role needs" not in result.stderr and "endpoint" not in result.stderr, result.stderr
    assert network(stored(name, result)) == {}


@pytest.mark.parametrize("name", NAMES)
def test_an_answer_with_no_node_line_gives_a_note(name, tmp_path, tools):
    """An instance type without topology, or an instance that is not running, is described with no network nodes."""
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)}, topology="None\nNone\n")
    assert ("NOTE: network nodes not recorded: DescribeInstanceTopology described none of the instances.\n"
            in result.stderr), result.stderr
    assert network(stored(name, result)) == {}


@pytest.mark.parametrize("name", NAMES)
def test_a_value_that_is_not_an_instance_id_gives_a_warn_a_note_and_no_call(name, tmp_path, tools):
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": f"{IDS[0]} node-1"})
    assert "WARN: instance-ids: 'node-1' is not an instance id; left out.\n" in result.stderr, result.stderr
    assert ("NOTE: network nodes not recorded: INSTANCE_IDS holds a value that is not an instance id.\n"
            in result.stderr), result.stderr
    assert topology_calls(result) == [] and network(stored(name, result)) == {}


@pytest.mark.parametrize("name", NAMES)
def test_without_an_aws_cli_a_note_says_so(name, tmp_path, tools):
    """Without the AWS CLI the put fails too, so the end status is not checked here; the record is still written."""
    result = run(name, tmp_path, tools, env={"INSTANCE_IDS": " ".join(IDS)}, aws=False)
    assert "NOTE: network nodes not recorded: no AWS CLI on the PATH.\n" in result.stderr, result.stderr
    assert network(rh.uploader_item(name, tmp_path)) == {}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("env", [{}, {"INSTANCE_IDS": " ,\n"}], ids=["none-given", "separators-only"])
def test_without_instance_ids_there_is_no_ec2_call_no_network_field_and_no_message(name, env, tmp_path, tools):
    """A guard: it holds on the previous scripts too."""
    result = run(name, tmp_path, tools, env=env)
    assert topology_calls(result) == [] and network(stored(name, result)) == {}
    assert "network nodes" not in result.stderr and "instance-ids" not in result.stderr, result.stderr
# The READMEs.


@pytest.mark.parametrize("name", GROMACS_AND_LAMMPS)
def test_each_readme_lists_the_six_fields_after_region_in_the_record_order(name):
    names = re.findall(r"^\| `([a-z0-9_]+)` \|", (rh.REPO / README[name]).read_text(), re.M)
    i = names.index("region")
    assert names[i + 1:i + 7] == ["placement_group", *NETWORK_FIELDS], names


@pytest.mark.parametrize("name", GROMACS_AND_LAMMPS)
def test_each_readme_names_the_permission_the_network_nodes_need(name):
    text = (rh.REPO / README[name]).read_text()
    step = text[text.index("### 2. Grant"):text.index("### 3.")]
    assert "`ec2:DescribeInstanceTopology`" in step and "`INSTANCE_IDS`" in step, step
