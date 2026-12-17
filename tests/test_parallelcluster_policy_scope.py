"""The IAM policy that ParallelCluster's custom resource uses on the cluster's roles, in the cluster templates.

Each template under ParallelCluster/CloudFormation passes one managed policy of its own, PClusterPolicy, to the
provider of its cluster (the nested stack PclusterClusterProvider) as the provider's AdditionalIamPolicies parameter,
so that the custom resource can attach and detach the IAM policies that the cluster's configuration names.

These tests pin that, in each of the six templates, the policy allows exactly those two actions, and only on the
account's roles under the IAM path /parallelcluster/, never on every role.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_parallelcluster_policy_scope.py -q
"""
from __future__ import annotations

import pytest

import cfn_template as cfn

TEMPLATES = sorted((cfn.REPO / "ParallelCluster" / "CloudFormation").glob("*.pc.yaml"))

# The one statement of PClusterPolicy: its actions, and the roles it may act on.
ACTIONS = ["iam:AttachRolePolicy", "iam:DetachRolePolicy"]
ROLES = {"Fn::Sub": "arn:${AWS::Partition}:iam::${AWS::AccountId}:role/parallelcluster/*"}


def ids(paths) -> list[str]:
    return [str(p.relative_to(cfn.REPO)) for p in paths]


def as_list(value) -> list:
    """An IAM element's values: a list as it is, a single value as a list of one."""
    return value if isinstance(value, list) else [value]


def test_these_are_the_six_templates():
    assert [p.name for p in TEMPLATES] == [
        "eu-north-1.GPU.pc.yaml", "eu-north-1.x86.full-stack.pc.yaml", "eu-north-1.x86.pc.yaml",
        "us-east-1.Arm.pc.yaml", "us-east-2.x86.full-stack.pc.yaml", "us-east-2.x86.pc.yaml"]


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_the_provider_gets_the_policy(path):
    stacks = cfn.resources(cfn.load(path), "AWS::CloudFormation::Stack")
    parameters = stacks["PclusterClusterProvider"]["Properties"]["Parameters"]
    assert parameters["AdditionalIamPolicies"] == {"Ref": "PClusterPolicy"}, parameters


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_the_policy_attaches_and_detaches_only_on_the_roles_under_parallelcluster(path):
    policy = cfn.resources(cfn.load(path), "AWS::IAM::ManagedPolicy")["PClusterPolicy"]
    statements = as_list(policy["Properties"]["PolicyDocument"]["Statement"])
    assert len(statements) == 1, statements
    statement = statements[0]
    assert set(statement) == {"Effect", "Action", "Resource"}, statement
    assert statement["Effect"] == "Allow"
    assert sorted(as_list(statement["Action"])) == ACTIONS, statement["Action"]
    assert as_list(statement["Resource"]) == [ROLES], statement["Resource"]
