"""Ansys Mechanical: how its job starts.

Pins that lib/mapdl-verdict.sh's mapdl_wait_logind waits while systemd-logind closes the user's session, and that
AnsysMechanical.sbatch, which sources that lib at its start and refuses to run without it, calls it before MAPDL,
which starts MPI (-dis), starts, and before the run's recorded time.

tests/job_start.py says why, and holds the checks. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_job_start_mechanical.py -q
"""
from __future__ import annotations

import pytest

import job_start as js

pytestmark = pytest.mark.skipif(js.BASH is None, reason="needs bash")

LIB = "apps/AnsysMechanical/lib/mapdl-verdict.sh"
SCRIPT = "apps/AnsysMechanical/AnsysMechanical.sbatch"
LAUNCH = js.Launch(r'^"\$\{APP_BIN_PATH\}" -b', timer=r"^_rec_t0=", call=r"^mapdl_wait_logind$")


def test_the_lib_holds_the_wait():
    js.assert_lib_wait(LIB, "mapdl_wait_logind")


@pytest.mark.parametrize("case", js.WAIT_CASES)
def test_the_lib_waits_only_while_logind_closes_the_session(case, tmp_path):
    logind, loginctl = js.WAIT_CASES[case][:2]
    ran = js.run_lines(["mapdl_wait_logind"], tmp_path, logind, loginctl, prelude=f'. "{js.REPO / LIB}"\n')
    js.assert_wait_behaves(ran, case)


def test_the_job_calls_the_wait_once_before_mapdl_starts():
    js.assert_wait_placed(SCRIPT, LAUNCH)


def test_the_job_sources_the_lib_before_it_calls_the_wait():
    text = js.read(SCRIPT)
    sourced = js.first_line(text, r'^\. "\$\{_verdict_lib\}"$')
    call = js.first_line(text, LAUNCH.call)
    assert sourced is not None and call is not None and sourced < call
