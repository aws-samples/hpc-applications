"""How the two OpenRadioss builds load Open MPI: by the series' module name, with no version.

These tests pin, for apps/OpenRadioss/x86/build_openradioss_x86.sbatch and Arm/build_openradioss_arm.sbatch:
- every Open MPI module the scripts load, and every OMPI_MODULE they set, is `openmpi` or `openmpi5`, with no version;
- each build runs to its end on a stub node with the Open MPI versions the scripts named until now, and on one with
  other releases of both series: it loads `openmpi` or `openmpi5`, prints `Open MPI module: <the node's module>`, and
  writes an env script that loads the same name, with no version, and names the loaded version in its header;
- a node without the module stops the build at the load, and a module command that loads nothing stops it with an
  error that names the module; in both cases before the source is cloned or anything is built.

They run each script under bash with the stub module command of tests/openmpi_module_stub.py and stubs of sudo, git,
gcc, gfortran, cmake and file. The stub git clones a synthetic OpenRadioss tree whose starter and engine
build_script.sh make stub binaries under exec/. The scripts run from a temporary directory, with a clean environment
and a PATH that holds no other compiler, MPI, git or module command. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_openmpi_module_openradioss.py -q
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import openmpi_module_stub as ms

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "apps" / "OpenRadioss"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

TAG = "latest-20260319"
REPO_URL = "https://git.example.com/synthetic/OpenRadioss.git"
SCRIPTS = ("x86/build_openradioss_x86.sbatch", "Arm/build_openradioss_arm.sbatch")

# Host commands the builds must not find: the stubs stand in for some of them, and they run none of the others.
HIDDEN = frozenset({"sudo", "dnf", "git", "git-lfs", "cmake", "gcc", "g++", "gfortran", "cc", "file", "module",
                    "mpirun", "mpiexec", "mpicc", "mpicxx", "mpifort", "srun", "sbatch", "curl", "aws"})

SUDO = "#!/bin/bash\nexit 0\n"
# git: a clone copies the synthetic tree (STUB_TREE) to the clone's directory, its last argument, and makes its .git
# directory; every call is logged to STUB_GIT_LOG, and any other call does nothing.
GIT = r"""#!/bin/bash
printf '%s\n' "$*" >> "${STUB_GIT_LOG}"
if [ "${1:-}" = clone ]; then
    cp -a "${STUB_TREE}" "${!#}"
    mkdir -p "${!#}/.git"
fi
exit 0
"""
COMPILER = '#!/bin/bash\nif [ "${1:-}" = --version ]; then echo "$(basename "$0") (GCC) 11.5.0 stub"; fi\nexit 0\n'
CMAKE = '#!/bin/bash\nif [ "${1:-}" = --version ]; then echo "cmake version 3.22.2 stub"; fi\nexit 0\n'
FILE = '#!/bin/bash\necho "$1: stub executable"\n'
STUBS = {"sudo": SUDO, "git": GIT, "gcc": COMPILER, "gfortran": COMPILER, "cmake": CMAKE, "file": FILE}
# The synthetic tree's starter/ and engine/ build_script.sh: each logs its arguments to STUB_BUILD_LOG and makes
# ../exec/<its directory>_<-arch value>[_<-mpi value>], an executable, as OpenRadioss's build scripts name their
# binaries (starter_linux64_gf, engine_linux64_gf_ompi).
BUILD_SCRIPT = r"""#!/bin/bash
printf '%s | %s\n' "$(basename "$(pwd)")" "$*" >> "${STUB_BUILD_LOG}"
arch="" mpi=""
for arg in "$@"; do
    case "${arg}" in -arch=*) arch="${arg#-arch=}" ;; -mpi=*) mpi="_${arg#-mpi=}" ;; esac
done
mkdir -p ../exec
printf '#!/bin/bash\necho stub\n' > "../exec/$(basename "$(pwd)")_${arch}${mpi}"
chmod +x "../exec/$(basename "$(pwd)")_${arch}${mpi}"
exit 0
"""
# A module command that loads nothing: an executable on PATH, used when the stub function is not given.
INERT_MODULE = "#!/bin/bash\nexit 0\n"


@dataclass(frozen=True)
class Case:
    """One build: its script, the Open MPI series it loads, its env script (under BASE_DIR), the part of its header
    that names the loaded version, and its settings."""
    name: str
    script: str
    series: str
    env_script: str
    header: str
    env: dict[str, str] = field(default_factory=dict)


CASES = (
    Case("x86", "x86/build_openradioss_x86.sbatch", "openmpi", f"x86_64/openradioss-{TAG}-env.sh",
         "(GCC + OpenMPI {version}, hpc8a)"),
    Case("arm-graviton3-ompi4", "Arm/build_openradioss_arm.sbatch", "openmpi",
         f"aarch64-graviton3/openradioss-{TAG}-env.sh", "(GCC + OpenMPI {version}, neoverse-v1)",
         {"TARGET": "graviton3"}),
    Case("arm-graviton4-ompi5", "Arm/build_openradioss_arm.sbatch", "openmpi5",
         f"aarch64-graviton4-ompi5/openradioss-{TAG}-ompi5-env.sh", "(GCC + OpenMPI {version}, neoverse-v2)",
         {"TARGET": "graviton4", "OMPI_VERSION": "5"}),
)
# One case for each script, for the checks that need only one.
ONE_PER_SCRIPT = (CASES[0], CASES[2])


@dataclass
class Run:
    proc: subprocess.CompletedProcess
    stub: ms.ModuleStub
    base: Path
    git_log: Path
    build_log: Path

    @property
    def output(self) -> str:
        return self.proc.stdout + self.proc.stderr

    def lines(self, prefix: str) -> list[str]:
        return [line for line in self.proc.stdout.splitlines() if line.startswith(prefix)]

    def cloned(self) -> bool:
        text = self.git_log.read_text() if self.git_log.exists() else ""
        return any(line.startswith("clone ") for line in text.splitlines())

    def built(self) -> bool:
        """Whether a starter or engine build_script.sh ran."""
        return self.build_log.exists() and self.build_log.read_text() != ""


@pytest.fixture(scope="session")
def host_tools(tmp_path_factory) -> Path:
    """A directory of links to the host's commands, without the HIDDEN ones."""
    return ms.host_tools(tmp_path_factory.mktemp("host-tools"), HIDDEN)


def synthetic_tree(directory: Path) -> Path:
    """The tree the stub git clones: starter/ and engine/ with their build_script.sh, hm_cfg_files/ and extlib/."""
    for part in ("starter", "engine"):
        ms.write_stubs(directory / part, {"build_script.sh": BUILD_SCRIPT})
    (directory / "hm_cfg_files").mkdir(parents=True)
    (directory / "hm_cfg_files" / "synthetic.cfg").write_text("synthetic\n")
    (directory / "extlib").mkdir()
    return directory


def run_build(work: Path, tools: Path, case: Case, names, stub_module: bool = True) -> Run:
    """Run the case's build in `work`/submit with BASE_DIR `work`/base, on a stub node with the modules `names`.
    With `stub_module` False, the stub function is not given, and an executable module command that loads nothing is
    on PATH instead."""
    stubs, submit, base, tmp = (work / d for d in ("stubs", "submit", "base", "tmp"))
    for d in (submit, base, tmp):
        d.mkdir(parents=True, exist_ok=True)
    ms.write_stubs(stubs, STUBS if stub_module else {**STUBS, "module": INERT_MODULE})
    stub = ms.module_stub(work / "module", names)
    tree = synthetic_tree(work / "tree")
    env = {"PATH": f"{stubs}{os.pathsep}{tools}", "HOME": str(work), "LC_ALL": "POSIX", "TMPDIR": str(tmp),
           "BASE_DIR": str(base), "COMPILE_CORES": "2", "OPENRADIOSS_REPO": REPO_URL, "STUB_TREE": str(tree),
           "STUB_GIT_LOG": str(work / "git.log"), "STUB_BUILD_LOG": str(work / "build.log"), **case.env}
    if case.series in {ms.series_of(n) for n in names}:
        # The x86 build reads Open MPI's wrappers from OPENMPI_ROOT: the stub install of the node's module.
        env["OPENMPI_ROOT"] = str(stub.mpi_root(case.series))
    if stub_module:
        env.update(stub.env)
    proc = subprocess.run([BASH, str(APP / case.script)], cwd=submit, env=env, capture_output=True, text=True,
                          errors="replace", timeout=120)
    return Run(proc, stub, base, work / "git.log", work / "build.log")


@pytest.mark.parametrize("script", SCRIPTS)
def test_every_open_mpi_module_the_script_names_is_a_series_without_a_version(script):
    names = ms.open_mpi_module_names((APP / script).read_text())
    assert names, f"{script} names no Open MPI module"
    assert {name for _, name in names} <= set(ms.SERIES), names


@pytest.mark.parametrize("node", sorted(ms.NODES))
@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_each_build_loads_the_series_and_names_the_nodes_module(case, node, tmp_path, host_tools):
    run = run_build(tmp_path, host_tools, case, ms.NODES[node])
    assert run.proc.returncode == 0, run.output
    loaded = run.stub.name(case.series)
    assert run.lines("Open MPI module:") == [f"Open MPI module: {loaded}"], run.output
    assert run.stub.calls() == [f"load {case.series}", "load libfabric-aws"]
    assert run.cloned() and run.built(), run.output
    env_text = (run.base / case.env_script).read_text()
    assert [name for _, name in ms.open_mpi_module_names(env_text)] == [case.series], env_text
    assert case.header.format(version=ms.version_of(loaded)) in env_text, env_text


@pytest.mark.parametrize("case", ONE_PER_SCRIPT, ids=lambda c: c.name)
def test_a_node_without_the_module_stops_the_build_at_the_load(case, tmp_path, host_tools):
    run = run_build(tmp_path, host_tools, case, ("libfabric-aws",))
    assert run.proc.returncode != 0, run.output
    assert f"ERROR: Unable to locate a modulefile for '{case.series}'" in run.proc.stdout.splitlines()
    assert run.lines("Open MPI module:") == []
    assert not run.cloned() and not run.built() and not (run.base / case.env_script).exists()


@pytest.mark.parametrize("case", ONE_PER_SCRIPT, ids=lambda c: c.name)
def test_a_module_command_that_loads_nothing_stops_the_build_with_an_error_naming_the_module(case, tmp_path,
                                                                                              host_tools):
    run = run_build(tmp_path, host_tools, case, ms.OTHER_NAMES, stub_module=False)
    assert run.proc.returncode == 1, run.output
    assert run.lines("ERROR: no ") == [f"ERROR: no {case.series} module is loaded (module load {case.series})"]
    assert run.lines("Open MPI module:") == []
    assert not run.cloned() and not run.built() and not (run.base / case.env_script).exists()
