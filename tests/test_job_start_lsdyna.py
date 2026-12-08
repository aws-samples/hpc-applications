"""LS-DYNA: how its job starts.

Pins that lib/lsdyna-run.sh's lsdyna_wait_logind waits while systemd-logind closes the user's session, and that
LS-Dyna.sbatch, which sources that lib before anything runs, calls it before LS-DYNA's MPI starts.

tests/job_start.py says why, and holds the checks. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_job_start_lsdyna.py -q
"""
from __future__ import annotations

import pytest

import job_start as js

pytestmark = pytest.mark.skipif(js.BASH is None, reason="needs bash")

LIB = "apps/LS-Dyna/lib/lsdyna-run.sh"
SCRIPT = "apps/LS-Dyna/LS-Dyna.sbatch"
LAUNCH = js.Launch(r'^"\$\{CMD\[@\]\}"', call=r"^lsdyna_wait_logind$")


def test_the_lib_holds_the_wait():
    js.assert_lib_wait(LIB, "lsdyna_wait_logind")


@pytest.mark.parametrize("case", js.WAIT_CASES)
def test_the_lib_waits_only_while_logind_closes_the_session(case, tmp_path):
    logind, loginctl = js.WAIT_CASES[case][:2]
    ran = js.run_lines(["lsdyna_wait_logind"], tmp_path, logind, loginctl, prelude=f'. "{js.REPO / LIB}"\n')
    js.assert_wait_behaves(ran, case)


def test_the_job_calls_the_wait_once_before_ls_dyna_starts():
    js.assert_wait_placed(SCRIPT, LAUNCH)


def test_the_job_sources_the_lib_before_it_calls_the_wait():
    text = js.read(SCRIPT)
    sourced = js.first_line(text, r'^\. "\$\{_lib\}"$')
    call = js.first_line(text, LAUNCH.call)
    assert sourced is not None and call is not None and sourced < call
