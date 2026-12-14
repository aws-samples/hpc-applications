"""The ParallelCluster version and the operating system of the repository's cluster templates and configs.

Each template under ParallelCluster/CloudFormation creates its cluster with ParallelCluster's CloudFormation custom
resource (Custom::PclusterCluster), whose provider is a nested stack: the template that ParallelCluster publishes for
each version, in each Region,
https://<Region>-aws-parallelcluster.s3.<Region>.<URL suffix>/parallelcluster/<version>/templates/custom_resource/cluster.yaml.
These tests pin that each of the six templates has one such nested stack, of ParallelCluster 3.16.3 in the stack's own
Region, that the cluster is the one it provides, that the cluster's configuration carries the tag
hpc-applications:parallelcluster-version with the provider's version as its value, and that every template's cluster
and every config under ParallelCluster/config runs Amazon Linux 2023.

They also pin ParallelCluster/README.md to that version: every version it names is 3.16.3, but for 3.15.0, the
version of stacks launched before, which only its "Updating ..." sections name. Those sections link the 3.15.0
templates and configs at one commit of this repository; in a git checkout (outside one, those tests are skipped), the
tests check that the commit is in the history of HEAD or of origin/main and that its six templates are of
ParallelCluster 3.15.0.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_parallelcluster_version.py -q
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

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


# The tag that names the cluster's ParallelCluster version. Each template's cluster carries it, with the version of the
# template's provider as its value, so that a template that moves to another version also changes its cluster's
# configuration: an update of a stack of another version then always reaches the custom resource, which refuses it
# before it changes the cluster.
VERSION_TAG = "hpc-applications:parallelcluster-version"


def provider_version(template: dict) -> str:
    """The Version that a template gives the template URL of its PclusterClusterProvider."""
    _, variables = template["Resources"]["PclusterClusterProvider"]["Properties"]["TemplateURL"]["Fn::Sub"]
    return variables["Version"]


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_the_cluster_carries_its_providers_version_in_a_tag(path):
    template = cfn.load(path)
    configuration = template["Resources"]["PclusterCluster"]["Properties"]["ClusterConfiguration"]
    tags = configuration.get("Tags")
    assert isinstance(tags, list), "the cluster's configuration has no top-level Tags"
    values = [tag.get("Value") for tag in tags if isinstance(tag, dict) and tag.get("Key") == VERSION_TAG]
    assert len(values) == 1, tags
    assert isinstance(values[0], str) and values[0] == provider_version(template), (values[0], provider_version(template))


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_every_templates_cluster_runs_amazon_linux_2023(path):
    configuration = cfn.load(path)["Resources"]["PclusterCluster"]["Properties"]["ClusterConfiguration"]
    assert configuration["Image"]["Os"] == OS, configuration["Image"]


@pytest.mark.parametrize("path", CONFIGS, ids=ids(CONFIGS))
def test_every_config_runs_amazon_linux_2023(path):
    image = yaml.safe_load(path.read_text())["Image"]
    assert image["Os"] == OS, image


# --- The ParallelCluster page -----------------------------------------------------------------------------------------

PAGE = cfn.REPO / "ParallelCluster" / "README.md"

# The ParallelCluster version of the stacks launched before these templates.
EARLIER_VERSION = "3.15.0"

# A version number, x.y.z, not inside a longer dotted number.
_VERSION_TEXT = re.compile(r"(?<![\w.])\d+\.\d+\.\d+(?![\w.])")

# A link to a file or a directory of this repository at a full commit SHA.
_COMMIT_LINK = re.compile(r"https://github\.com/aws-samples/hpc-applications/(?:blob|tree)/([0-9a-f]{40})/([^)\s#?]+)")


def page_lines():
    """The page's lines, each with the heading of the section it is in."""
    heading = ""
    for line in PAGE.read_text().splitlines():
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
        yield heading, line


def test_every_version_on_the_page_is_3_16_3_but_3_15_0_in_the_update_sections():
    versions = []
    for heading, line in page_lines():
        for version in _VERSION_TEXT.findall(line):
            in_an_update_section = heading.startswith("Updating")
            versions.append((in_an_update_section, version))
            assert version == VERSION or (in_an_update_section and version == EARLIER_VERSION), (heading, line)
    assert (False, VERSION) in versions, "the page outside its update sections names no version"
    assert (True, EARLIER_VERSION) in versions, "the update sections name no earlier version"


def commit_links() -> set[tuple[str, str]]:
    return set(_COMMIT_LINK.findall(PAGE.read_text()))


def test_the_page_links_the_six_templates_and_the_configs_at_one_commit():
    links = commit_links()
    assert len({commit for commit, _ in links}) == 1, links
    assert {target for _, target in links} == \
        {str(p.relative_to(cfn.REPO)) for p in TEMPLATES} | {str(CONFIG.relative_to(cfn.REPO))}, links


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cfn.REPO), *args], capture_output=True)


def in_a_git_checkout() -> bool:
    try:
        top = git("rev-parse", "--show-toplevel")
    except FileNotFoundError:
        return False
    return top.returncode == 0 and Path(top.stdout.decode().strip()).resolve() == cfn.REPO.resolve()


needs_history = pytest.mark.skipif(not in_a_git_checkout(),
                                   reason="reads the repository's history: needs a git checkout of it")


@needs_history
def test_the_pages_commit_is_in_the_history_and_holds_the_3_15_0_templates(tmp_path):
    (commit,) = {commit for commit, _ in commit_links()}
    assert git("cat-file", "-e", f"{commit}^{{commit}}").returncode == 0, \
        f"{commit} is not in this clone; a shallow clone lacks it (git fetch --unshallow)"
    assert any(git("merge-base", "--is-ancestor", commit, ref).returncode == 0 for ref in ("HEAD", "origin/main")), \
        f"{commit} is not an ancestor of HEAD or of origin/main"
    assert git("cat-file", "-e", f"{commit}:{CONFIG.relative_to(cfn.REPO)}").returncode == 0
    for path in TEMPLATES:
        shown = git("show", f"{commit}:{path.relative_to(cfn.REPO)}")
        assert shown.returncode == 0, shown.stderr.decode()
        copy = tmp_path / path.name
        copy.write_bytes(shown.stdout)
        stacks = cfn.resources(cfn.load(copy), "AWS::CloudFormation::Stack")
        _, variables = stacks["PclusterClusterProvider"]["Properties"]["TemplateURL"]["Fn::Sub"]
        assert variables["Version"] == EARLIER_VERSION, (path.name, variables)
