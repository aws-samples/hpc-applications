"""The boot scripts that the repository's cluster templates and configs give ParallelCluster.

ParallelCluster fetches a node's CustomActions scripts when the node boots, and runs them as root: the head node once,
at launch, and every compute node each time it starts. Every Script line of the six templates under
ParallelCluster/CloudFormation and the five configs under ParallelCluster/config names a script of
ParallelCluster/post-install at one commit of this repository, the same commit for all of them, so that a change to a
script reaches only clusters launched from a template that names the later commit. No line fetches a script from a
branch or from an S3 bucket.

ParallelCluster refuses an update that changes a head node's boot script, which the head node ran once, at launch.
Every template's head node names the pinned line, as its queues do, and no template or config offers a choice of line:
a stack launched from an earlier version of the templates, whose head node names another line, is updated with the
templates of its version (the ParallelCluster page says how). A change to a boot script takes two commits
(CONTRIBUTING.md, "Changing a boot script"): the script, then every Script line moved to that commit, merged with a
merge commit. That pull request also keeps the head node's earlier pinned URL selectable, since every stack launched
from the earlier templates names it and ParallelCluster refuses a change to it: for example a parameter of the six
templates that keeps the earlier commit's line on the head node. It says on the ParallelCluster page which value fits
which head node's line, and adapts these tests, which allow one pinned commit and no earlier line.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_boot_script_pins.py -q
The last two tests read the repository's history with git: outside a git checkout of it they are skipped, and they
fail in a clone that lacks the pinned commit.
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
POST_INSTALL = cfn.REPO / "ParallelCluster" / "post-install"
TEMPLATES = sorted(CLOUDFORMATION.glob("*.pc.yaml"))
CONFIGS = sorted(CONFIG.glob("*.yaml"))
PINNED = re.compile(r"^https://raw\.githubusercontent\.com/aws-samples/hpc-applications/([0-9a-f]{40})"
                    r"/ParallelCluster/post-install/([A-Za-z0-9._-]+)$")
MAIN = "https://raw.githubusercontent.com/aws-samples/hpc-applications/main/ParallelCluster/post-install/"


def ids(paths) -> list[str]:
    return [str(p.relative_to(cfn.REPO)) for p in paths]


def scripts(value, where: str = ""):
    """(where, value) for every Script key in `value`, at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "Script":
                yield f"{where}/Script", item
            else:
                yield from scripts(item, f"{where}/{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            name = item.get("Name") if isinstance(item, dict) else None
            yield from scripts(item, f"{where}/{name or index}")


def head_node_and_queues(configuration: dict):
    yield "HeadNode", configuration["HeadNode"]
    for queue in configuration["Scheduling"]["SlurmQueues"]:
        yield queue["Name"], queue


def template_cluster(path: Path) -> dict:
    return cfn.load(path)["Resources"]["PclusterCluster"]["Properties"]["ClusterConfiguration"]


def every_script():
    """(file, where, value) for every Script line of the templates and the configs."""
    for path in TEMPLATES:
        for where, value in scripts(cfn.load(path)):
            yield path.name, where, value
    for path in CONFIGS:
        for where, value in scripts(yaml.safe_load(path.read_text())):
            yield path.name, where, value


def pinned_urls():
    """Every URL that names a commit: every Script line."""
    yield from every_script()


def pin_of(url: str) -> tuple[str, str]:
    match = PINNED.match(url)
    assert match, url
    return match[1], match[2]


def test_these_are_the_templates_and_configs_that_name_boot_scripts():
    assert [p.name for p in TEMPLATES] == [
        "eu-north-1.GPU.pc.yaml", "eu-north-1.x86.full-stack.pc.yaml", "eu-north-1.x86.pc.yaml",
        "us-east-1.Arm.pc.yaml", "us-east-2.x86.full-stack.pc.yaml", "us-east-2.x86.pc.yaml"]
    assert [p.name for p in CONFIGS] == ["eu-north-1.GPU.yaml", "eu-north-1.x86.yaml", "us-east-1.Arm.yaml",
                                         "us-east-2.x86.openzfs-ad.pc.yaml", "us-east-2.x86.yaml"]


def test_every_script_line_names_one_commit_of_the_repository():
    found = list(every_script())
    assert len(found) == 46, len(found)
    for name, where, value in found:
        assert isinstance(value, str) and PINNED.match(value), (name, where, value)


def test_every_line_names_the_same_commit():
    commits = {pin_of(url)[0] for _, _, url in pinned_urls()}
    assert len(commits) == 1, commits


def test_every_script_named_is_in_the_tree():
    files = {pin_of(url)[1] for _, _, url in pinned_urls()}
    assert files == {"post-install.headnode.sh", "post-install.compute.sh", "ad-certificate-setup.sh"}
    for file in files:
        assert (POST_INSTALL / file).is_file(), file


def test_no_script_comes_from_a_bucket_or_a_branch():
    for name, where, value in every_script():
        assert not value.startswith("s3://") and not value.startswith(MAIN), (name, where, value)
    for path in TEMPLATES + CONFIGS:
        code = [line.strip() for line in path.read_text().splitlines() if not line.lstrip().startswith("#")]
        main = [line for line in code if "/hpc-applications/main/" in line]
        assert main == [], (path.name, main)


@pytest.mark.parametrize("path", TEMPLATES + CONFIGS, ids=ids(TEMPLATES + CONFIGS))
def test_no_template_or_config_offers_a_choice_of_boot_script(path):
    """No parameter or condition picks a node's Script line: each is one URL. Earlier versions of the templates took
    EarlierStackUpdate and its condition KeepEarlierHeadNodeScript, for the head node's main-branch line."""
    text = path.read_text()
    assert "EarlierStackUpdate" not in text and "KeepEarlierHeadNodeScript" not in text, path.name
    if path in TEMPLATES:
        for where, value in scripts(cfn.load(path)):
            assert isinstance(value, str), (where, value)


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_every_head_node_and_queue_names_the_pinned_line(path):
    for name, node in head_node_and_queues(template_cluster(path)):
        for where, value in scripts(node.get("CustomActions", {})):
            assert isinstance(value, str) and PINNED.match(value), (name, where, value)


# --- The pinned commit, in the repository's history -----------------------------------------------------------------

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


def the_commit() -> str:
    return next(pin_of(url)[0] for _, _, url in pinned_urls())


@needs_history
def test_the_pinned_commit_is_in_the_history_of_the_checkout():
    commit = the_commit()
    assert git("cat-file", "-e", f"{commit}^{{commit}}").returncode == 0, \
        f"{commit} is not in this clone; a shallow clone lacks it (git fetch --unshallow)"
    assert git("merge-base", "--is-ancestor", commit, "HEAD").returncode == 0, f"{commit} is not an ancestor of HEAD"


@needs_history
def test_the_pinned_commit_holds_every_script_as_the_tree_does():
    """A stale pin: a script changed in the tree after the commit that the Script lines name."""
    commit = the_commit()
    for file in sorted({pin_of(url)[1] for _, _, url in pinned_urls()}):
        shown = git("show", f"{commit}:ParallelCluster/post-install/{file}")
        assert shown.returncode == 0, (file, shown.stderr.decode())
        assert shown.stdout == (POST_INSTALL / file).read_bytes(), \
            f"{file} differs from its copy at {commit}: move every Script line to the commit that changed it"
