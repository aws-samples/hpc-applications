"""What the EFA test jobs of Utils/test-efa write to env.txt.

testefa.sbatch and testefa-arm.sbatch write the run's settings to env.txt in the job's directory, to compare runs. A
batch job's environment is the submitting shell's, and that can hold credentials (AWS keys, a licence key exported to
submit another job, a Slurm JWT), so env.txt holds only the MPI, libfabric, EFA and Slurm variables, PATH,
LD_LIBRARY_PATH and LOADEDMODULES, and never SLURM_JWT.

These tests run each script with bash, as a job would on a cluster where /bin/sh is bash, with stubs of lspci (two EFA
devices, as lspci names them), module and mpirun, and a PATH that holds no other MPI or module command, in an
environment that holds synthetic credentials beside the job's own variables.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_testefa_env.py -q
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = [REPO / "Utils" / "test-efa" / name for name in ("testefa.sbatch", "testefa-arm.sbatch")]
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

HIDDEN = frozenset({"lspci", "module", "mpirun", "mpiexec", "srun", "sbatch"})
STUBS = {
    "lspci": "#!/bin/bash\nprintf '%s\\n' '00:1d.0 Ethernet controller: Amazon.com, Inc. Elastic Fabric Adapter (EFA)'"
             " '00:1e.0 Ethernet controller: Amazon.com, Inc. Elastic Fabric Adapter (EFA)'\n",
    "module": "#!/bin/bash\nexit 0\n",
    "mpirun": "#!/bin/bash\necho '[stub mpirun]'\n",
}
CREDENTIALS = {
    "AWS_ACCESS_KEY_ID": "SYNTHETIC-ACCESS-KEY-ID-0000",
    "AWS_SECRET_ACCESS_KEY": "SYNTHETIC-SECRET-ACCESS-KEY-1111",
    "AWS_SESSION_TOKEN": "SYNTHETIC-SESSION-TOKEN-2222",
    "PODLIC": "SYNTHETIC-POD-KEY-3333",
    "LM_PROJECT": "SYNTHETIC-POD-KEY-4444",
    "SLURM_JWT": "SYNTHETIC-SLURM-JWT-5555",
    "DB_PASSWORD": "SYNTHETIC-PASSWORD-6666",
}
JOB = {"SLURM_JOB_ID": "4242", "SLURM_NNODES": "2", "SLURMD_NODENAME": "synthetic-node-1",
       "LOADEDMODULES": "synthetic/1.0"}


@pytest.fixture(scope="session")
def host_tools(tmp_path_factory) -> Path:
    tools = tmp_path_factory.mktemp("host-tools")
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        try:
            entries = list(os.scandir(directory or "."))
        except OSError:
            continue
        for entry in entries:
            link = tools / entry.name
            if entry.name in HIDDEN or link.is_symlink():
                continue
            try:
                if entry.is_file() and os.access(entry.path, os.X_OK):
                    link.symlink_to(entry.path)
            except OSError:
                continue
    return tools


def run(script: Path, work: Path, tools: Path) -> tuple[subprocess.CompletedProcess, dict]:
    stubs = work / "stubs"
    stubs.mkdir()
    for name, text in STUBS.items():
        (stubs / name).write_text(text)
        (stubs / name).chmod(0o755)
    env = {"PATH": f"{stubs}{os.pathsep}{tools}", "HOME": str(work), "LC_ALL": "C", **CREDENTIALS, **JOB}
    proc = subprocess.run([BASH, str(script)], cwd=work, env=env, capture_output=True, text=True, errors="replace",
                          timeout=60)
    written = {}
    for line in (work / "env.txt").read_text().splitlines():
        name, _, value = line.partition("=")
        written[name] = value
    return proc, written


@pytest.mark.parametrize("script", SCRIPTS, ids=[p.name for p in SCRIPTS])
def test_env_txt_holds_no_credential(script, tmp_path, host_tools):
    proc, written = run(script, tmp_path, host_tools)
    assert "[stub mpirun]" in proc.stdout
    assert set(written) & set(CREDENTIALS) == set(), sorted(set(written) & set(CREDENTIALS))
    text = (tmp_path / "env.txt").read_text()
    held = [name for name, value in CREDENTIALS.items() if value in text]
    assert held == [], f"env.txt holds the value of {held}"


@pytest.mark.parametrize("script", SCRIPTS, ids=[p.name for p in SCRIPTS])
def test_env_txt_holds_the_runs_settings(script, tmp_path, host_tools):
    proc, written = run(script, tmp_path, host_tools)
    for name, value in JOB.items():
        assert written.get(name) == value, name
    assert written["PATH"].startswith(str(tmp_path / "stubs"))
    if script.name == "testefa.sbatch":
        assert written["I_MPI_OFI_PROVIDER"] == "efa" and written["I_MPI_FABRICS"] == "shm:ofi"
        assert written["FI_EFA_SHM_AV_SIZE"] == "256" and written["INTELMPI_ROOT"] == str(tmp_path)
    else:
        assert written["FI_LOG_LEVEL"] == "debug" and written["OMPI_MCA_mtl_ofi_verbose"] == "100"
