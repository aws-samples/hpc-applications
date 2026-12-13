"""The stub module command of tests/openmpi_module_stub.py, which the tests of the scripts that load Open MPI use.

Pins that the stub loads, by its full name, a module the node has, named exactly or by its series alone, and puts that
version's stub MPI commands first on PATH; that it answers a name the node does not have as Environment Modules does
(its message, status 1), still loading the call's other names, so that under `set -e` the script stops there; that
`module purge` and `module unload` take modules out of LOADEDMODULES; that it logs every call; and which Open MPI
module names open_mpi_module_names reads in a script's text. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_openmpi_module_stub.py -q
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

import openmpi_module_stub as ms

BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def run(tmp_path: Path, names, script: str) -> tuple[subprocess.CompletedProcess, ms.ModuleStub]:
    """Run `script` under bash with the stub of a node that has the modules `names`."""
    stub = ms.module_stub(tmp_path / "module", names)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "LC_ALL": "C", **stub.env}
    proc = subprocess.run([BASH, "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    return proc, stub


SHOW = 'echo "LOADEDMODULES=${LOADEDMODULES:-}"; mpirun --version; mpicc --showme:version; mpicxx --showme:version'


@pytest.mark.parametrize("series,name", [("openmpi", "openmpi/4.1.8"), ("openmpi5", "openmpi5/5.0.9")])
def test_a_series_name_loads_the_nodes_version_and_puts_its_mpi_commands_on_path(series, name, tmp_path):
    proc, stub = run(tmp_path, ms.OTHER_NAMES, f"module load {series} libfabric-aws && {SHOW}")
    version = ms.version_of(name)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.splitlines() == [f"LOADEDMODULES={name}:libfabric-aws", f"mpirun (Open MPI) {version}",
                                        f"mpicc: Open MPI {version} (Language: C)",
                                        f"mpicxx: Open MPI {version} (Language: C++)"]
    assert proc.stderr == ""
    assert stub.calls() == [f"load {series} libfabric-aws"]
    assert stub.name(series) == name and (stub.mpi_root(series) / "bin" / "mpirun").is_file()


def test_a_full_name_the_node_has_loads_and_openmpi_never_matches_openmpi5(tmp_path):
    proc, _ = run(tmp_path, ("openmpi5/5.0.9", "libfabric-aws"),
                  'module add openmpi5/5.0.9; echo "a=${LOADEDMODULES}"; '
                  'module load openmpi; echo "b=$? ${LOADEDMODULES}"')
    assert proc.stdout.splitlines() == ["a=openmpi5/5.0.9", "b=1 openmpi5/5.0.9"], proc.stdout + proc.stderr
    assert proc.stderr == "ERROR: Unable to locate a modulefile for 'openmpi'\n"


def test_a_name_the_node_does_not_have_gets_the_modules_message_and_the_others_still_load(tmp_path):
    proc, stub = run(tmp_path, ms.OTHER_NAMES,
                     'module load openmpi/4.1.7 libfabric-aws; echo "status=$? LOADEDMODULES=${LOADEDMODULES:-}"')
    assert proc.stdout == "status=1 LOADEDMODULES=libfabric-aws\n", proc.stdout + proc.stderr
    assert proc.stderr == "ERROR: Unable to locate a modulefile for 'openmpi/4.1.7'\n"
    assert stub.calls() == ["load openmpi/4.1.7 libfabric-aws"]


def test_under_set_e_a_name_the_node_does_not_have_stops_the_script(tmp_path):
    proc, _ = run(tmp_path, ms.NAMES_UNTIL_NOW, "set -euo pipefail; module load openmpi5/5.0.9; echo after")
    assert proc.returncode == 1 and proc.stdout == "", proc.stdout + proc.stderr
    assert proc.stderr == "ERROR: Unable to locate a modulefile for 'openmpi5/5.0.9'\n"


def test_the_names_until_now_load_by_their_full_names(tmp_path):
    proc, _ = run(tmp_path, ms.NAMES_UNTIL_NOW,
                  'set -u; module load openmpi/4.1.7; module load openmpi5; echo "${LOADEDMODULES}"; mpirun --version')
    assert proc.stdout.splitlines() == ["openmpi/4.1.7:openmpi5/5.0.9amzn1", "mpirun (Open MPI) 5.0.9amzn1"], \
        proc.stdout + proc.stderr


def test_purge_empties_loadedmodules_and_unload_takes_a_series_out(tmp_path):
    proc, stub = run(tmp_path, ms.OTHER_NAMES,
                     'module load openmpi openmpi5 libfabric-aws; module unload openmpi5; echo "a=${LOADEDMODULES}"; '
                     'module purge; echo "b=${LOADEDMODULES}"; module avail; echo "c=$?"')
    assert proc.stdout.splitlines() == ["a=openmpi/4.1.8:libfabric-aws", "b=", "c=0"], proc.stdout + proc.stderr
    assert stub.calls() == ["load openmpi openmpi5 libfabric-aws", "unload openmpi5", "purge", "avail"]


def test_a_bash_the_script_starts_has_the_stub_too(tmp_path):
    proc, stub = run(tmp_path, ms.OTHER_NAMES, 'bash -c "module load openmpi && echo \\${LOADEDMODULES}"')
    assert proc.stdout == "openmpi/4.1.8\n", proc.stdout + proc.stderr
    assert stub.calls() == ["load openmpi"]


SCRIPT = """\
#!/bin/bash
# module load openmpi/4.1.7
module load openmpi/4.1.7
module load libfabric-aws
  module add "openmpi5"   # a comment, openmpi/9.9.9
module load "${OMPI_MODULE}"
module load ${OMPI_MODULE}
module load "${OPENMPI_MODULE}" libfabric-aws 2>/dev/null || true
module load cuda 2>/dev/null || true
module load openmpi openmpi5/5.0.9amzn1 && echo openmpi/1.2.3
echo "module load openmpi/4.1.7"
        OMPI_MODULE="openmpi5/5.0.9amzn1"
OPENMPI_MODULE="${OPENMPI_MODULE:-openmpi}"
export OMPI_MODULE=openmpi
OMPI_MODULE_SUFFIX="ompi5"
"""


def test_open_mpi_module_names_reads_the_module_lines_and_the_assignments():
    assert ms.open_mpi_module_names(SCRIPT) == [
        (3, "openmpi/4.1.7"), (5, "openmpi5"), (10, "openmpi"), (10, "openmpi5/5.0.9amzn1"),
        (12, "openmpi5/5.0.9amzn1"), (13, "openmpi"), (14, "openmpi"),
    ]
