"""Every resource that needs an attached internet gateway is created after the attachment.

CloudFormation's DependsOn page ("When a DependsOn attribute is required", "VPC-gateway attachment") says that when a
template defines a VPC, a gateway and a gateway attachment, the resources that require the gateway depend on the
gateway attachment, and lists among them Elastic IP addresses and Amazon VPC routes that include the internet gateway.
CloudFormation creates a resource after every resource named in its DependsOn and every resource that its properties
refer to through Ref, Fn::GetAtt and Fn::Sub, and creates the others in parallel.

So in every CloudFormation template of the repository that attaches an internet gateway, these tests require each
route whose GatewayId refers to that gateway, each Elastic IP and each NAT gateway to wait for the attachment: the
attachment is among the resources that it waits for, through DependsOn or references, at any depth.
HPC-Networking.yaml is such a template: its public route and its two Elastic IPs name the attachment in DependsOn,
and its NAT gateways wait for it through their Elastic IPs.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_gateway_attachment.py -q
"""
from __future__ import annotations

import copy

import pytest

import cfn_template as cfn

NETWORK = cfn.REPO / "ParallelCluster" / "CloudFormation" / "HPC-Networking.yaml"


def depends_on(resource: dict) -> set[str]:
    """The logical ids in a resource's DependsOn, which is a string or a list."""
    value = resource.get("DependsOn", [])
    return {value} if isinstance(value, str) else set(value)


def waits_for(template: dict, name: str) -> set[str]:
    """Every resource that CloudFormation creates before `name`: the resources in its DependsOn and those that its
    properties refer to, and theirs, at any depth."""
    resources = template["Resources"]
    found: set[str] = set()
    todo = [name]
    while todo:
        resource = resources[todo.pop()]
        for other in (depends_on(resource) | cfn.refs(resource.get("Properties", {}))) & set(resources):
            if other not in found:
                found.add(other)
                todo.append(other)
    return found


def attachments(template: dict) -> dict[str, set[str]]:
    """The template's internet gateways that a VPC-gateway attachment attaches, each with those attachments."""
    gateways = set(cfn.resources(template, "AWS::EC2::InternetGateway"))
    found: dict[str, set[str]] = {}
    for name, attachment in cfn.resources(template, "AWS::EC2::VPCGatewayAttachment").items():
        for gateway in cfn.refs(attachment.get("Properties", {}).get("InternetGatewayId")) & gateways:
            found.setdefault(gateway, set()).add(name)
    return found


def needs_attachment(template: dict) -> dict[str, set[str]]:
    """The resources that must wait for an attachment, each with the attachments that it can wait for: in a template
    that attaches an internet gateway, every route whose GatewayId refers to an attached gateway (that gateway's
    attachments), and every Elastic IP and NAT gateway (every attachment of the template)."""
    attached = attachments(template)
    if not attached:
        return {}
    every = set().union(*attached.values())
    found: dict[str, set[str]] = {}
    for name, route in cfn.resources(template, "AWS::EC2::Route").items():
        gateways = cfn.refs(route.get("Properties", {}).get("GatewayId")) & set(attached)
        if gateways:
            found[name] = set().union(*(attached[gateway] for gateway in gateways))
    for resource_type in ("AWS::EC2::EIP", "AWS::EC2::NatGateway"):
        for name in cfn.resources(template, resource_type):
            found[name] = set(every)
    return found


def not_after_the_attachment(template: dict) -> list[str]:
    """The resources of `needs_attachment` that wait for none of their attachments, sorted."""
    return sorted(name for name, needed in needs_attachment(template).items()
                  if not needed & waits_for(template, name))


ATTACHING = [path for path in cfn.templates() if attachments(cfn.load(path))]


def test_the_network_template_attaches_an_internet_gateway():
    """The network template is among the templates that the next test checks, so that test is not empty."""
    assert NETWORK in ATTACHING
    assert attachments(cfn.load(NETWORK)) == {"InternetGateway": {"AttachGateway"}}


@pytest.mark.parametrize("path", ATTACHING, ids=[path.relative_to(cfn.REPO).as_posix() for path in ATTACHING])
def test_every_route_through_the_gateway_and_every_elastic_ip_and_nat_gateway_wait_for_the_attachment(path):
    assert not_after_the_attachment(cfn.load(path)) == []


def test_the_public_route_names_the_attachment_in_dependson_as_the_elastic_ips_do():
    template = cfn.load(NETWORK)
    resources = template["Resources"]
    assert needs_attachment(template) == {name: {"AttachGateway"} for name in (
        "PublicRoute1", "NatGatewayAEIP", "NatGatewayBEIP", "NatGatewayA", "NatGatewayB")}
    for name in ("PublicRoute1", "NatGatewayAEIP", "NatGatewayBEIP"):
        assert depends_on(resources[name]) == {"AttachGateway"}, name
    for name in ("NatGatewayA", "NatGatewayB"):
        assert "AttachGateway" in waits_for(template, name), name


# The checks above on a small template of their own: a VPC, an attached internet gateway, a public route through it,
# an Elastic IP, a NAT gateway that uses it, and a private route through the NAT gateway.
SAMPLE = {"Resources": {
    "Vpc": {"Type": "AWS::EC2::VPC", "Properties": {"CidrBlock": "10.0.0.0/16"}},
    "Gateway": {"Type": "AWS::EC2::InternetGateway"},
    "Attachment": {"Type": "AWS::EC2::VPCGatewayAttachment",
                   "Properties": {"VpcId": {"Ref": "Vpc"}, "InternetGatewayId": {"Ref": "Gateway"}}},
    "Subnet": {"Type": "AWS::EC2::Subnet", "Properties": {"VpcId": {"Ref": "Vpc"}, "CidrBlock": "10.0.0.0/24"}},
    "Table": {"Type": "AWS::EC2::RouteTable", "Properties": {"VpcId": {"Ref": "Vpc"}}},
    "PublicRoute": {"Type": "AWS::EC2::Route", "Properties": {
        "RouteTableId": {"Ref": "Table"}, "DestinationCidrBlock": "0.0.0.0/0", "GatewayId": {"Ref": "Gateway"}}},
    "Address": {"Type": "AWS::EC2::EIP", "Properties": {"Domain": "vpc"}},
    "Nat": {"Type": "AWS::EC2::NatGateway", "Properties": {
        "AllocationId": {"Fn::GetAtt": ["Address", "AllocationId"]}, "SubnetId": {"Ref": "Subnet"}}},
    "PrivateRoute": {"Type": "AWS::EC2::Route", "Properties": {
        "RouteTableId": {"Ref": "Table"}, "DestinationCidrBlock": "0.0.0.0/0", "NatGatewayId": {"Ref": "Nat"}}},
}}


def sample(**depends) -> dict:
    """SAMPLE, with the DependsOn given for each resource named."""
    template = copy.deepcopy(SAMPLE)
    for name, value in depends.items():
        template["Resources"][name]["DependsOn"] = value
    return template


def test_the_check_names_each_resource_that_does_not_wait_for_the_attachment():
    assert not_after_the_attachment(sample()) == ["Address", "Nat", "PublicRoute"]


def test_a_nat_gateway_waits_for_the_attachment_through_its_elastic_ip():
    assert not_after_the_attachment(sample(Address="Attachment")) == ["PublicRoute"]


def test_a_dependson_given_as_a_string_or_as_a_list_counts():
    assert not_after_the_attachment(sample(Address=["Attachment"], PublicRoute="Attachment")) == []


def test_a_route_through_a_nat_gateway_is_not_a_route_through_the_internet_gateway():
    assert "PrivateRoute" not in needs_attachment(sample())
    assert "PublicRoute" in needs_attachment(sample())


def test_a_template_that_attaches_no_internet_gateway_needs_no_attachment():
    template = sample()
    del template["Resources"]["Attachment"]
    assert needs_attachment(template) == {}
