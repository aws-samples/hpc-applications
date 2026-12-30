"""PyFR: how its jobs are submitted and how they start.

Pins that apps/PyFR gives every setting in the job's environment (VAR=value sbatch ...), never in an sbatch --export
list, and that the GPU and x86 benchmark scripts wait while systemd-logind closes the user's session before MPI
starts.

tests/job_start.py says why, and holds the checks. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_job_start_pyfr.py -q
"""
from __future__ import annotations

import pytest

import job_start as js

pytestmark = pytest.mark.skipif(js.BASH is None, reason="needs bash")

# Each job script, and where it starts MPI: the line of its first MPI launch.
LAUNCHES = {
    "apps/PyFR/GPU/pyfr-benchmark.sbatch": js.Launch(r"^\s*lmpirun 2 "),
    "apps/PyFR/x86/pyfr-benchmark.sbatch": js.Launch(r"^mpirun -n "),
}


@pytest.mark.parametrize("path", LAUNCHES)
def test_the_job_waits_once_before_mpi_starts(path):
    js.assert_wait_placed(path, LAUNCHES[path])


@pytest.mark.parametrize("case", js.WAIT_CASES)
@pytest.mark.parametrize("path", LAUNCHES)
def test_the_wait_waits_only_while_logind_closes_the_session(path, case, tmp_path):
    logind, loginctl = js.WAIT_CASES[case][:2]
    js.assert_wait_behaves(js.run_lines(js.wait_lines(path), tmp_path, logind, loginctl), case)


def test_no_example_passes_its_settings_in_an_export_list():
    assert js.export_lists("apps/PyFR") == []
