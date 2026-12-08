"""STAR-CCM+: how its jobs start.

Pins that the twelve submit scripts (18.06 and 21.02; arm, gpu and x86; batch and server) wait while
systemd-logind closes the user's session before starccm+, which starts the MPI server processes,
starts, and before a batch run's recorded time.

tests/job_start.py says why, and holds the checks. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_job_start_starccm.py -q
"""
from __future__ import annotations

import pytest

import job_start as js

pytestmark = pytest.mark.skipif(js.BASH is None, reason="needs bash")

# Each job script, and where it starts MPI: the line of its first MPI launch and, when the script times the run, of
# the run's timer.
LAUNCHES = {
    "apps/StarCCM/scripts/18.06/arm/submit_batch.sbatch": js.Launch(r"star/bin/starccm\+ \\$", timer=r"^_rec_t0="),
    "apps/StarCCM/scripts/18.06/arm/submit_server.sbatch": js.Launch(r"star/bin/starccm\+ \\$"),
    "apps/StarCCM/scripts/18.06/gpu/submit_batch.sbatch": js.Launch(r"star/bin/starccm\+ \\$", timer=r"^_rec_t0="),
    "apps/StarCCM/scripts/18.06/gpu/submit_server.sbatch": js.Launch(r"star/bin/starccm\+ \\$"),
    "apps/StarCCM/scripts/18.06/x86/submit_batch.sbatch": js.Launch(r"star/bin/starccm\+ \\$", timer=r"^_rec_t0="),
    "apps/StarCCM/scripts/18.06/x86/submit_server.sbatch": js.Launch(r"star/bin/starccm\+ \\$"),
    "apps/StarCCM/scripts/21.02/arm/submit_batch.sbatch": js.Launch(r"star/bin/starccm\+ \\$", timer=r"^_rec_t0="),
    "apps/StarCCM/scripts/21.02/arm/submit_server.sbatch": js.Launch(r"star/bin/starccm\+ \\$"),
    "apps/StarCCM/scripts/21.02/gpu/submit_batch.sbatch": js.Launch(r"star/bin/starccm\+ \\$", timer=r"^_rec_t0="),
    "apps/StarCCM/scripts/21.02/gpu/submit_server.sbatch": js.Launch(r"star/bin/starccm\+ \\$"),
    "apps/StarCCM/scripts/21.02/x86/submit_batch.sbatch": js.Launch(r"star/bin/starccm\+ \\$", timer=r"^_rec_t0="),
    "apps/StarCCM/scripts/21.02/x86/submit_server.sbatch": js.Launch(r"star/bin/starccm\+ \\$"),
}


@pytest.mark.parametrize("path", LAUNCHES)
def test_the_job_waits_once_before_mpi_starts(path):
    js.assert_wait_placed(path, LAUNCHES[path])


@pytest.mark.parametrize("case", js.WAIT_CASES)
@pytest.mark.parametrize("path", LAUNCHES)
def test_the_wait_waits_only_while_logind_closes_the_session(path, case, tmp_path):
    logind, loginctl = js.WAIT_CASES[case][:2]
    js.assert_wait_behaves(js.run_lines(js.wait_lines(path), tmp_path, logind, loginctl), case)
