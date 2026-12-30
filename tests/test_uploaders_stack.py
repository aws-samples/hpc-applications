"""Each optional uploader records the software stack the run used, read on its node or given by the job.
cluster_platform (ParallelCluster or PCS), pc_version (that software's version: ParallelCluster's, or the AWS PCS
agent's) and efa_installer_version (the EFA installer's version) are each recorded as the job gives them
(CLUSTER_PLATFORM, PC_VERSION, EFA_INSTALLER_VERSION; the GROMACS launcher's PC_VERSION=unknown counts as not given),
else as read on the node: /opt/parallelcluster/.bootstrapped, /opt/aws/pcs/version and
/opt/amazon/efa_installed_packages. A value given in another form is left out with "WARN: <field>: '<value>' is not
<what>; left out.", one read in another form is left out silently, and a field with no value is left out (no more
unknown or Unknown). The Fluent uploader's pc_version is the bare version, and its kernel_version is uname -r on
Linux, no longer uname -a with the node's host name. efa_version stays the EFA provider's version. The two READMEs
list the three fields, in the record's order, each with what it holds.

These tests run the three uploaders with a synthetic job's environment, the node's files under RECORDER_SYSROOT, a
stub uname where a test puts one on the PATH, and the stub table of tests/recorder_harness.py. Every value is
synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_stack.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NAMES = sorted(rh.UPLOADERS)
FIELDS = ("cluster_platform", "pc_version", "efa_installer_version")
# What each launcher gives when it reads no stack: the GROMACS launcher's PC_VERSION is then "unknown".
NOT_GIVEN = {"fluent": {}, "gromacs": {"PC_VERSION": "unknown"}, "lammps": {}}
NODE_FILES = {"parallelcluster": ("opt/parallelcluster/.bootstrapped", "aws-parallelcluster-cookbook-3.16.3\n"),
              "pcs": ("opt/aws/pcs/version", "AGENT_VERSION='1.4.2'\n"),
              "efa": ("opt/amazon/efa_installed_packages",
                      "# EFA installer version: 1.51.0\n# Debug packages installed: no\n")}
README_ROWS = [
    "| `cluster_platform` | S | `ParallelCluster` or `PCS` (`CLUSTER_PLATFORM`, or read on the node); left out when "
    "neither is found |",
    "| `pc_version` | S | ParallelCluster's version, or the AWS PCS agent's; left out when neither is found |",
    "| `efa_installer_version` | S | The EFA installer's version (`EFA_INSTALLER_VERSION`, or "
    "`/opt/amazon/efa_installed_packages`); left out when not found |"]


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def node(work, *names: str, **texts: str) -> None:
    """Put the node's files under <work>/sysroot: NODE_FILES by name, or with another text (name=text)."""
    for name in names:
        texts.setdefault(name, NODE_FILES[name][1])
    for name, text in texts.items():
        target = work / "sysroot" / NODE_FILES[name][0]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


def upload(name: str, work, tools, env: dict | None = None, stubs: rh.Stubs | None = None) -> tuple[rh.Result, dict]:
    """Run one uploader; it must end with status 0 and store the JSON it wrote. Returns the result and that record."""
    result = rh.run_uploader(name, work, tools, env={**NOT_GIVEN[name], **(env or {})}, stubs=stubs)
    assert result.returncode == 0, result.stderr
    item = rh.uploader_item(name, work)
    assert list(result.stubs.rows(rh.UPLOADER_TABLES[name]).values()) == [item]
    return result, item


def stack(item: dict) -> dict:
    return {field: item[field] for field in FIELDS if field in item}


@pytest.mark.parametrize("name", NAMES)
def test_a_parallelcluster_node(name, tmp_path, tools):
    node(tmp_path, "parallelcluster", "efa")
    result, item = upload(name, tmp_path, tools)
    assert stack(item) == {"cluster_platform": "ParallelCluster", "pc_version": "3.16.3",
                           "efa_installer_version": "1.51.0"}
    assert "WARN" not in result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_a_pcs_node_records_the_agents_bare_version(name, tmp_path, tools):
    node(tmp_path, "pcs", "efa")
    result, item = upload(name, tmp_path, tools)
    assert stack(item) == {"cluster_platform": "PCS", "pc_version": "1.4.2", "efa_installer_version": "1.51.0"}
    assert "WARN" not in result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_a_version_read_in_another_form_is_left_out_silently(name, tmp_path, tools):
    node(tmp_path, pcs="AGENT_VERSION='latest'\n", efa="# EFA installer version: <unknown>\n")
    result, item = upload(name, tmp_path, tools)
    assert stack(item) == {"cluster_platform": "PCS"}
    assert "WARN" not in result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_the_values_the_job_gives_win_over_the_nodes(name, tmp_path, tools):
    node(tmp_path, "parallelcluster", efa="# EFA installer version: 1.47.0\n")
    given = {"CLUSTER_PLATFORM": "PCS", "PC_VERSION": "1.4.2", "EFA_INSTALLER_VERSION": "1.51.0"}
    result, item = upload(name, tmp_path, tools, env=given)
    assert stack(item) == {"cluster_platform": "PCS", "pc_version": "1.4.2", "efa_installer_version": "1.51.0"}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("field,variable,value,what", [
    ("cluster_platform", "CLUSTER_PLATFORM", "Parallel Cluster", "a platform name"),
    ("pc_version", "PC_VERSION", "v3.16.3", "a version"),
    ("efa_installer_version", "EFA_INSTALLER_VERSION", "1.51.0 (amzn)", "a version")],
    ids=["cluster_platform", "pc_version", "efa_installer_version"])
def test_a_value_given_in_another_form_is_left_out_with_a_warn(name, field, variable, value, what, tmp_path, tools):
    node(tmp_path, "parallelcluster", "efa")
    result, item = upload(name, tmp_path, tools, env={variable: value})
    assert field not in item
    assert f"WARN: {field}: '{value}' is not {what}; left out.\n" in result.stderr
    assert len(stack(item)) == 2


@pytest.mark.parametrize("name", NAMES)
def test_a_node_with_none_records_none(name, tmp_path, tools):
    result, item = upload(name, tmp_path, tools)
    assert stack(item) == {}
    assert "WARN" not in result.stderr


@pytest.mark.parametrize("system,release", [("Linux", "6.12.0-1.synthetic.x86_64"), ("FreeBSD", "")],
                         ids=["linux", "not-linux"])
def test_fluent_records_the_kernel_release_on_linux(system, release, tmp_path, tools):
    stubs = rh.Stubs(tmp_path)
    stubs.tool("uname", f'case "$1" in -s) echo {system} ;; -r) echo 6.12.0-1.synthetic.x86_64 ;;\n'
                        f'*) echo "{system} synthetic-host 6.12.0-1.synthetic.x86_64 #1 SMP x86_64" ;; esac\n')
    result, item = upload("fluent", tmp_path, tools, stubs=stubs)
    assert item["kernel_version"] == release


@pytest.mark.parametrize("app", ["Gromacs", "LAMMPS"])
def test_the_readme_says_what_each_stack_field_holds(app):
    lines = (rh.REPO / "apps" / app / "dynamodb" / "README.md").read_text().splitlines()
    assert [line for line in lines if line.startswith(tuple(f"| `{field}` |" for field in FIELDS))] == README_ROWS
    start = lines.index(README_ROWS[0])
    assert lines[start:start + len(README_ROWS)] == README_ROWS


def test_efa_version_stays_the_providers_version(tmp_path, tools):
    node(tmp_path, "efa")
    result, item = upload("gromacs", tmp_path, tools)
    assert item["efa_version"] == "201.0"
