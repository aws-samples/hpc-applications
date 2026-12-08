"""Run the Active Directory template's PostLambda with stubs, for the stub tests.

ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml holds PostLambda's code inline. `run(event, world)` runs that
code, as the template holds it, on one custom-resource event, with stubs of boto3 and of cfnresponse, and returns
everything it printed or logged. A `World` holds, in memory, what the function reads and changes:

- the directory's users and their passwords;
- ReadOnlyPasswordSecret's versions and staging labels, with the moves Secrets Manager makes: PutSecretValue gives
  the new version AWSCURRENT and the version that was current AWSPREVIOUS;
- the instances the function stopped, every AWS call it made, the responses it sent to CloudFormation, and the
  seconds it waited (a stub of time.sleep, which returns at once).

A call can be made to fail before its effect (`World.failures`), or after it (`World.failures_after`: a call that went
through and whose response was lost), with an AWS error code or as botocore's ReadTimeoutError, which carries no AWS
response. A list of codes gives one per call, None for a call that works.

Events are built from the template's own Post properties (`post_properties`), with a value of the test's for each
password parameter, or, for a stack made from an earlier version of the template, from the properties that version
gave Post (`earlier_post_properties`).
"""
from __future__ import annotations

import contextlib
import io
import json
import logging
import secrets
import sys
import types
from unittest import mock

import cfn_template as cfn

TEMPLATE_PATH = cfn.REPO / "ParallelCluster" / "CloudFormation" / "HPC-ActiveDirectory.yaml"
TEMPLATE = cfn.load(TEMPLATE_PATH)
POST_CODE = TEMPLATE["Resources"]["PostLambda"]["Properties"]["Code"]["ZipFile"]
STACK_ID = "arn:aws:cloudformation:us-east-2:111122223333:stack/synthetic-ad/00000000-0000-0000-0000-000000000000"

# What resolve() gives the resources Post refers to.
SERVICE_TOKEN = "synthetic-PostLambda-Arn"
DIRECTORY_ID = "synthetic-Directory"
INSTANCE_ID = "synthetic-AdDomainAdminNode"
SECRET_ARN = "synthetic-ReadOnlyPasswordSecret"

# The directory's three accounts: Admin, and the two that the domain admin node creates.
USERS = ("Admin", "ReadOnlyUser", "user000")


def new_password() -> str:
    """A password made at random for one test, held in memory only."""
    return "Pw-" + secrets.token_urlsafe(18)


def password_parameters(template: dict = TEMPLATE) -> list[str]:
    """The template's parameters whose name contains "password", in any case."""
    return sorted(name for name in template.get("Parameters", {}) if "password" in name.lower())


def new_passwords() -> dict:
    """A password made at random for each of the template's password parameters."""
    return {name: new_password() for name in password_parameters()}


def resolve(value, passwords: dict):
    """A template value as CloudFormation would pass it: a password parameter as passwords[name], any other Ref or
    Fn::GetAtt as a synthetic value named after its target."""
    if isinstance(value, dict):
        if set(value) == {"Ref"}:
            name = value["Ref"]
            if name in password_parameters():
                return passwords[name]
            return f"synthetic-{name}"
        if set(value) == {"Fn::GetAtt"}:
            return "synthetic-" + "-".join(value["Fn::GetAtt"])
        return {k: resolve(v, passwords) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, passwords) for v in value]
    return value


def post_properties(passwords: dict) -> dict:
    """Post's properties as this version of the template gives them."""
    properties = resolve(TEMPLATE["Resources"]["Post"]["Properties"], passwords)
    assert properties["ServiceToken"] == SERVICE_TOKEN, properties["ServiceToken"]
    return properties


def earlier_post_properties(admin_password: str, with_secret: bool = True) -> dict:
    """Post's properties as the earlier versions of the template gave them, for a stack made from one of them: the
    admin password as AdminPassword, ReadOnlyPassword and UserPassword (every version from 4a60430d, 2026-05-22, to
    e32962b4). The first version, 4a60430d, had no ReadOnlyPasswordSecret, and gave no PasswordSecretArn."""
    properties = {
        "ServiceToken": SERVICE_TOKEN,
        "AdminNodeInstanceId": INSTANCE_ID,
        "DirectoryId": DIRECTORY_ID,
        "UserPassword": admin_password,
        "AdminPassword": admin_password,
        "ReadOnlyPassword": admin_password,
    }
    if with_secret:
        properties["PasswordSecretArn"] = SECRET_ARN
    return properties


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


class AwsError(Exception):
    """A stub of botocore's ClientError: response["Error"]["Code"] names the error. Its message names the code and
    the operation, as botocore's does, and never a parameter's value."""

    def __init__(self, code: str, operation: str):
        super().__init__(f"An error occurred ({code}) when calling the {operation} operation: synthetic")
        self.response = {"Error": {"Code": code, "Message": "synthetic"}}
        self.operation_name = operation


class ResourceNotFoundException(AwsError):
    """Secrets Manager's error for a secret with no value under the label asked for."""

    def __init__(self, operation: str):
        super().__init__("ResourceNotFoundException", operation)


class ReadTimeoutError(Exception):
    """A stub of botocore's ReadTimeoutError, raised once boto3's retries are spent: an HTTP client error, whose
    response is None, so it carries no AWS error code."""

    def __init__(self):
        super().__init__('Read timeout on endpoint URL: "https://example.invalid/"')
        self.response = None


def _raise(code, operation: str) -> None:
    if code == "ResourceNotFoundException":
        raise ResourceNotFoundException(operation)
    if code == "ReadTimeoutError":
        raise ReadTimeoutError()
    if code:
        raise AwsError(code, operation)


class World:
    """The directory and ReadOnlyPasswordSecret, in memory, and what the function did to them."""

    def __init__(self, users: dict | None = None, secret: tuple | list = ()):
        self.users = dict(users) if users is not None else {name: None for name in USERS}
        self.versions: dict[str, str] = {}      # version id -> secret string
        self.labels: dict[str, str] = {}        # staging label -> version id
        for value in secret:                    # oldest first
            self.put(value)
        self.stopped: list[str] = []
        self.calls: list[tuple] = []            # (service, operation, user or label), in order
        self.failures: dict[tuple, str | list] = {}        # (service, operation[, detail]) -> code, before the effect
        self.failures_after: dict[tuple, str | list] = {}  # the same, after it (ResetUserPassword, PutSecretValue)
        self.sent: list[tuple] = []             # (status, reason, data, physical id)
        self.given: list[str] = []              # every password the function passed to a call, failed calls too
        self.slept: list[float] = []            # the seconds of each time.sleep

    def put(self, value: str) -> str:
        version_id = f"synthetic-version-{len(self.versions) + 1}"
        self.versions[version_id] = value
        if "AWSCURRENT" in self.labels:
            self.labels["AWSPREVIOUS"] = self.labels["AWSCURRENT"]
        self.labels["AWSCURRENT"] = version_id
        return version_id

    @property
    def current(self) -> str | None:
        version_id = self.labels.get("AWSCURRENT")
        return self.versions[version_id] if version_id else None

    def labelled(self) -> dict:
        """Version id -> its staging labels, for the versions that have any (what DescribeSecret lists)."""
        found: dict[str, list] = {}
        for label, version_id in self.labels.items():
            found.setdefault(version_id, []).append(label)
        return found

    def labelled_values(self) -> list:
        """The values that GetSecretValue can still read by a staging label."""
        return [self.versions[version_id] for version_id in self.labelled()]

    def operations(self, service: str | None = None) -> list:
        return [(c[1], c[2]) for c in self.calls if service is None or c[0] == service]

    def passwords(self) -> set:
        """Every password this world holds or was given: the users', the secret's versions', and every password the
        function passed to a call."""
        return {v for v in (*self.users.values(), *self.versions.values(), *self.given) if v}


class _Client:
    service = ""

    def __init__(self, world: World):
        self.world = world

    def _failure(self, failures: dict, operation: str, detail):
        code = failures.get((self.service, operation, detail)) or failures.get((self.service, operation))
        if isinstance(code, list):  # one code per call, in order
            code = code.pop(0) if code else None
        return code

    def _call(self, operation: str, detail=None) -> None:
        self.world.calls.append((self.service, operation, detail))
        _raise(self._failure(self.world.failures, operation, detail), operation)

    def _after(self, operation: str, detail=None) -> None:
        """The call had its effect; its response may still be lost."""
        _raise(self._failure(self.world.failures_after, operation, detail), operation)


class _DirectoryService(_Client):
    service = "ds"

    def reset_user_password(self, *, DirectoryId, UserName, NewPassword):
        self.world.given.append(NewPassword)
        self._call("ResetUserPassword", UserName)
        if DirectoryId != DIRECTORY_ID or UserName not in self.world.users:
            raise AwsError("EntityDoesNotExistException", "ResetUserPassword")
        self.world.users[UserName] = NewPassword
        self._after("ResetUserPassword", UserName)
        return {}


class _Ec2(_Client):
    service = "ec2"

    def stop_instances(self, *, InstanceIds):
        self._call("StopInstances")
        self.world.stopped.extend(InstanceIds)
        return {}


class _SecretsManager(_Client):
    service = "secretsmanager"

    def __init__(self, world: World):
        super().__init__(world)
        self.exceptions = types.SimpleNamespace(ResourceNotFoundException=ResourceNotFoundException)

    def _secret(self, secret_id: str, operation: str) -> None:
        if secret_id != SECRET_ARN:
            raise AwsError("ResourceNotFoundException", operation)

    def get_secret_value(self, *, SecretId, VersionId=None, VersionStage=None):
        self._call("GetSecretValue", VersionStage)
        self._secret(SecretId, "GetSecretValue")
        version_id = VersionId or self.world.labels.get(VersionStage or "AWSCURRENT")
        if version_id not in self.world.versions:
            raise ResourceNotFoundException("GetSecretValue")
        return {"ARN": SECRET_ARN, "VersionId": version_id, "SecretString": self.world.versions[version_id],
                "VersionStages": self.world.labelled().get(version_id, [])}

    def put_secret_value(self, *, SecretId, SecretString, ClientRequestToken=None):
        self.world.given.append(SecretString)
        self._call("PutSecretValue")
        self._secret(SecretId, "PutSecretValue")
        version_id = self.world.put(SecretString)
        self._after("PutSecretValue")
        return {"ARN": SECRET_ARN, "VersionId": version_id, "VersionStages": ["AWSCURRENT"]}

    def describe_secret(self, *, SecretId):
        self._call("DescribeSecret")
        self._secret(SecretId, "DescribeSecret")
        return {"ARN": SECRET_ARN, "VersionIdsToStages": {k: list(v) for k, v in self.world.labelled().items()}}

    def update_secret_version_stage(self, *, SecretId, VersionStage, RemoveFromVersionId=None, MoveToVersionId=None):
        self._call("UpdateSecretVersionStage", VersionStage)
        self._secret(SecretId, "UpdateSecretVersionStage")
        if RemoveFromVersionId is not None and self.world.labels.get(VersionStage) != RemoveFromVersionId:
            raise AwsError("InvalidParameterException", "UpdateSecretVersionStage")
        if MoveToVersionId is not None:
            if MoveToVersionId not in self.world.versions:
                raise AwsError("InvalidParameterException", "UpdateSecretVersionStage")
            self.world.labels[VersionStage] = MoveToVersionId
        elif VersionStage == "AWSCURRENT":
            raise AwsError("InvalidParameterException", "UpdateSecretVersionStage")  # AWSCURRENT can only move
        else:
            del self.world.labels[VersionStage]
        return {"ARN": SECRET_ARN}


def stub_modules(world: World) -> dict[str, types.ModuleType]:
    clients = {"ds": _DirectoryService, "ec2": _Ec2, "secretsmanager": _SecretsManager}
    boto3 = types.ModuleType("boto3")
    boto3.__version__ = "0.0-stub"
    boto3.client = lambda service, *args, **kwargs: clients[service](world)

    cfnresponse = types.ModuleType("cfnresponse")
    cfnresponse.SUCCESS, cfnresponse.FAILED = "SUCCESS", "FAILED"

    def send(event, context, responseStatus, responseData, physicalResourceId=None, noEcho=False, reason=None):
        # What the real cfnresponse.send prints before its PUT to the response URL.
        world.sent.append((responseStatus, reason, responseData, physicalResourceId))
        print("Response body:")
        print(json.dumps({"Status": responseStatus,
                          "Reason": reason or f"See the details in CloudWatch Log Stream: {context.log_stream_name}",
                          "PhysicalResourceId": physicalResourceId or context.log_stream_name,
                          "StackId": event["StackId"], "RequestId": event["RequestId"],
                          "LogicalResourceId": event["LogicalResourceId"], "NoEcho": noEcho, "Data": responseData}))

    cfnresponse.send = send

    time = types.ModuleType("time")
    time.sleep = world.slept.append
    return {"boto3": boto3, "cfnresponse": cfnresponse, "time": time}


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def run(e: dict, world: World, modules: dict | None = None) -> str:
    """Run PostLambda's handler, from the template, on event `e`; return everything it printed or logged. `modules`
    replaces further modules while it runs (for example a stub of secrets)."""
    out, records = io.StringIO(), _Records()
    root = logging.getLogger()
    level = root.level
    root.addHandler(records)
    try:
        with mock.patch.dict(sys.modules, {**stub_modules(world), **(modules or {})}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            namespace = {"__name__": "index"}
            exec(compile(POST_CODE, "PostLambda/index.py", "exec"), namespace)
            context = types.SimpleNamespace(log_stream_name="synthetic-log-stream", function_name="PostLambda")
            namespace["handler"](e, context)
    finally:
        root.removeHandler(records)
        root.setLevel(level)
    return out.getvalue() + "\n".join(records.messages)


def pieces(value: str, size: int = 8) -> set:
    """Every `size`-character piece of `value`, so that a part of a password counts as shown too."""
    return {value[i:i + size] for i in range(max(len(value) - size + 1, 1))}


def check(condition: bool, message: str) -> None:
    """Assert `condition` with `message`. pytest prints the operands of a failing assert in a test module; this module
    is not a test module, so its asserts are not rewritten: a test passes a comparison of passwords here, and a failure
    shows the message and never the values."""
    __tracebackhide__ = True
    assert condition, message


def assert_not_shown(values, output: str) -> None:
    """No value of `values`, and no 8-character piece of one, is in `output`. The check is made first, and this
    frame is left out of tracebacks, so a failure names the problem without printing the values or the output."""
    __tracebackhide__ = True
    values = [v for v in values if v]
    shown = sum(any(piece in output for piece in pieces(v)) for v in values)
    assert shown == 0, f"{shown} of the {len(values)} password value(s) reached the function's output"


def statuses(world: World) -> list:
    return [status for status, _, _, _ in world.sent]
