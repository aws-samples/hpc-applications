"""Texts that the cluster templates show in CloudFormation's console.

The four cluster templates under ParallelCluster/CloudFormation that create no directory take an FSx parameter:
"AUTO" creates a new FSx for Lustre file system for the cluster, in a nested stack of HPC-Storage.yaml, and an fs- ID
mounts an existing one. Their HeadNodeIp output is the head node's private IP address. These tests pin the FSx
parameter's description, the description of every template's output that holds the head node's private IP address,
and HPC-Storage.yaml's own description.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_parallelcluster_descriptions.py -q
"""
from __future__ import annotations

import pytest

import cfn_template as cfn

CLOUDFORMATION = cfn.REPO / "ParallelCluster" / "CloudFormation"
TEMPLATES = sorted(CLOUDFORMATION.glob("*.pc.yaml"))
# The templates that take the FSx parameter: those without a directory.
FSX_TEMPLATES = [p for p in TEMPLATES if "full-stack" not in p.name]

FSX_DESCRIPTION = ('Leave "AUTO" to create a new FSx for Lustre file system for the cluster, which is deleted with '
                   'this stack, or enter the ID (fs-...) of an existing file system to use it.')
HEAD_NODE_IP_DESCRIPTION = "Private IP address of the head node"
HEAD_NODE_IP = {"Fn::GetAtt": ["PclusterCluster", "headNode.privateIpAddress"]}
STORAGE_DESCRIPTION = "HPC-Storage"


def ids(paths) -> list[str]:
    return [str(p.relative_to(cfn.REPO)) for p in paths]


def test_these_are_the_templates():
    assert [p.name for p in FSX_TEMPLATES] == [
        "eu-north-1.GPU.pc.yaml", "eu-north-1.x86.pc.yaml", "us-east-1.Arm.pc.yaml", "us-east-2.x86.pc.yaml"]
    assert len(TEMPLATES) == 6


@pytest.mark.parametrize("path", FSX_TEMPLATES, ids=ids(FSX_TEMPLATES))
def test_the_fsx_parameter_says_what_auto_and_an_id_do(path):
    template = cfn.load(path)
    fsx = template["Parameters"]["FSx"]
    assert fsx["Description"] == FSX_DESCRIPTION, fsx["Description"]
    assert fsx["Default"] == "AUTO"
    # AUTO is what creates the nested storage stack.
    assert template["Conditions"]["CreateStorage"] == {"Fn::Equals": [{"Ref": "FSx"}, "AUTO"]}
    stacks = cfn.resources(template, "AWS::CloudFormation::Stack")
    assert stacks["HPCStorageStack"]["Condition"] == "CreateStorage"
    assert stacks["HPCStorageStack"]["Properties"]["TemplateURL"].endswith("/HPC-Storage.yaml")


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_the_head_nodes_private_address_is_described_as_private(path):
    outputs = cfn.load(path)["Outputs"]
    found = {name: o for name, o in outputs.items() if o.get("Value") == HEAD_NODE_IP}
    assert len(found) == 1, list(found)
    (name, output), = found.items()
    assert output["Description"] == HEAD_NODE_IP_DESCRIPTION, (name, output["Description"])
    if path in FSX_TEMPLATES:
        assert name == "HeadNodeIp"


def test_the_storage_template_is_described_as_storage():
    template = cfn.load(CLOUDFORMATION / "HPC-Storage.yaml")
    assert template["Description"] == STORAGE_DESCRIPTION
    assert list(cfn.resources(template, "AWS::FSx::FileSystem")) == ["FSxLustre"]
