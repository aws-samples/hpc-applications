"""The ParallelCluster version and the operating system of the repository's cluster templates and configs.

Each template under ParallelCluster/CloudFormation creates its cluster with ParallelCluster's CloudFormation custom
resource (Custom::PclusterCluster), whose provider is a nested stack: the template that ParallelCluster publishes for
each version, in each Region,
https://<Region>-aws-parallelcluster.s3.<Region>.<URL suffix>/parallelcluster/<version>/templates/custom_resource/cluster.yaml.
These tests pin that each of the six templates has one such nested stack, of ParallelCluster 3.16.3 in the stack's own
Region, that the cluster is the one it provides, and that every template's cluster and every config under
ParallelCluster/config runs Amazon Linux 2023.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_parallelcluster_version.py -q
"""
from __future__ import annotations

import pytest
import yaml

import cfn_template as cfn

CLOUDFORMATION = cfn.REPO / "ParallelCluster" / "CloudFormation"
CONFIG = cfn.REPO / "ParallelCluster" / "config"
TEMPLATES = sorted(CLOUDFORMATION.glob("*.pc.yaml"))
CONFIGS = sorted(CONFIG.glob("*.yaml"))

# The ParallelCluster version of every template.
VERSION = "3.16.3"
# The provider's template, as the templates name it: an Fn::Sub of this text, whose ${Version} comes from its variable
# map and whose Region and URL suffix are the stack's own.
PROVIDER_URL = ("https://${AWS::Region}-aws-parallelcluster.s3.${AWS::Region}.${AWS::URLSuffix}"
                "/parallelcluster/${Version}/templates/custom_resource/cluster.yaml")
# The variable maps the templates give it: the version alone, or the version and the stack's Region, which the text
# does not use (it takes the pseudo parameter ${AWS::Region}).
PROVIDER_VARIABLES = [{"Version": VERSION}, {"Version": VERSION, "Region": {"Ref": "AWS::Region"}}]
# The operating system of every cluster.
OS = "alinux2023"


def ids(paths) -> list[str]:
    return [str(p.relative_to(cfn.REPO)) for p in paths]


def is_provider(stack: dict) -> bool:
    """Whether a nested stack's template is ParallelCluster's provider, of any version."""
    url = stack["Properties"]["TemplateURL"]
    return isinstance(url, dict) and set(url) == {"Fn::Sub"} and isinstance(url["Fn::Sub"], list) \
        and url["Fn::Sub"][0] == PROVIDER_URL


def test_these_are_the_templates_and_configs():
    assert [p.name for p in TEMPLATES] == [
        "eu-north-1.GPU.pc.yaml", "eu-north-1.x86.full-stack.pc.yaml", "eu-north-1.x86.pc.yaml",
        "us-east-1.Arm.pc.yaml", "us-east-2.x86.full-stack.pc.yaml", "us-east-2.x86.pc.yaml"]
    assert [p.name for p in CONFIGS] == ["eu-north-1.GPU.yaml", "eu-north-1.x86.yaml", "us-east-1.Arm.yaml",
                                         "us-east-2.x86.openzfs-ad.pc.yaml", "us-east-2.x86.yaml"]


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_the_provider_is_parallelcluster_3_16_3_in_the_stacks_region(path):
    stacks = cfn.resources(cfn.load(path), "AWS::CloudFormation::Stack")
    providers = [name for name, stack in stacks.items() if is_provider(stack)]
    assert providers == ["PclusterClusterProvider"], providers
    _, variables = stacks["PclusterClusterProvider"]["Properties"]["TemplateURL"]["Fn::Sub"]
    assert variables in PROVIDER_VARIABLES, variables


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_the_cluster_is_the_one_that_provider_creates(path):
    clusters = cfn.resources(cfn.load(path), "Custom::PclusterCluster")
    assert list(clusters) == ["PclusterCluster"], list(clusters)
    assert clusters["PclusterCluster"]["Properties"]["ServiceToken"] == \
        {"Fn::GetAtt": ["PclusterClusterProvider", "Outputs.ServiceToken"]}


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_every_templates_cluster_runs_amazon_linux_2023(path):
    configuration = cfn.load(path)["Resources"]["PclusterCluster"]["Properties"]["ClusterConfiguration"]
    assert configuration["Image"]["Os"] == OS, configuration["Image"]


@pytest.mark.parametrize("path", CONFIGS, ids=ids(CONFIGS))
def test_every_config_runs_amazon_linux_2023(path):
    image = yaml.safe_load(path.read_text())["Image"]
    assert image["Os"] == OS, image
