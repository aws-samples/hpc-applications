"""Where the Lambda functions of the repository's CloudFormation templates write their logs.

Lambda writes a function's logs to /aws/lambda/<function name> unless the function names another log group, and it
creates that default group itself, outside the stack: with no retention, and left behind when the stack is deleted.
So every function of these templates (today the four custom-resource functions of
ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml) names a log group of its own stack in LoggingConfig, with a
retention that CloudWatch Logs accepts, deleted with the stack, and with no fixed name (an update of a stack made
before it creates the group without meeting the default one). The function's role may write logs only to that group,
and may not create a log group: the role then refers to the group, so CloudFormation deletes the role before the
group, and nothing can make the group again once the stack is gone.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_ad_template_log_groups.py -q
"""
from __future__ import annotations

import pytest

import cfn_template as cfn

# The retention values CloudWatch Logs accepts (PutRetentionPolicy).
RETENTION_DAYS = {1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288,
                  3653}

FUNCTIONS = [(path, name) for path in cfn.templates()
             for name in cfn.resources(cfn.load(path), "AWS::Lambda::Function")]


def test_the_ad_template_has_its_four_functions():
    ad = cfn.REPO / "ParallelCluster" / "CloudFormation" / "HPC-ActiveDirectory.yaml"
    assert sorted(name for path, name in FUNCTIONS if path == ad) == \
        ["CleanupLambda", "DomainCertificateSetupLambda", "PostLambda", "PrepLambda"]


def log_group_of(template: dict, function: dict) -> str:
    target = function["Properties"].get("LoggingConfig", {}).get("LogGroup")
    assert isinstance(target, dict) and set(target) == {"Ref"}, f"LoggingConfig.LogGroup is {target!r}"
    return target["Ref"]


@pytest.mark.parametrize("path,name", FUNCTIONS, ids=[f"{p.name}:{n}" for p, n in FUNCTIONS])
def test_each_function_logs_to_a_group_of_its_stack_with_a_retention(path, name):
    template = cfn.load(path)
    group_name = log_group_of(template, template["Resources"][name])
    group = template["Resources"].get(group_name)
    assert group is not None and group["Type"] == "AWS::Logs::LogGroup", group_name
    assert group["Properties"].get("RetentionInDays") in RETENTION_DAYS, group
    assert group.get("DeletionPolicy", "Delete") == "Delete", group
    assert group.get("UpdateReplacePolicy", "Delete") == "Delete", group
    assert "LogGroupName" not in group["Properties"], group
    others = [n for n, f in cfn.resources(template, "AWS::Lambda::Function").items()
              if n != name and f["Properties"].get("LoggingConfig", {}).get("LogGroup") == {"Ref": group_name}]
    assert others == [], f"{group_name} is shared with {others}"


@pytest.mark.parametrize("path,name", FUNCTIONS, ids=[f"{p.name}:{n}" for p, n in FUNCTIONS])
def test_each_functions_role_writes_logs_only_to_that_group(path, name):
    template = cfn.load(path)
    function = template["Resources"][name]
    group_name = log_group_of(template, function)
    role_ref = function["Properties"]["Role"]
    assert role_ref == {"Fn::GetAtt": [role_ref["Fn::GetAtt"][0], "Arn"]}, role_ref
    role = template["Resources"][role_ref["Fn::GetAtt"][0]]
    assert role["Type"] == "AWS::IAM::Role"
    assert not role["Properties"].get("ManagedPolicyArns"), "a managed policy could grant logs on any group"
    log_statements = []
    for policy in role["Properties"].get("Policies", []):
        for statement in policy["PolicyDocument"]["Statement"]:
            actions = statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]]
            if any(a.startswith("logs:") or a in ("*", "logs:*") for a in actions):
                log_statements.append((actions, statement["Resource"]))
    assert log_statements, "the role cannot write logs"
    for actions, resource in log_statements:
        assert sorted(actions) == ["logs:CreateLogStream", "logs:PutLogEvents"], actions
        assert resource == {"Fn::GetAtt": [group_name, "Arn"]}, resource
