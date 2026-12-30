"""Each recorder records the software stack the run used: the cluster software and its version (ParallelCluster, or
the AWS PCS agent), the EFA installer's version, the kernel release and the CUDA toolkit's version.

A record named the OS, libfabric's version and the EFA provider's version only, so two runs on two software stacks
could not be told apart. Each application's dynamodb/record-benchmark.sh now stores cluster_platform, pc_version,
efa_installer_version, kernel and cuda_version: the values given in the environment (CLUSTER_PLATFORM, PC_VERSION,
EFA_INSTALLER_VERSION, KERNEL, CUDA_VERSION), else read on the node:
* /opt/parallelcluster/.bootstrapped gives ParallelCluster and its version; else /opt/aws/pcs/version gives PCS and
  the agent's version (its AGENT_VERSION line). Set the platform or its version, and the node is read for neither;
* /opt/amazon/efa_installed_packages gives the EFA installer's version (the efa: entry of libraries stays the EFA
  provider's, from fi_info);
* uname -r gives the kernel release, on Linux only;
* nvcc --version gives the CUDA toolkit's release, when nvcc is on the PATH.

A given value of another form is left out with a WARN, and the node is not read for it; a node read of another form
gives nothing, with no message. A --char (or --metric) of one of these names wins. The node's files are read under
RECORDER_SYSROOT, which these tests point at a directory of their own.

These tests run all twelve recorders with the stubs of tests/recorder_harness.py, and stub uname, nvcc and fi_info.
Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_stack.py -q
"""

from __future__ import annotations

import json
import shutil

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

FIELDS = ("cluster_platform", "pc_version", "efa_installer_version", "kernel", "cuda_version")
PC_FILE = "aws-parallelcluster-cookbook-9.8.7\n"
EFA_FILE = "# EFA installer version: 9.9.1\n# Debug packages installed: no\n# Packages installed:\nsynthetic-pkg\n"
KERNEL = "6.99.1-100.200.synthetic.x86_64"
NVCC_OUTPUT = ("nvcc: NVIDIA (R) Cuda compiler driver\n"
               "Copyright (c) 2005-2099 NVIDIA Corporation\n"
               "Cuda compilation tools, release 99.1, V99.1.123\n"
               "Build cuda_99.1.r99.1/compiler.00000000_0\n")
NODE = {"cluster_platform": "ParallelCluster", "pc_version": "9.8.7", "efa_installer_version": "9.9.1",
        "kernel": KERNEL, "cuda_version": "99.1"}
GIVEN = {"CLUSTER_PLATFORM": "PCS", "PC_VERSION": "8.1.0", "EFA_INSTALLER_VERSION": "8.2.0",
         "KERNEL": "5.98.0-synthetic", "CUDA_VERSION": "98.4.1"}


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def sysroot(work, pc: str | None = PC_FILE, pcs: str | None = None, efa: str | None = EFA_FILE):
    """A directory standing for the node's root: the files the recorder reads under RECORDER_SYSROOT."""
    root = work / "sysroot"
    files = {"opt/parallelcluster/.bootstrapped": pc, "opt/aws/pcs/version": pcs,
             "opt/amazon/efa_installed_packages": efa}
    for name, text in files.items():
        if text is not None:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)
    root.mkdir(parents=True, exist_ok=True)
    return root


def stubs_for(work, system: str = "Linux", nvcc: str | None = NVCC_OUTPUT, provider: str | None = None):
    """Stubs: uname (system name, then the synthetic kernel release), nvcc and, when given, fi_info; each logs its
    arguments to <work>/stub-state/<name>.log."""
    stubs = rh.Stubs(work)
    real_uname = shutil.which("uname")
    log = stubs.state
    stubs.tool("uname", f'echo "$*" >> "{log}/uname.log"\n'
                        f'case "$1" in -s) echo "{system}";; -r) echo "{KERNEL}";; *) exec "{real_uname}" "$@";; esac\n')
    if nvcc is not None:
        (log / "nvcc.out").write_text(nvcc)
        stubs.tool("nvcc", f'echo "$*" >> "{log}/nvcc.log"\ncat "{log}/nvcc.out"\n')
    if provider is not None:
        stubs.tool("fi_info", f'case "$*" in\n'
                              f'  --version) printf "fi_info: 9.1.0\\nlibfabric: 9.1.0\\nlibfabric api: 9.1\\n";;\n'
                              f'  *) printf "provider: efa\\n    fabric: efa\\n    version: {provider}\\n";;\n'
                              f'esac\n')
    return stubs


def logged(stubs, name: str) -> list[str]:
    log = stubs.state / f"{name}.log"
    return log.read_text().splitlines() if log.exists() else []


def record(app, work, tools, *args, root=None, stubs=None, env: dict | None = None):
    """Record the synthetic run with --no-put; the saved JSON as plain values, and the result."""
    root = root if root is not None else sysroot(work)
    stubs = stubs if stubs is not None else stubs_for(work)
    result = rh.run_recorder(app, work, tools, "--no-put", *args, stubs=stubs,
                             env={"RECORDER_SYSROOT": str(root), **(env or {})})
    assert result.returncode == 0, result.stderr
    (saved,) = result.saved()
    text = saved.read_text()
    for field in FIELDS:
        assert text.count(f'"{field}"') <= 1, text
    return rh.plain(json.loads(text)), result


@pytest.mark.parametrize("app", rh.APPS)
def test_a_parallelcluster_node_gives_the_five_fields(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools)
    assert {field: item.get(field) for field in FIELDS} == NODE, item
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("line", ["AGENT_VERSION='9.6.5'", "AGENT_VERSION=9.6.5", 'export AGENT_VERSION="9.6.5"'])
@pytest.mark.parametrize("app", rh.APPS)
def test_an_aws_pcs_node_gives_the_agents_version(app, line, tmp_path, tools):
    root = sysroot(tmp_path, pc=None, pcs=f"AGENT_NAME='synthetic'\n{line}\n")
    item, _ = record(app, tmp_path, tools, root=root)
    assert (item.get("cluster_platform"), item.get("pc_version")) == ("PCS", "9.6.5"), item


@pytest.mark.parametrize("app", rh.APPS)
def test_parallelcluster_wins_when_both_files_are_there(app, tmp_path, tools):
    root = sysroot(tmp_path, pcs="AGENT_VERSION='9.6.5'\n")
    item, _ = record(app, tmp_path, tools, root=root)
    assert (item.get("cluster_platform"), item.get("pc_version")) == ("ParallelCluster", "9.8.7"), item


@pytest.mark.parametrize("app", rh.APPS)
def test_given_values_win_and_the_node_is_not_read_for_them(app, tmp_path, tools):
    stubs = stubs_for(tmp_path)
    item, result = record(app, tmp_path, tools, stubs=stubs, env=GIVEN)
    assert {field: item.get(field) for field in FIELDS} == {
        "cluster_platform": "PCS", "pc_version": "8.1.0", "efa_installer_version": "8.2.0",
        "kernel": "5.98.0-synthetic", "cuda_version": "98.4.1"}, item
    assert logged(stubs, "nvcc") == [], "nvcc was run"
    assert "-r" not in logged(stubs, "uname"), logged(stubs, "uname")
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("given", [{"CLUSTER_PLATFORM": "SyntheticCluster"}, {"PC_VERSION": "7.0.1"}])
@pytest.mark.parametrize("app", rh.APPS)
def test_the_platform_and_its_version_go_together(app, given, tmp_path, tools):
    """Set either, and the node's files give neither: the version read is the node's, not the given platform's."""
    item, _ = record(app, tmp_path, tools, env=given)
    expected = {"cluster_platform": given.get("CLUSTER_PLATFORM"), "pc_version": given.get("PC_VERSION")}
    assert {key: item.get(key) for key in expected} == expected, item
    assert item.get("efa_installer_version") == "9.9.1", item


@pytest.mark.parametrize("variable, field, value, what", [
    ("CLUSTER_PLATFORM", "cluster_platform", "Parallel Cluster", "a platform name"),
    ("PC_VERSION", "pc_version", "v3.16", "a version"),
    ("EFA_INSTALLER_VERSION", "efa_installer_version", "1.2;x", "a version"),
    ("KERNEL", "kernel", "6.1;x", "a kernel release"),
    ("CUDA_VERSION", "cuda_version", "unknown", "a version"),
])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_given_value_of_another_form_is_left_out_with_a_warn(app, variable, field, value, what, tmp_path, tools):
    """The bad value is left out, and the node's value does not stand in for it."""
    stubs = stubs_for(tmp_path)
    item, result = record(app, tmp_path, tools, stubs=stubs, env={variable: value})
    assert field not in item, item
    assert f"WARN: {field}: '{value}' is not {what}; left out." in result.stderr, result.stderr
    if field in ("cluster_platform", "pc_version"):
        assert "cluster_platform" not in item and "pc_version" not in item, item
    if field == "kernel":
        assert "-r" not in logged(stubs, "uname"), logged(stubs, "uname")
    if field == "cuda_version":
        assert logged(stubs, "nvcc") == [], "nvcc was run"


@pytest.mark.parametrize("app", rh.APPS)
def test_a_file_that_holds_no_version_gives_only_the_platform(app, tmp_path, tools):
    root = sysroot(tmp_path, pc="synthetic contents with no version\n", efa="# no installer line here\n")
    item, result = record(app, tmp_path, tools, root=root)
    assert item.get("cluster_platform") == "ParallelCluster", item
    assert "pc_version" not in item and "efa_installer_version" not in item, item
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_node_with_none_of_it_gives_no_field_and_no_message(app, tmp_path, tools):
    """Guard: no cluster files, no EFA installer, a system that is not Linux, no nvcc: no field and no message."""
    root = sysroot(tmp_path, pc=None, pcs=None, efa=None)
    item, result = record(app, tmp_path, tools, root=root, stubs=stubs_for(tmp_path, system="Darwin", nvcc=None))
    assert not set(FIELDS) & set(item), item
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_an_nvcc_that_prints_no_release_gives_no_cuda_version(app, tmp_path, tools):
    """Guard: only a release number counts, with no message."""
    stubs = stubs_for(tmp_path, nvcc="nvcc: NVIDIA (R) Cuda compiler driver\nno version here\n")
    item, result = record(app, tmp_path, tools, stubs=stubs)
    assert "cuda_version" not in item, item
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_char_of_one_of_these_names_wins(app, tmp_path, tools):
    """Guard: --char kernel=x and --char cuda_version=13.0 give one key each, the caller's."""
    item, _ = record(app, tmp_path, tools, "--char", "kernel=x", "--char", "cuda_version=13.0")
    assert (item.get("kernel"), item.get("cuda_version")) == ("x", "13.0"), item


@pytest.mark.parametrize("app", rh.APPS)
def test_the_efa_entry_of_libraries_stays_the_providers_version(app, tmp_path, tools):
    """Guard: the EFA installer's file does not change the efa: entry, which fi_info gives."""
    item, _ = record(app, tmp_path, tools, stubs=stubs_for(tmp_path, provider="9.0.4"))
    assert "efa:9.0.4" in item["libraries"], item["libraries"]
    assert not any(entry.startswith("efa:9.9.1") for entry in item["libraries"]), item["libraries"]


@pytest.mark.parametrize("app", rh.APPS)
def test_help_names_the_variables(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines)
                if line == "  Software stack (read on the node, unless set in the environment):"]
    block = lines[start:lines.index("  Behavior:")]
    for name in ("CLUSTER_PLATFORM", "PC_VERSION", "EFA_INSTALLER_VERSION", "KERNEL", "CUDA_VERSION",
                 "RECORDER_SYSROOT"):
        assert any(line.startswith(f"    {name} ") for line in block), (name, block)
    text = " ".join(line.strip() for line in block)
    assert "A value set in another form is left out, with a WARN, and the node is not read for it." in text, text
