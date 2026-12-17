"""How the HPL launcher and the Fluent GPU launcher load Open MPI: by the series' module name, with no version.

These tests pin, for Utils/HPL/hpl.sbatch and apps/Fluent/gpu/Fluent-GPU.OMPI.sbatch:
- every Open MPI module the launchers load is `openmpi` or `openmpi5`, with no version;
- on two stub nodes, each with its own release of both series, each launcher loads the series (hpl.sbatch `openmpi`,
  or `openmpi5` with HPL_MPI=openmpi5; the Fluent GPU launcher `openmpi`), prints `Open MPI module: <the node's
  module>`, and starts its run with that release: hpl.sbatch runs the node's mpirun, and the Fluent GPU launcher starts
  Fluent with OPENMPI_ROOT at the node's Open MPI;
- on a node without the module, and with a module command that loads nothing, each launcher prints `Open MPI module:
  none loaded` and goes on to its run: neither stops at the module.

hpl.sbatch names its binaries, libraries and run directory under /fsx, so these tests run a copy of it that names a
temporary directory instead and differs from it in those paths alone (checked here). The Fluent GPU launcher takes its
install root (BASE_DIR) and its journal, case and data files as settings, so it runs as it is. Each runs under bash with
the stub module command of tests/openmpi_module_stub.py and stubs of curl (the instance metadata), sudo, mpirun,
scontrol and Fluent, from a temporary directory, with a clean environment and a PATH that holds no other MPI, Slurm,
AWS or module command: sudo runs none of the commands it is given, and mpirun and Fluent run nothing. Every value is
synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_openmpi_module_launchers.py -q
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

import openmpi_module_stub as ms

REPO = Path(__file__).resolve().parents[1]
HPL = REPO / "Utils" / "HPL" / "hpl.sbatch"
FLUENT_GPU = REPO / "apps" / "Fluent" / "gpu" / "Fluent-GPU.OMPI.sbatch"
LAUNCHERS = {"hpl": HPL, "fluent-gpu": FLUENT_GPU}
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")
# The Fluent GPU launcher finds its Open MPI install with `which mpirun`.
needs_which = pytest.mark.skipif(shutil.which("which") is None, reason="needs which")

# How many times hpl.sbatch names /fsx/: its three binaries, its two library directories and its run directory.
HPL_FSX_PATHS = 6
# Each HPL_MPI value hpl.sbatch loads Open MPI for, and the binary it runs, under /fsx/.
HPL_BINARIES = {"openmpi": "HPL-OpenMPI/bin/Linux_AMD_OpenMPI/xhpl",
                "openmpi5": "HPL-OpenMPI5/bin/Linux_AMD_OpenMPI5/xhpl"}

# Host commands the launchers must not find: the stubs stand in for some of them, and they run none of the others.
HIDDEN = frozenset({"aws", "curl", "module", "mpirun", "mpiexec", "srun", "sbatch", "scontrol", "squeue", "sinfo",
                    "sudo", "loginctl", "fluent", "nvidia-smi"})

# curl: the instance metadata's token, and STUB_TYPE as the instance type; any other request is refused.
CURL = r"""#!/bin/bash
case "$*" in
    *169.254.169.254/latest/api/token*) printf '%s' stub-token ;;
    *169.254.169.254/latest/meta-data/instance-type*) printf '%s' "${STUB_TYPE}" ;;
    *) echo "curl stub: refusing $*" >&2; exit 7 ;;
esac
"""
# sudo logs the command it is given, and runs none.
SUDO = "#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"${STATE}/sudo.log\"\ncat > /dev/null\nexit 0\n"
# mpirun logs the path it ran from, and runs nothing. hpl.sbatch's PATH holds this stub; a node's Open MPI module puts
# its own install's mpirun, the same stub, before it.
MPIRUN = "#!/bin/bash\nprintf '%s\\n' \"$0\" >> \"${STATE}/mpirun.log\"\nexit 0\n"
# scontrol: `scontrol show nodes <list>` gives one node, node1, with its NodeHostName.
SCONTROL = ("#!/bin/bash\necho 'NodeName=node1 Arch=x86_64 CoresPerSocket=1'\n"
            "echo '   NodeAddr=node1 NodeHostName=node1 Version=25.11.4'\nexit 0\n")
# Fluent logs its arguments and the OPENMPI_ROOT it was started with, and runs nothing.
FLUENT = ("#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"${STATE}/fluent.args\"\n"
          "printf '%s\\n' \"${OPENMPI_ROOT:-}\" >> \"${STATE}/fluent.openmpi-root\"\nexit 0\n")
# A module command that loads nothing: an executable on PATH, used when the stub function is not given.
INERT_MODULE = "#!/bin/bash\nexit 0\n"

# Two ways a launcher finds no Open MPI module: a node that has none (the stub module command answers that it cannot
# locate the module), and a module command that loads nothing. Each: the node's modules, and whether the stub module
# command is given.
NO_MODULE = {"a node without the module": (("libfabric-aws",), True),
             "a module command that loads nothing": (ms.OTHER_NAMES, False)}


@dataclass
class Run:
    proc: subprocess.CompletedProcess
    stub: ms.ModuleStub
    state: Path

    @property
    def output(self) -> str:
        return self.proc.stdout + self.proc.stderr

    def lines(self, prefix: str) -> list[str]:
        return [line for line in self.proc.stdout.splitlines() if line.startswith(prefix)]

    def log(self, name: str) -> list[str]:
        """The lines a stub logged to the file `name`, or none."""
        path = self.state / name
        return path.read_text().splitlines() if path.exists() else []


@pytest.fixture(scope="session")
def host_tools(tmp_path_factory) -> Path:
    """A directory of links to the host's commands, without the HIDDEN ones."""
    return ms.host_tools(tmp_path_factory.mktemp("host-tools"), HIDDEN)


def prepare(work: Path, names, stub_module: bool, stubs: dict[str, str]) -> tuple[ms.ModuleStub, dict[str, str]]:
    """Write the launcher's stubs and the stub node with the modules `names` under `work`; the node's Open MPI
    installs get the logging mpirun. With `stub_module` False, the stub function is not given, and an executable
    module command that loads nothing is on PATH instead. Returns the stub and the variables the launcher's
    environment starts with."""
    state = work / "state"
    state.mkdir(parents=True)
    ms.write_stubs(work / "stubs", stubs if stub_module else {**stubs, "module": INERT_MODULE})
    stub = ms.module_stub(work / "module", names)
    for name in stub.names:
        if ms.series_of(name) in ms.SERIES and ms.version_of(name):
            ms.write_stubs(stub.mpi_root(ms.series_of(name)) / "bin", {"mpirun": MPIRUN})
    env = {"HOME": str(work), "LC_ALL": "C", "STATE": str(state)}
    if stub_module:
        env.update(stub.env)
    return stub, env


def hpl_copy(work: Path) -> Path:
    """hpl.sbatch, with /fsx/ moved under `work`: the copy differs from the launcher in those paths alone."""
    text = HPL.read_text()
    assert text.count("/fsx/") == HPL_FSX_PATHS, "hpl.sbatch names /fsx/ in other places than these tests know"
    copy = work / HPL.name
    copy.write_text(text.replace("/fsx/", f"{work}/fsx/"))
    assert copy.read_text().replace(f"{work}/fsx/", "/fsx/") == text
    return copy


def run_hpl(work: Path, tools: Path, hpl_mpi: str, names, stub_module: bool = True) -> Run:
    """Run a copy of hpl.sbatch with HPL_MPI=`hpl_mpi`, from `work`, as a 2-node job of 384 ranks on hpc8a.96xlarge,
    on a stub node with the modules `names`."""
    stub, env = prepare(work, names, stub_module, {"curl": CURL, "sudo": SUDO, "mpirun": MPIRUN})
    for binary in HPL_BINARIES.values():
        ms.write_stubs((work / "fsx" / binary).parent, {Path(binary).name: "#!/bin/bash\nexit 0\n"})
    env.update({"PATH": f"{work / 'stubs'}{os.pathsep}{tools}", "STUB_TYPE": "hpc8a.96xlarge", "HPL_MPI": hpl_mpi,
                "SLURM_JOB_ID": "4242", "SLURM_JOB_NAME": HPL.name, "SLURM_JOB_NUM_NODES": "2",
                "SLURM_NPROCS": "384"})
    proc = subprocess.run([BASH, str(hpl_copy(work))], cwd=work, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, errors="replace", timeout=120)
    return Run(proc, stub, work / "state")


def run_fluent_gpu(work: Path, tools: Path, names, stub_module: bool = True) -> Run:
    """Run the Fluent GPU launcher from `work`/submit as a 1-node job of 8 ranks on g5.48xlarge, with version v261,
    BASE_DIR `work`/base and a synthetic journal, case and data file, on a stub node with the modules `names`."""
    stub, env = prepare(work, names, stub_module, {"curl": CURL, "scontrol": SCONTROL})
    base, case, submit = work / "base", work / "case", work / "submit"
    ms.write_stubs(base / "ansys_inc" / "v261" / "fluent" / "bin", {"fluent": FLUENT})
    for d in (case, submit):
        d.mkdir()
    files = {"run.jou": "; synthetic journal\n", "model.cas.gz": "synthetic case\n", "model.dat.gz": "synthetic data\n"}
    for name, text in files.items():
        (case / name).write_text(text)
    env.update({"PATH": f"{work / 'stubs'}{os.pathsep}{tools}", "STUB_TYPE": "g5.48xlarge", "BASE_DIR": str(base),
                "SLURM_JOB_ID": "4242", "SLURM_JOBID": "4242", "SLURM_JOB_NAME": FLUENT_GPU.name,
                "SLURM_JOB_NUM_NODES": "1", "SLURM_NPROCS": "8", "SLURM_NODELIST": "node1",
                "SLURM_SUBMIT_DIR": str(submit)})
    proc = subprocess.run([BASH, str(FLUENT_GPU), "v261", *(str(case / name) for name in files)], cwd=submit,
                          env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                          timeout=120)
    return Run(proc, stub, work / "state")


@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_every_open_mpi_module_the_launcher_loads_is_a_series_without_a_version(launcher):
    names = ms.open_mpi_module_names(LAUNCHERS[launcher].read_text())
    assert names, f"{LAUNCHERS[launcher].name} loads no Open MPI module"
    assert {name for _, name in names} <= set(ms.SERIES), names


@pytest.mark.parametrize("node", sorted(ms.NODES))
@pytest.mark.parametrize("series", sorted(HPL_BINARIES))
def test_hpl_loads_the_series_names_the_nodes_module_and_runs_its_mpirun(series, node, tmp_path, host_tools):
    run = run_hpl(tmp_path, host_tools, series, ms.NODES[node])
    assert run.proc.returncode == 0, run.output
    assert run.stub.calls() == [f"load {series}", "load libfabric-aws"]
    assert run.lines("Open MPI module:") == [f"Open MPI module: {run.stub.name(series)}"], run.output
    assert run.log("mpirun.log") == [str(run.stub.mpi_root(series) / "bin" / "mpirun")], run.output
    assert f"==> HPL | MPI={series} | 2 x hpc8a.96xlarge" in run.proc.stdout.splitlines(), run.output


@pytest.mark.parametrize("case", NO_MODULE)
@pytest.mark.parametrize("series", sorted(HPL_BINARIES))
def test_hpl_with_no_open_mpi_module_says_so_and_goes_on(series, case, tmp_path, host_tools):
    names, stub_module = NO_MODULE[case]
    run = run_hpl(tmp_path, host_tools, series, names, stub_module)
    assert run.proc.returncode == 0, run.output
    assert run.lines("Open MPI module:") == ["Open MPI module: none loaded"], run.output
    if stub_module:
        assert f"ERROR: Unable to locate a modulefile for '{series}'" in run.proc.stderr.splitlines(), run.output
    assert run.log("mpirun.log") == [str(tmp_path / "stubs" / "mpirun")], run.output


@needs_which
@pytest.mark.parametrize("node", sorted(ms.NODES))
def test_the_fluent_gpu_launcher_loads_openmpi_names_the_nodes_module_and_starts_fluent_with_it(node, tmp_path,
                                                                                                host_tools):
    run = run_fluent_gpu(tmp_path, host_tools, ms.NODES[node])
    assert run.proc.returncode == 0, run.output
    assert run.stub.calls() == ["load openmpi", "load libfabric-aws"]
    assert run.lines("Open MPI module:") == [f"Open MPI module: {run.stub.name('openmpi')}"], run.output
    assert run.log("fluent.openmpi-root") == [str(run.stub.mpi_root("openmpi"))], run.output
    (args,) = run.log("fluent.args")
    assert "-mpi=openmpi" in args.split(), args


@needs_which
@pytest.mark.parametrize("case", NO_MODULE)
def test_the_fluent_gpu_launcher_with_no_open_mpi_module_says_so_and_goes_on(case, tmp_path, host_tools):
    names, stub_module = NO_MODULE[case]
    run = run_fluent_gpu(tmp_path, host_tools, names, stub_module)
    assert run.proc.returncode == 0, run.output
    assert run.lines("Open MPI module:") == ["Open MPI module: none loaded"], run.output
    if stub_module:
        assert "ERROR: Unable to locate a modulefile for 'openmpi'" in run.proc.stderr.splitlines(), run.output
    (args,) = run.log("fluent.args")
    assert "-mpi=openmpi" in args.split(), args
