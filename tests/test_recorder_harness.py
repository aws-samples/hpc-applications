"""The stubs of tests/recorder_harness.py behave as the commands they stand in for.

The stub aws stores a DynamoDB item by its record_id and replaces it on a second put, as DynamoDB does, unless the put
carries the condition attribute_not_exists(record_id): then a second put of an id is refused, with the error DynamoDB
returns, and the row stays as it was. It refuses every put in mode deny, answers other calls from the files a test
gives, and writes the AWS CLI's session cache under HOME unless AWS_CLI_SESSION_ID_DISABLED is true. The stub curl
answers the instance metadata from a dict, fails on a path the dict does not hold, and refuses every connection with
no dict. Every recorder runs through the harness. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_harness.py -q
"""
from __future__ import annotations

import json
import os
import subprocess

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def item(record_id: str, value: str) -> dict:
    return {"record_id": {"S": record_id}, "time_to_solution_seconds": {"N": value}}


def put(stubs: rh.Stubs, work, record_id: str, value: str, condition: bool, env: dict | None = None):
    item_file = work / f"{record_id}-{value}.json"
    item_file.write_text(json.dumps(item(record_id, value)))
    args = [str(stubs.dir / "aws"), "dynamodb", "put-item", "--region", "us-east-1", "--table-name", "T",
            "--item", f"file://{item_file}"]
    if condition:
        args += ["--condition-expression", rh.CONDITION]
    home = work / "home"
    home.mkdir(exist_ok=True)
    full_env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home), **stubs.env(), **(env or {})}
    return subprocess.run(args, env=full_env, capture_output=True, text=True, timeout=60)


def test_an_unconditional_second_put_replaces_the_row(tmp_path):
    stubs = rh.Stubs(tmp_path)
    assert put(stubs, tmp_path, "r1", "10", condition=False).returncode == 0
    assert put(stubs, tmp_path, "r1", "20", condition=False).returncode == 0
    assert stubs.rows("T") == {"r1": {"record_id": "r1", "time_to_solution_seconds": 20}}


def test_a_conditional_second_put_of_an_id_is_refused(tmp_path):
    stubs = rh.Stubs(tmp_path)
    assert put(stubs, tmp_path, "r1", "10", condition=True).returncode == 0
    refused = put(stubs, tmp_path, "r1", "20", condition=True)
    assert refused.returncode == 254
    assert "(ConditionalCheckFailedException)" in refused.stderr
    assert put(stubs, tmp_path, "r2", "30", condition=True).returncode == 0
    assert stubs.rows("T") == {"r1": {"record_id": "r1", "time_to_solution_seconds": 10},
                               "r2": {"record_id": "r2", "time_to_solution_seconds": 30}}
    assert [call["args"][-1] for call in stubs.aws_calls()] == [rh.CONDITION] * 3


def test_deny_mode_refuses_every_put(tmp_path):
    stubs = rh.Stubs(tmp_path, aws_mode="deny")
    refused = put(stubs, tmp_path, "r1", "10", condition=True)
    assert refused.returncode == 254
    assert "(AccessDeniedException)" in refused.stderr
    assert stubs.tables() == {}


def test_the_session_cache_is_written_unless_disabled(tmp_path):
    stubs = rh.Stubs(tmp_path)
    put(stubs, tmp_path, "r1", "10", condition=True)
    assert (tmp_path / "home" / ".aws" / "cli" / "cache" / "session.db").is_file()
    other = tmp_path / "other"
    other.mkdir()
    stubs = rh.Stubs(other)
    put(stubs, other, "r1", "10", condition=True, env={"AWS_CLI_SESSION_ID_DISABLED": "true"})
    assert not (other / "home" / ".aws").exists()
    assert stubs.aws_calls()[0]["env"]["AWS_CLI_SESSION_ID_DISABLED"] == "true"


def test_other_calls_are_answered_from_the_test_files(tmp_path):
    stubs = rh.Stubs(tmp_path)
    stubs.answer("ec2", "describe-something", '{"Things": []}')
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), **stubs.env()}
    answered = subprocess.run([str(stubs.dir / "aws"), "ec2", "describe-something"], env=env, capture_output=True,
                              text=True, timeout=60)
    assert (answered.returncode, json.loads(answered.stdout)) == (0, {"Things": []})
    stubs.answer("ec2", "describe-other", "An error occurred (UnauthorizedOperation)", error=True)
    refused = subprocess.run([str(stubs.dir / "aws"), "ec2", "describe-other"], env=env, capture_output=True,
                             text=True, timeout=60)
    assert (refused.returncode, refused.stderr) == (254, "An error occurred (UnauthorizedOperation)")
    unknown = subprocess.run([str(stubs.dir / "aws"), "s3", "ls"], env=env, capture_output=True, text=True, timeout=60)
    assert unknown.returncode == 252


def curl(stubs: rh.Stubs, *args: str):
    env = {"PATH": os.environ.get("PATH", ""), **stubs.env()}
    return subprocess.run([str(stubs.dir / "curl"), *args], env=env, capture_output=True, text=True, timeout=60)


def test_the_curl_stub_answers_the_instance_metadata(tmp_path):
    stubs = rh.Stubs(tmp_path, imds={"instance-type": "hpc7a.96xlarge", "placement/region": "us-east-2"})
    token = curl(stubs, "-fsS", "-X", "PUT", "http://169.254.169.254/latest/api/token")
    assert (token.returncode, token.stdout) == (0, "stub-token")
    answer = curl(stubs, "-fsS", "http://169.254.169.254/latest/meta-data/placement/region")
    assert (answer.returncode, answer.stdout) == (0, "us-east-2")
    missing = curl(stubs, "-fsS", "http://169.254.169.254/latest/meta-data/placement/group-name")
    assert (missing.returncode, missing.stdout) == (22, "")
    page = curl(stubs, "-s", "http://169.254.169.254/latest/meta-data/placement/group-name")
    assert page.returncode == 0 and "404" in page.stdout
    assert len(stubs.curl_calls()) == 4


def test_with_no_instance_metadata_every_request_is_refused(tmp_path):
    stubs = rh.Stubs(tmp_path)
    refused = curl(stubs, "-fsS", "http://169.254.169.254/latest/meta-data/instance-type")
    assert (refused.returncode, refused.stdout) == (7, "")


def test_the_host_tools_hide_the_commands_a_recorder_would_reach_out_with(tools):
    assert not any((tools / name).exists() for name in rh.HIDDEN)
    assert (tools / "bash").exists() and (tools / "awk").exists()


def test_plain_converts_dynamodb_json():
    value = {"a": {"S": "x"}, "b": {"N": "3"}, "c": {"N": "2.50"}, "d": {"BOOL": True}, "e": {"NULL": True},
             "f": {"L": [{"S": "y"}, {"N": "1"}]}, "g": {"M": {"h": {"S": "z"}}}}
    assert rh.plain(value) == {"a": "x", "b": 3, "c": 2.5, "d": True, "e": None, "f": ["y", 1], "g": {"h": "z"}}
    assert isinstance(rh.plain({"N": "100.0"}), float)


@pytest.mark.parametrize("app", rh.APPS)
def test_every_recorder_runs_through_the_harness(app, tmp_path, tools):
    """--no-put saves the record the run describes; --dry-run prints the same fields; neither calls aws or curl."""
    saved = rh.run_recorder(app, tmp_path / "save", tools, "--no-put")
    assert saved.returncode == 0, saved.stderr
    record = saved.saved_item()
    assert (record["instance_type"], record["num_cores"], record["num_instances"]) == ("hpc7a.96xlarge", 192, 1)
    assert record[rh.given_time_attribute(app)] == 100
    shown = rh.run_recorder(app, tmp_path / "show", tools, "--dry-run")
    assert shown.returncode == 0, shown.stderr
    printed = shown.dry_run_item()
    assert printed["instance_type"] == "hpc7a.96xlarge"
    assert shown.saved() == []
    assert saved.stubs.aws_calls() == [] and shown.stubs.aws_calls() == []


def test_the_uploaders_are_where_the_harness_says():
    assert all(script.is_file() for script in rh.UPLOADERS.values())
    assert all(rh.recorder(app).is_file() for app in rh.APPS)
