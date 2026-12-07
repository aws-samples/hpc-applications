"""What the Active Directory template's PostLambda writes to its log.

ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml gives its custom resource Post the directory's admin
password under three keys, AdminPassword, ReadOnlyPassword and UserPassword, and PostLambda prints the event it
receives. These tests run PostLambda's own code, as the template holds it, with stubs of boto3 and of cfnresponse (the
stub prints what the real one prints: the response URL and the response body). Each event is built from the
template's own Post properties, with a password made at random in memory for the AdminPassword parameter, so a
property added to Post later is in the event too. The password must not appear in anything the function prints or
logs, on a create, an update (whose OldResourceProperties hold the earlier password) or a delete, and the function
must still reset the three users' passwords, store the read-only user's in its secret and stop the admin node.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_ad_template_postlambda_log.py -q
"""
from __future__ import annotations

import json
import logging
import secrets
import sys
import types

import pytest

import cfn_template as cfn

TEMPLATE_PATH = cfn.REPO / "ParallelCluster" / "CloudFormation" / "HPC-ActiveDirectory.yaml"
TEMPLATE = cfn.load(TEMPLATE_PATH)
PASSWORD_PARAMETER = "AdminPassword"
POST_CODE = TEMPLATE["Resources"]["PostLambda"]["Properties"]["Code"]["ZipFile"]
STACK_ID = "arn:aws:cloudformation:us-east-2:111122223333:stack/synthetic-ad/00000000-0000-0000-0000-000000000000"


def new_password() -> str:
    """A password made at random for one test, held in memory only."""
    return "Pw-" + secrets.token_urlsafe(18)


def assert_not_shown(values, output: str) -> None:
    """None of `values` is in `output`. The check is made first, and this frame is left out of tracebacks, so a
    failure names the problem without printing the values or the output."""
    __tracebackhide__ = True
    shown = sum(value in output for value in values)
    assert shown == 0, f"{shown} of the {len(values)} password value(s) reached the function's output"


def resolve(value, password: str):
    """A template value as CloudFormation would pass it: the password parameter as `password`, any other Ref or
    Fn::GetAtt as a synthetic value named after its target."""
    if isinstance(value, dict):
        if set(value) == {"Ref"}:
            return password if value["Ref"] == PASSWORD_PARAMETER else f"synthetic-{value['Ref']}"
        if set(value) == {"Fn::GetAtt"}:
            return "synthetic-" + "-".join(value["Fn::GetAtt"])
        return {k: resolve(v, password) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, password) for v in value]
    return value


def post_properties(password: str) -> dict:
    return resolve(TEMPLATE["Resources"]["Post"]["Properties"], password)


def event(request_type: str, properties: dict, old_properties: dict | None = None) -> dict:
    e = {
        "RequestType": request_type,
        "ServiceToken": properties["ServiceToken"],
        "ResponseURL": "https://example.invalid/synthetic-response",
        "StackId": STACK_ID,
        "RequestId": "synthetic-request",
        "LogicalResourceId": "Post",
        "ResourceType": "Custom::PostLambda",
        "ResourceProperties": properties,
    }
    if request_type != "Create":
        e["PhysicalResourceId"] = "SYNTHETICPHYSID0"
    if old_properties is not None:
        e["OldResourceProperties"] = old_properties
    return e


class Calls:
    """The AWS calls and the cfnresponse.send calls that the function made, in memory."""

    def __init__(self):
        self.aws: list[tuple[str, str, dict]] = []
        self.sent: list[tuple] = []


def stub_modules(calls: Calls) -> dict[str, types.ModuleType]:
    boto3 = types.ModuleType("boto3")
    boto3.__version__ = "0.0-stub"

    class Client:
        def __init__(self, service):
            self.service = service

        def __getattr__(self, operation):
            def call(**kwargs):
                calls.aws.append((self.service, operation, kwargs))
                return {}
            return call

    boto3.client = lambda service, *args, **kwargs: Client(service)

    cfnresponse = types.ModuleType("cfnresponse")
    cfnresponse.SUCCESS, cfnresponse.FAILED = "SUCCESS", "FAILED"

    def send(event, context, status, data, physical_resource_id=None, no_echo=False, reason=None):
        # What the real cfnresponse.send prints before its PUT to the response URL.
        calls.sent.append((status, data, physical_resource_id))
        print(event["ResponseURL"])
        print("Response body:")
        print(json.dumps({"Status": status, "Reason": reason or "stub", "PhysicalResourceId": physical_resource_id,
                          "StackId": event["StackId"], "RequestId": event["RequestId"],
                          "LogicalResourceId": event["LogicalResourceId"], "NoEcho": no_echo, "Data": data}))

    cfnresponse.send = send
    return {"boto3": boto3, "cfnresponse": cfnresponse}


@pytest.fixture
def run_post(monkeypatch, capsys, caplog):
    """Run PostLambda's handler on an event; return everything it printed or logged, and its calls."""
    root = logging.getLogger()
    level = root.level

    def run(e: dict) -> tuple[str, Calls]:
        calls = Calls()
        for name, module in stub_modules(calls).items():
            monkeypatch.setitem(sys.modules, name, module)
        caplog.set_level(logging.DEBUG)
        namespace = {"__name__": "index"}
        exec(compile(POST_CODE, "PostLambda/index.py", "exec"), namespace)
        context = types.SimpleNamespace(log_stream_name="synthetic-log-stream", function_name="PostLambda")
        namespace["handler"](e, context)
        out = capsys.readouterr()
        logged = "\n".join(record.getMessage() for record in caplog.records)
        return out.out + out.err + logged, calls

    yield run
    root.setLevel(level)


def test_the_event_carries_the_password_under_three_keys():
    """The premise of the other tests: Post's properties give the function the password three times."""
    keys = {k for k, v in TEMPLATE["Resources"]["Post"]["Properties"].items() if v == {"Ref": PASSWORD_PARAMETER}}
    assert keys == {"AdminPassword", "ReadOnlyPassword", "UserPassword"}, keys


def test_a_create_prints_no_password_and_does_its_work(run_post):
    password = new_password()
    output, calls = run_post(event("Create", post_properties(password)))
    assert_not_shown([password], output)
    assert "[REDACTED]" in output
    resets = [(c[2]["UserName"], c[2]["NewPassword"] == password) for c in calls.aws
              if c[:2] == ("ds", "reset_user_password")]
    assert resets == [("ReadOnlyUser", True), ("user000", True), ("Admin", True)], resets
    stored = [c[2] for c in calls.aws if c[:2] == ("secretsmanager", "put_secret_value")]
    assert [s["SecretId"] for s in stored] == ["synthetic-ReadOnlyPasswordSecret"]
    stored_password = stored[0]["SecretString"] == password
    assert stored_password, "the read-only user's password was not stored in its secret"
    assert [c[2] for c in calls.aws if c[:2] == ("ec2", "stop_instances")] == \
        [{"InstanceIds": ["synthetic-AdDomainAdminNode"]}]
    assert [status for status, _, _ in calls.sent] == ["SUCCESS"]


def test_an_update_prints_neither_the_new_nor_the_earlier_password(run_post):
    new, earlier = new_password(), new_password()
    output, calls = run_post(event("Update", post_properties(new), post_properties(earlier)))
    assert_not_shown([new, earlier], output)
    assert calls.aws == []
    assert [status for status, _, _ in calls.sent] == ["SUCCESS"]


def test_a_delete_prints_no_password(run_post):
    password = new_password()
    output, calls = run_post(event("Delete", post_properties(password)))
    assert_not_shown([password], output)
    assert calls.aws == []
    assert [status for status, _, _ in calls.sent] == ["SUCCESS"]


def test_a_password_key_is_masked_in_any_case_and_at_any_depth(run_post):
    """Keys that contain "password" in another case, and inside lists and dicts nested in the properties."""
    password, nested, listed, cased = (new_password() for _ in range(4))
    properties = post_properties(password)
    properties["Extra"] = {"Users": [{"Name": "synthetic-user", "ServicePassword": listed},
                                     {"Nested": {"adminPASSWORD": nested}}],
                           "PASSWORD": cased}
    output, _ = run_post(event("Update", properties, post_properties(password)))
    assert_not_shown([password, nested, listed, cased], output)
    assert "synthetic-user" in output, "values under other keys are printed as before"


def test_no_other_function_is_given_the_password():
    """The template's other custom resources print or log their events as they are, so none of them may carry the
    password parameter; nor may any function's own configuration."""
    for name, resource in TEMPLATE["Resources"].items():
        if resource.get("Type", "").startswith("Custom::") and name != "Post":
            assert PASSWORD_PARAMETER not in cfn.refs(resource.get("Properties", {})), name
    for name, function in cfn.resources(TEMPLATE, "AWS::Lambda::Function").items():
        assert PASSWORD_PARAMETER not in cfn.refs(function.get("Properties", {})), name
