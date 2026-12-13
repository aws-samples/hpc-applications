"""How the three GROMACS builds load Open MPI: by the series' module name, with no version.

These tests pin, for apps/Gromacs/x86/build_gromacs_x86.sbatch, Arm/build_gromacs_arm.sbatch and
GPU/build_gromacs_gpu.sbatch:
- every Open MPI module the scripts load, and every OMPI_MODULE they set, is `openmpi` or `openmpi5`, with no version;
- each build runs to its end on a stub node with the Open MPI versions the scripts named until now, and on one with
  other releases of both series: it loads `openmpi` or `openmpi5`, prints `Open MPI module: <the node's module>`, and
  writes a Library_MPI env script that loads the same name, with no version, and names the loaded version in its
  header, beside a Thread_MPI env script that loads no Open MPI;
- a node without the module stops the build at the load, and a module command that loads nothing stops it with an
  error that names the module; in both cases before anything is configured.

They run each script under bash with the stub module command of tests/openmpi_module_stub.py and stubs of sudo, git,
cmake, the compiler drivers and, for the GPU build, nvidia-smi and nvcc, from a temporary directory, with a clean
environment and a PATH that holds no other compiler, MPI, CUDA, git or module command. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_openmpi_module_gromacs.py -q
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
APP = REPO / "apps" / "Gromacs"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

SCRIPTS = ("x86/build_gromacs_x86.sbatch", "Arm/build_gromacs_arm.sbatch", "GPU/build_gromacs_gpu.sbatch")
# Host commands the builds must not find: the stubs stand in for some of them, and they run none of the others.
HIDDEN = frozenset({"sudo", "dnf", "git", "cmake", "gcc", "g++", "cc", "c++", "gfortran", "gcc14-gcc", "gcc14-g++",
                    "gcc14-gfortran", "gcc-14", "g++-14", "gfortran-14", "nvidia-smi", "nvcc", "ompi_info", "module",
                    "mpirun", "mpiexec", "mpicc", "mpicxx", "mpifort", "srun", "sbatch", "curl", "aws"})

SUDO = "#!/bin/bash\nexit 0\n"
# git clone makes the checkout's .git directory (its last argument is the directory); any other call does nothing.
GIT = '#!/bin/bash\nif [ "${1:-}" = clone ]; then mkdir -p "${!#}/.git"; fi\nexit 0\n'
# cmake: a configure records the install prefix and whether GROMACS is built with MPI, --install makes gmx or gmx_mpi
# under that prefix, and every call is logged to STUB_CMAKE_LOG.
CMAKE = r"""#!/bin/bash
printf '%s\n' "$*" >> "${STUB_CMAKE_LOG}"
case "${1:-}" in
    --version) echo "cmake version 3.28.3"; exit 0 ;;
    --build) exit 0 ;;
    --install)
        prefix="$(cat .stub-prefix)"; binary="$(cat .stub-binary)"
        mkdir -p "${prefix}/bin"
        printf '#!/bin/bash\necho "%s stub"\n' "${binary}" > "${prefix}/bin/${binary}"
        chmod +x "${prefix}/bin/${binary}"
        exit 0 ;;
esac
binary=gmx
for arg in "$@"; do
    case "${arg}" in
        -DCMAKE_INSTALL_PREFIX=*) printf '%s' "${arg#*=}" > .stub-prefix ;;
        -DGMX_MPI=ON) binary=gmx_mpi ;;
    esac
done
printf '%s' "${binary}" > .stub-binary
exit 0
"""
# A compiler driver that answers --version and compiles anything (the Arm build's SVE probe).
COMPILER = '#!/bin/bash\nif [ "${1:-}" = --version ]; then echo "$(basename "$0") (GCC) 11.5.0 stub"; fi\nexit 0\n'
NVIDIA_SMI = """#!/bin/bash
case "${1:-}" in
    --query-gpu=name) echo "NVIDIA L40S" ;;
    -L) echo "GPU 0: NVIDIA L40S (UUID: GPU-00000000-0000-0000-0000-000000000000)" ;;
esac
exit 0
"""
NVCC = """#!/bin/bash
if [ "${1:-}" = --version ]; then
    echo "nvcc: NVIDIA (R) Cuda compiler driver"
    echo "Cuda compilation tools, release 13.0, V13.0.48"
fi
exit 0
"""
STUBS = {"sudo": SUDO, "git": GIT, "cmake": CMAKE, "gcc": COMPILER, "g++": COMPILER, "gcc14-gcc": COMPILER,
         "gcc14-g++": COMPILER, "gcc14-gfortran": COMPILER, "nvidia-smi": NVIDIA_SMI, "nvcc": NVCC}
# A module command that loads nothing: an executable on PATH, used when the stub function is not given.
INERT_MODULE = "#!/bin/bash\nexit 0\n"


@dataclass(frozen=True)
class Case:
    """One build: its script, the Open MPI series it loads, its settings, where it installs (under BASE_DIR), its
    two env scripts, and the part of the Library_MPI env script's header that names the loaded version."""
    name: str
    script: str
    series: str
    install: str
    ompi_env: str
    tmpi_env: str
    header: str
    env: dict[str, str] = field(default_factory=dict)


CASES = (
    Case("x86", "x86/build_gromacs_x86.sbatch", "openmpi", "x86_64/v2024.4", "gromacs-v2024.4-ompi-env.sh",
         "gromacs-v2024.4-tmpi-env.sh", "(GCC + OpenMPI {version}, hpc8a)"),
    Case("arm-graviton3-ompi4", "Arm/build_gromacs_arm.sbatch", "openmpi", "aarch64-graviton3/v2024.4",
         "gromacs-v2024.4-ompi-env.sh", "gromacs-v2024.4-tmpi-env.sh",
         "(GCC + OpenMPI {version}, neoverse-v1, ARM_SVE)", {"TARGET": "graviton3", "OMPI_VERSION": "4"}),
    Case("arm-graviton4", "Arm/build_gromacs_arm.sbatch", "openmpi5", "aarch64-graviton4-ompi5/v2024.4",
         "gromacs-v2024.4-ompi5-env.sh", "gromacs-v2024.4-tmpi-env.sh",
         "(GCC + OpenMPI {version}, neoverse-v2, ARM_SVE)", {"TARGET": "graviton4"}),
    Case("gpu-ompi4", "GPU/build_gromacs_gpu.sbatch", "openmpi", "x86_64-cuda13-l40s/v2026.1",
         "gromacs-v2026.1-ompi-env.sh", "gromacs-v2026.1-tmpi-env.sh", "+ OpenMPI {version}, l40s sm_89,",
         {"GPU_TARGET": "l40s"}),
    Case("gpu-ompi5", "GPU/build_gromacs_gpu.sbatch", "openmpi5", "x86_64-cuda13-l40s/v2026.1",
         "gromacs-v2026.1-ompi5-env.sh", "gromacs-v2026.1-tmpi-env.sh", "+ OpenMPI {version}, l40s sm_89,",
         {"GPU_TARGET": "l40s", "OMPI_VERSION": "5"}),
)
# One case for each script, for the checks that need only one.
ONE_PER_SCRIPT = (CASES[0], CASES[2], CASES[3])


@dataclass
class Run:
    proc: subprocess.CompletedProcess
    stub: ms.ModuleStub
    install: Path
    cmake_log: Path

    @property
    def output(self) -> str:
        return self.proc.stdout + self.proc.stderr

    def lines(self, prefix: str) -> list[str]:
        return [line for line in self.proc.stdout.splitlines() if line.startswith(prefix)]

    def configured(self) -> bool:
        """Whether cmake configured a tree (a call that names the install prefix)."""
        text = self.cmake_log.read_text() if self.cmake_log.exists() else ""
        return "-DCMAKE_INSTALL_PREFIX=" in text


@pytest.fixture(scope="session")
def host_tools(tmp_path_factory) -> Path:
    """A directory of links to the host's commands, without the HIDDEN ones."""
    return ms.host_tools(tmp_path_factory.mktemp("host-tools"), HIDDEN)


def run_build(work: Path, tools: Path, case: Case, names, stub_module: bool = True) -> Run:
    """Run the case's build in `work`/submit with BASE_DIR `work`/base, on a stub node with the modules `names`.

    With `stub_module` False, the stub function is not given, and an executable module command that loads nothing is
    on PATH instead."""
    stubs, submit, base, tmp = (work / d for d in ("stubs", "submit", "base", "tmp"))
    for d in (submit, base, tmp):
        d.mkdir(parents=True, exist_ok=True)
    ms.write_stubs(stubs, STUBS if stub_module else {**STUBS, "module": INERT_MODULE})
    stub = ms.module_stub(work / "module", names)
    env = {"PATH": f"{stubs}{os.pathsep}{tools}", "HOME": str(work), "LC_ALL": "POSIX", "TMPDIR": str(tmp),
           "BASE_DIR": str(base), "COMPILE_CORES": "2", "STUB_CMAKE_LOG": str(work / "cmake.log"), **case.env}
    if stub_module:
        env.update(stub.env)
    proc = subprocess.run([BASH, str(APP / case.script)], cwd=submit, env=env, capture_output=True, text=True,
                          errors="replace", timeout=120)
    return Run(proc, stub, base / case.install, work / "cmake.log")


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
    ompi_env = (run.install / case.ompi_env).read_text()
    assert [name for _, name in ms.open_mpi_module_names(ompi_env)] == [case.series], ompi_env
    assert case.header.format(version=ms.version_of(loaded)) in ompi_env, ompi_env
    assert ms.open_mpi_module_names((run.install / case.tmpi_env).read_text()) == []


@pytest.mark.parametrize("case", ONE_PER_SCRIPT, ids=lambda c: c.name)
def test_a_node_without_the_module_stops_the_build_at_the_load(case, tmp_path, host_tools):
    run = run_build(tmp_path, host_tools, case, ("libfabric-aws",))
    assert run.proc.returncode != 0, run.output
    assert f"ERROR: Unable to locate a modulefile for '{case.series}'" in run.proc.stdout.splitlines()
    assert run.lines("Open MPI module:") == []
    assert not run.configured() and not (run.install / case.ompi_env).exists()


@pytest.mark.parametrize("case", ONE_PER_SCRIPT, ids=lambda c: c.name)
def test_a_module_command_that_loads_nothing_stops_the_build_with_an_error_naming_the_module(case, tmp_path,
                                                                                              host_tools):
    run = run_build(tmp_path, host_tools, case, ms.OTHER_NAMES, stub_module=False)
    assert run.proc.returncode == 1, run.output
    assert run.lines("ERROR: no ") == [f"ERROR: no {case.series} module is loaded (module load {case.series})"]
    assert run.lines("Open MPI module:") == []
    assert not run.configured() and not (run.install / case.ompi_env).exists()
