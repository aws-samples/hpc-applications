"""The Active Directory template's PostRole and Lambda's default log group for PostLambda.

In ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml, PostLambda logs to a log group of the stack,
PostLambdaLogGroup (tests/test_ad_template_log_groups.py). Lambda writes a function's logs to /aws/lambda/<function
name> when the function names no log group, as PostLambda did in the versions of the template before it had
PostLambdaLogGroup, whose PostRole could write logs anywhere. In the rollback of a failed update of a stack made from
one of them, CloudFormation can run that earlier code for Post's rollback request.

So PostRole may not write to /aws/lambda/<PostLambda's name>: a policy of its own, PostLambdaDefaultLogGroupDeny,
attached to PostRole and not one of PostRole's Policies, denies logs:CreateLogGroup, logs:CreateLogStream and
logs:PutLogEvents there, and Post depends on it. CloudFormation deletes a resource that an update created only once its
rollback has put the stack back, so the deny holds while the earlier code serves the rollback. That ordering is
CloudFormation's, and a stub cannot show it: these tests check the policy as the template holds it, and evaluate, as
IAM does, PostRole's permissions for the calls Lambda makes to write a function's logs, with the template's references
resolved to synthetic names. Under PostRole's own grants, and under the earlier versions' grant of those three actions
on every resource, the calls for the default group are denied, and the calls for PostLambdaLogGroup are not.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_ad_template_post_default_log_group.py -q
"""
from __future__ import annotations

import re

import cfn_template as cfn

TEMPLATE_PATH = cfn.REPO / "ParallelCluster" / "CloudFormation" / "HPC-ActiveDirectory.yaml"
TEMPLATE = cfn.load(TEMPLATE_PATH)
RESOURCES = TEMPLATE["Resources"]
DENY = "PostLambdaDefaultLogGroupDeny"
LOG_ACTIONS = ("logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents")

# What the template's references resolve to here.
REGION, ACCOUNT = "us-east-2", "111122223333"
FUNCTION_NAME = "synthetic-ad-PostLambda-0A1B2C3D4E5F"
OWN_GROUP_NAME = "synthetic-ad-PostLambdaLogGroup-6G7H8I9J0K1L"
VALUES = {"AWS::Partition": "aws", "AWS::Region": REGION, "AWS::AccountId": ACCOUNT, "PostLambda": FUNCTION_NAME}
ATTRIBUTES = {"PostLambdaLogGroup.Arn": f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:{OWN_GROUP_NAME}:*"}

# PostRole's log permissions in the versions of the template before PostLambdaLogGroup (4a60430d to 4771f6da, all of
# 2026-05-22), whose PostLambda named no log group.
EARLIER_LOG_GRANT = {"Effect": "Allow", "Action": list(LOG_ACTIONS), "Resource": "*"}


def as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def resolve(value):
    """A policy value as CloudFormation would give it to IAM: Ref, Fn::GetAtt and Fn::Sub resolved through VALUES and
    ATTRIBUTES, any other name to a synthetic value."""
    if isinstance(value, dict):
        if set(value) == {"Ref"}:
            return VALUES.get(value["Ref"], f"synthetic-{value['Ref']}")
        if set(value) == {"Fn::GetAtt"}:
            name = ".".join(value["Fn::GetAtt"])
            return ATTRIBUTES.get(name, f"synthetic-{name}")
        if set(value) == {"Fn::Sub"}:
            sub = value["Fn::Sub"]
            text, variables = (sub[0], sub[1]) if isinstance(sub, list) else (sub, {})
            resolved = {k: resolve(v) for k, v in variables.items()}
            return re.sub(r"\$\{([^}]+)\}",
                          lambda m: resolved.get(m.group(1)) or VALUES.get(m.group(1), f"synthetic-{m.group(1)}"),
                          text)
        return {k: resolve(v) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v) for v in value]
    return value


def matches(pattern: str, value: str, ignore_case: bool) -> bool:
    """IAM's wildcard match: * stands for any characters, colons included, and ? for one character."""
    regex = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern)
    return re.fullmatch(regex, value, re.IGNORECASE if ignore_case else 0) is not None


def decision(statements: list, action: str, resource: str) -> str:
    """"deny" when a Deny statement applies, else "allow" when an Allow statement does, else "implicit": IAM's decision
    on one principal's identity-based policies."""
    def applies(statement):
        return (any(matches(a, action, ignore_case=True) for a in as_list(statement["Action"]))
                and any(matches(r, resource, ignore_case=False) for r in as_list(statement["Resource"])))
    if any(s["Effect"] == "Deny" and applies(s) for s in statements):
        return "deny"
    if any(s["Effect"] == "Allow" and applies(s) for s in statements):
        return "allow"
    return "implicit"


def lambda_log_calls(group_name: str) -> list:
    """The calls Lambda makes with a function's role to write its logs to `group_name`, with the log group's ARN in
    both its forms, and a log stream's."""
    group = f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:{group_name}"
    stream = f"{group}:log-stream:2026/12/08/[$LATEST]0123456789abcdef0123456789abcdef"
    return [(action, resource) for action in LOG_ACTIONS for resource in (group, group + ":*", stream)]


def own_statements(role: str) -> list:
    return [s for p in RESOURCES[role]["Properties"].get("Policies", []) for s in p["PolicyDocument"]["Statement"]]


def attached_statements(role: str) -> list:
    """The statements of the template's policies that are resources of their own and attached to `role`."""
    found = []
    for resource in RESOURCES.values():
        properties = resource.get("Properties", {})
        if resource["Type"] in ("AWS::IAM::Policy", "AWS::IAM::ManagedPolicy") and \
                {"Ref": role} in properties.get("Roles", []):
            found += as_list(properties["PolicyDocument"]["Statement"])
        elif resource["Type"] == "AWS::IAM::RolePolicy" and properties.get("RoleName") == {"Ref": role}:
            found += as_list(properties["PolicyDocument"]["Statement"])
    return found


def post_role_statements() -> list:
    """PostRole's statements, its own and those of the policies attached to it, resolved."""
    return resolve(own_statements("PostRole") + attached_statements("PostRole"))


# --- The policy ---------------------------------------------------------------------------------------------------

def test_post_role_is_denied_the_three_log_actions_on_its_functions_default_log_group():
    deny = RESOURCES[DENY]
    assert deny["Type"] == "AWS::IAM::Policy"
    properties = deny["Properties"]
    assert properties["Roles"] == [{"Ref": "PostRole"}]
    assert "Groups" not in properties and "Users" not in properties
    assert properties["PolicyDocument"]["Statement"] == [{
        "Effect": "Deny",
        "Action": list(LOG_ACTIONS),
        "Resource": [
            {"Fn::Sub": "arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/"
                        "${PostLambda}"},
            {"Fn::Sub": "arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/"
                        "${PostLambda}:*"},
        ],
    }]
    assert RESOURCES["PostLambda"]["Properties"]["Role"] == {"Fn::GetAtt": ["PostRole", "Arn"]}


def test_the_deny_is_a_policy_of_its_own_that_post_depends_on():
    """The deny is a resource of the update, not a change of PostRole, so CloudFormation removes it only after a
    rollback, and Post waits for it."""
    names = [p["PolicyName"] for p in RESOURCES["PostRole"]["Properties"]["Policies"]]
    assert RESOURCES[DENY]["Properties"]["PolicyName"] not in names, names
    assert [s for s in own_statements("PostRole") if s.get("Effect", "Allow") != "Allow"] == []
    assert DENY in as_list(RESOURCES["Post"].get("DependsOn", [])), RESOURCES["Post"].get("DependsOn")


def test_the_policies_attached_to_post_role_only_deny():
    """PostRole's grants stay in its own Policies (tests/test_ad_template_log_groups.py checks its log grants): no
    policy attached to it allows anything."""
    statements = attached_statements("PostRole")
    assert statements, "no policy is attached to PostRole"
    assert all(s["Effect"] == "Deny" for s in statements), statements


# --- What IAM decides --------------------------------------------------------------------------------------------

def test_lambda_may_not_write_post_lambdas_logs_to_the_default_group():
    statements = post_role_statements()
    for action, resource in lambda_log_calls(f"/aws/lambda/{FUNCTION_NAME}"):
        assert decision(statements, action, resource) == "deny", (action, resource)


def test_the_deny_holds_under_the_earlier_versions_grant_on_every_resource():
    """When an earlier version's PostRole is back in a rollback, its grant allows the three actions everywhere: the
    deny, attached to the same role, still refuses them for the default group."""
    deny = resolve(attached_statements("PostRole"))
    for action, resource in lambda_log_calls(f"/aws/lambda/{FUNCTION_NAME}"):
        assert decision([EARLIER_LOG_GRANT], action, resource) == "allow", (action, resource)
        assert decision([EARLIER_LOG_GRANT, *deny], action, resource) == "deny", (action, resource)


def test_lambda_may_still_write_post_lambdas_logs_to_its_own_group():
    statements = post_role_statements()
    deny = resolve(attached_statements("PostRole"))
    own = f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:{OWN_GROUP_NAME}"
    assert decision(statements, "logs:CreateLogStream", own + ":*") == "allow"
    assert decision(statements, "logs:PutLogEvents", own + ":log-stream:synthetic-stream") == "allow"
    for action, resource in lambda_log_calls(OWN_GROUP_NAME):
        assert decision(statements, action, resource) != "deny", (action, resource)
        assert decision([EARLIER_LOG_GRANT, *deny], action, resource) == "allow", (action, resource)


def test_the_deny_names_post_lambdas_default_group_only():
    """Neither another function's default group nor a group of the stack: a name that only starts with PostLambda's
    is not denied."""
    deny = resolve(attached_statements("PostRole"))
    assert deny, "no policy is attached to PostRole"
    for group in (f"/aws/lambda/{FUNCTION_NAME}-other", "/aws/lambda/synthetic-ad-PrepLambda-0A1B2C3D4E5F",
                  OWN_GROUP_NAME):
        for action, resource in lambda_log_calls(group):
            assert decision(deny, action, resource) == "implicit", (action, resource)
