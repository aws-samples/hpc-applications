"""flexible-cores: how its example jobs start.

Pins that the four hello-cpu job scripts wait while systemd-logind closes the user's session before
hello-cpu starts.

tests/job_start.py says why, and holds the checks. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_job_start_flexible_cores.py -q
"""
from __future__ import annotations

import pytest

import job_start as js

pytestmark = pytest.mark.skipif(js.BASH is None, reason="needs bash")

# Each job script, and where it starts MPI: the line of its first MPI launch and, when the script times the run, of
# the run's timer.
LAUNCHES = {
    "Utils/flexible-cores/hello-cpu.intelmpi.explicit.sbatch": js.Launch(r"^mpirun "),
    "Utils/flexible-cores/hello-cpu.intelmpi.simple.sbatch": js.Launch(r"^mpirun "),
    "Utils/flexible-cores/hello-cpu.openmpi.explicit.sbatch": js.Launch(r"^mpirun "),
    "Utils/flexible-cores/hello-cpu.openmpi.simple.sbatch": js.Launch(r"^mpirun "),
}


@pytest.mark.parametrize("path", LAUNCHES)
def test_the_job_waits_once_before_mpi_starts(path):
    js.assert_wait_placed(path, LAUNCHES[path])


@pytest.mark.parametrize("case", js.WAIT_CASES)
@pytest.mark.parametrize("path", LAUNCHES)
def test_the_wait_waits_only_while_logind_closes_the_session(path, case, tmp_path):
    logind, loginctl = js.WAIT_CASES[case][:2]
    js.assert_wait_behaves(js.run_lines(js.wait_lines(path), tmp_path, logind, loginctl), case)
