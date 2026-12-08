"""What the cluster nodes may read of the Active Directory template's secrets.

ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml makes the managed policy DomainCertificateSecretReadPolicy for
the cluster's nodes, and the two full-stack templates attach it to the head node and to every compute queue. It lets
them read the domain certificate (DomainCertificateSecret), which ad-certificate-setup.sh puts where SSSD verifies the
directory, and nothing else. The read-only account's password (ReadOnlyPasswordSecret) is read by ParallelCluster's
head node, for SSSD: ParallelCluster gives the head node's role, which it makes itself, its own permission to read
DirectoryService/PasswordSecretArn, and its compute nodes take SSSD's configuration from the head node. So, of the
template's roles and policies, only PostRole may read that secret, and the full-stack templates' head nodes let
ParallelCluster make their role, restrict their instance metadata, and so the role's credentials, to a few superusers
(HeadNode/Imds/Secured), and name the secret as PasswordSecretArn.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_ad_template_node_policy.py -q
"""
from __future__ import annotations

import pytest
import yaml

import cfn_template as cfn

CLOUDFORMATION = cfn.REPO / "ParallelCluster" / "CloudFormation"
AD = cfn.load(CLOUDFORMATION / "HPC-ActiveDirectory.yaml")
RESOURCES = AD["Resources"]
FULL_STACK = sorted(CLOUDFORMATION.glob("*.full-stack.pc.yaml"))
AD_CONFIG = cfn.REPO / "ParallelCluster" / "config" / "us-east-2.x86.openzfs-ad.pc.yaml"
POLICY_OUTPUT = {"Fn::GetAtt": ["HPCActiveDirectoryStack", "Outputs.DomainCertificateSecretReadPolicy"]}
CERTIFICATE_OUTPUT = {"Fn::GetAtt": ["HPCActiveDirectoryStack", "Outputs.DomainCertificateSecretArn"]}
PASSWORD_OUTPUT = {"Fn::GetAtt": ["HPCActiveDirectoryStack", "Outputs.ReadOnlyPasswordSecretArn"]}


def as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def readers_of(secret: str) -> list:
    """The template's roles and policies that may read `secret` (a Ref to it, or a wildcard)."""
    found = set()
    for name, resource in RESOURCES.items():
        if resource["Type"] == "AWS::IAM::Role":
            documents = [p["PolicyDocument"] for p in resource["Properties"].get("Policies", [])]
        elif resource["Type"] in ("AWS::IAM::ManagedPolicy", "AWS::IAM::Policy"):
            documents = [resource["Properties"]["PolicyDocument"]]
        else:
            continue
        for statement in (s for d in documents for s in d["Statement"]):
            reads = {"secretsmanager:GetSecretValue", "secretsmanager:*", "*"} & set(as_list(statement["Action"]))
            on = any(r == {"Ref": secret} or r == "*" for r in as_list(statement.get("Resource", [])))
            if reads and on and statement.get("Effect", "Allow") == "Allow":
                found.add(name)
    return sorted(found)


def test_the_cluster_nodes_policy_allows_reading_the_domain_certificate_only():
    document = RESOURCES["DomainCertificateSecretReadPolicy"]["Properties"]["PolicyDocument"]
    assert document["Statement"] == [{"Effect": "Allow", "Action": ["secretsmanager:GetSecretValue"],
                                      "Resource": [{"Ref": "DomainCertificateSecret"}]}]


def test_of_the_templates_roles_and_policies_only_post_role_may_read_the_read_only_password():
    assert readers_of("ReadOnlyPasswordSecret") == ["PostRole"]
    assert readers_of("DomainCertificateSecret") == ["DomainCertificateSecretReadPolicy",
                                                     "DomainCertificateSetupLambdaRole"]


@pytest.mark.parametrize("path", FULL_STACK, ids=[p.name for p in FULL_STACK])
def test_the_full_stack_cluster_reads_the_password_through_parallelclusters_own_head_node_role(path):
    cluster = cfn.load(path)["Resources"]["PclusterCluster"]["Properties"]["ClusterConfiguration"]
    assert cluster["DirectoryService"]["PasswordSecretArn"] == PASSWORD_OUTPUT
    head = cluster["HeadNode"]
    assert "InstanceRole" not in head["Iam"] and "InstanceProfile" not in head["Iam"], "ParallelCluster makes the role"
    assert head["Imds"]["Secured"] is True
    nodes = [head, *cluster["Scheduling"]["SlurmQueues"]]
    for node in nodes:
        assert {"Policy": POLICY_OUTPUT} in node["Iam"]["AdditionalIamPolicies"], node.get("Name", "HeadNode")
        assert node["CustomActions"]["OnNodeStart"]["Args"] == [CERTIFICATE_OUTPUT], node.get("Name", "HeadNode")


def test_the_ad_cluster_config_lets_parallelcluster_make_the_head_nodes_role():
    config = yaml.safe_load(AD_CONFIG.read_text())
    iam = config["HeadNode"]["Iam"]
    assert "InstanceRole" not in iam and "InstanceProfile" not in iam
    assert {"Policy": "REPLACE_WITH_AD_CERTIFICATE_SECRET_READ_POLICY_ARN"} in iam["AdditionalIamPolicies"]
