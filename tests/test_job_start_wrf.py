"""WRF: how its jobs are submitted and how they start.

Pins that apps/WRF gives every setting in the job's environment (VAR=value sbatch ...), never in an sbatch --export
list; that lib/wrf-logind-wait.sh's wrf_wait_logind waits while systemd-logind closes the user's session; and that
the five benchmark scripts find that lib as they find their other libs (WRF_LOGIND_WAIT_LIB, then lib/ from the
submit directory) and call it before WRF starts, or say that it is missing and go on.

tests/job_start.py says why, and holds the checks. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_job_start_wrf.py -q
"""
from __future__ import annotations

from pathlib import Path

import pytest

import job_start as js

pytestmark = pytest.mark.skipif(js.BASH is None, reason="needs bash")

LIB = "apps/WRF/lib/wrf-logind-wait.sh"
SCRIPTS = ("apps/WRF/x86/wrf-benchmark.sbatch", "apps/WRF/x86/wrf-benchmark-intel.sbatch",
           "apps/WRF/x86/wrf-benchmark-conus2.5km.sbatch", "apps/WRF/x86/wrf-benchmark-conus2.5km-intel.sbatch",
           "apps/WRF/Arm/wrf-benchmark.sbatch")
# Where each script starts WRF and times the run, and its call of the wait.
LAUNCH = js.Launch(r'^mpirun -np "\$TOTAL_CORES"', timer=r"^T_START=\$\(get_timestamp\)",
                   call=r"^    wrf_wait_logind$")
# The scripts' lines that find the lib and call it, from the first to the closing fi.
SEARCH = r'^_wait_lib="\$\{WRF_LOGIND_WAIT_LIB:-\}"$'
NOTE = ("NOTE: lib/wrf-logind-wait.sh not found, so no wait while systemd-logind closes this user's session; set "
        "WRF_LOGIND_WAIT_LIB=/path/to/apps/WRF/lib/wrf-logind-wait.sh.")


def test_the_lib_holds_the_wait():
    js.assert_lib_wait(LIB, "wrf_wait_logind")


@pytest.mark.parametrize("case", js.WAIT_CASES)
def test_the_lib_waits_only_while_logind_closes_the_session(case, tmp_path):
    logind, loginctl = js.WAIT_CASES[case][:2]
    ran = js.run_lines(["wrf_wait_logind"], tmp_path, logind, loginctl, prelude=f'. "{js.REPO / LIB}"\n')
    js.assert_wait_behaves(ran, case)


@pytest.mark.parametrize("path", SCRIPTS)
def test_the_job_calls_the_wait_once_before_wrf_starts(path):
    js.assert_wait_placed(path, LAUNCH)


@pytest.mark.parametrize("submit", ["own", "apps/WRF", "."])
@pytest.mark.parametrize("path", SCRIPTS)
def test_the_job_finds_the_lib_from_where_it_was_submitted(path, submit, tmp_path):
    where = js.REPO / (str(Path(path).parent) if submit == "own" else submit)
    ran = js.run_lines(js.lines_from(path, SEARCH), tmp_path, "closing:3", env={"SLURM_SUBMIT_DIR": str(where)})
    js.assert_wait_behaves(ran, "closing for 3 answers")


@pytest.mark.parametrize("path", SCRIPTS)
def test_the_job_takes_the_lib_named_by_WRF_LOGIND_WAIT_LIB(path, tmp_path):
    ran = js.run_lines(js.lines_from(path, SEARCH), tmp_path, "closing:3",
                       env={"SLURM_SUBMIT_DIR": str(tmp_path / "nowhere"), "WRF_LOGIND_WAIT_LIB": str(js.REPO / LIB)})
    js.assert_wait_behaves(ran, "closing for 3 answers")


@pytest.mark.parametrize("path", SCRIPTS)
def test_with_no_lib_the_job_says_so_and_goes_on(path, tmp_path):
    ran = js.run_lines(js.lines_from(path, SEARCH), tmp_path, "closing:3",
                       env={"SLURM_SUBMIT_DIR": str(tmp_path / "nowhere")})
    assert ran.proc.returncode == 0, ran.proc.stdout + ran.proc.stderr
    assert (ran.out, ran.loginctl, ran.sleeps) == (["rc=0"], [], [])
    assert ran.proc.stderr == NOTE + "\n"


def test_no_example_passes_its_settings_in_an_export_list():
    assert js.export_lists("apps/WRF") == []
