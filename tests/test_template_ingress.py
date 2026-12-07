"""Inbound rules of the security groups in the repository's CloudFormation templates.

No security group of these templates admits traffic from every address (0.0.0.0/0 or ::/0), whether the rule is in
the group's SecurityGroupIngress or an AWS::EC2::SecurityGroupIngress of its own. The domain admin node of
ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml opens every connection it needs itself, and its role
(AmazonSSMManagedInstanceCore) lets Session Manager reach it, so its group has no inbound rule at all.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_template_ingress.py -q
"""
from __future__ import annotations

import pytest

import cfn_template as cfn

EVERY_ADDRESS = {"0.0.0.0/0", "::/0"}
TEMPLATES = cfn.templates()


def inbound_rules(template: dict):
    for name, group in cfn.resources(template, "AWS::EC2::SecurityGroup").items():
        for rule in group.get("Properties", {}).get("SecurityGroupIngress", []):
            yield name, rule
    for name, rule in cfn.resources(template, "AWS::EC2::SecurityGroupIngress").items():
        yield name, rule.get("Properties", {})


@pytest.mark.parametrize("path", TEMPLATES, ids=[str(p.relative_to(cfn.REPO)) for p in TEMPLATES])
def test_no_inbound_rule_admits_every_address(path):
    open_rules = [(name, rule) for name, rule in inbound_rules(cfn.load(path))
                  if any(rule.get(key) in EVERY_ADDRESS for key in ("CidrIp", "CidrIpv6")
                         if isinstance(rule.get(key), str))]
    assert open_rules == [], open_rules


def test_the_ad_admin_node_group_has_no_inbound_rule():
    template = cfn.load(cfn.REPO / "ParallelCluster" / "CloudFormation" / "HPC-ActiveDirectory.yaml")
    group = template["Resources"]["AdDomainAdminNodeSecurityGroup"]
    assert "SecurityGroupIngress" not in group["Properties"]
    assert [name for name, rule in cfn.resources(template, "AWS::EC2::SecurityGroupIngress").items()
            if rule["Properties"].get("GroupId") == {"Ref": "AdDomainAdminNodeSecurityGroup"}] == []
    role = template["Resources"]["JoinRole"]["Properties"]
    assert "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore" in role["ManagedPolicyArns"]
    node = template["Resources"]["AdDomainAdminNode"]["Properties"]
    assert node["SecurityGroupIds"] == [{"Ref": "AdDomainAdminNodeSecurityGroup"}]
