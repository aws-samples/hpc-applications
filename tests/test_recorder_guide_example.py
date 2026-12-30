"""The recorder guide's example .sbatch ends with the solver's status, whatever the recorder does.

The example in "Adding the recorder to your own .sbatch" keeps the solver's exit status after its tee pipe
(${PIPESTATUS[0]}), records only a solve whose output gives a timing, makes the recorder's failure non-fatal and ends
with the solver's status. Its tips say why, and "Successful solves only" says what GROMACS's MPS launcher records.

These tests run the guide's example with bash, its RECORDER= line pointed at a stub recorder, with stubs for module,
fluentbench.pl and srun, in a temporary directory. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_guide_example.py -q
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

GUIDE = Path(__file__).resolve().parent.parent / "apps" / "BENCHMARK-RECORDERS.md"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

STUBS = {
    "module": "#!/bin/sh\nexit 0\n",
    "fluentbench.pl": ("#!/bin/sh\n"
                       "out=\"$1-${SLURM_NTASKS}.out\"\n"
                       "echo \"Stub benchmark of $1\" > \"$out\"\n"
                       "if [ \"$STUB_TIMING\" = 1 ]; then\n"
                       "    echo 'Solver wall time per iteration = 0.42 s' >> \"$out\"\n"
                       "fi\n"
                       "echo 'stub solver output'\n"
                       "exit \"$STUB_SOLVER_RC\"\n"),
    "srun": "#!/bin/sh\nwhile [ $# -gt 0 ]; do case \"$1\" in -*) shift;; *) break;; esac; done\nexec \"$@\"\n",
}
STUB_RECORDER = "#!/bin/sh\necho \"$*\" >> \"$STUB_LOG\"\nexit \"$STUB_REC_RC\"\n"


def flat(text: str) -> str:
    """The text with every run of white space, line breaks included, as one space."""
    return re.sub(r"\s+", " ", text)


def example() -> str:
    """The guide's example job script: the bash block of its section that starts with #!/bin/bash."""
    text = GUIDE.read_text()
    body = text[text.index("\n## Adding the recorder to your own `.sbatch`\n"):
                text.index("\n## Environment-variable equivalents\n")]
    start = body.index("```bash\n#!/bin/bash\n") + len("```bash\n")
    return body[start:body.index("\n```\n", start) + 1]


@pytest.fixture
def job(tmp_path):
    """A directory with the example (job.sh, its recorder the stub), the stubs (bin/) and an empty run directory."""
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, script in STUBS.items():
        (stubs / name).write_text(script)
        (stubs / name).chmod(0o755)
    recorder = tmp_path / "stub-recorder.sh"
    recorder.write_text(STUB_RECORDER)
    recorder.chmod(0o755)
    lines = example().splitlines(keepends=True)
    assert sum(line.startswith("RECORDER=") for line in lines) == 1
    (tmp_path / "job.sh").write_text("".join(f"RECORDER={recorder}\n" if line.startswith("RECORDER=") else line
                                             for line in lines))
    (tmp_path / "run").mkdir()
    return tmp_path


def run_job(job: Path, solver_rc: int, timing: bool, recorder_rc: int = 0):
    """Run the example once; return its result and the recorder's calls (one line of arguments each)."""
    env = {"PATH": f"{job / 'bin'}:/usr/bin:/bin", "HOME": str(job), "LC_ALL": "C", "SLURM_NTASKS": "192",
           "SLURM_JOB_ID": "4242", "STUB_SOLVER_RC": str(solver_rc), "STUB_TIMING": "1" if timing else "0",
           "STUB_REC_RC": str(recorder_rc), "STUB_LOG": str(job / "recorder.log")}
    result = subprocess.run([BASH, str(job / "job.sh")], cwd=job / "run", env=env, capture_output=True, text=True,
                            timeout=60)
    log = job / "recorder.log"
    return result, (log.read_text().splitlines() if log.exists() else [])


def test_a_failed_solve_with_a_timing_is_recorded_once_and_the_job_ends_with_its_status(job):
    result, calls = run_job(job, solver_rc=3, timing=True)
    assert result.returncode == 3, result.stderr
    assert len(calls) == 1, calls
    assert "--case f1_racecar_140m" in calls[0] and "--time-per-iteration 0.42" in calls[0]


def test_a_recorder_that_fails_leaves_the_job_at_the_solver_s_status(job):
    result, calls = run_job(job, solver_rc=0, timing=True, recorder_rc=1)
    assert len(calls) == 1, calls
    assert result.returncode == 0, result.stderr
    assert "NOTE: recording failed (non-fatal); the solve was unaffected." in result.stderr


def test_a_solve_with_no_timing_is_not_recorded_and_the_job_ends_with_its_status(job):
    result, calls = run_job(job, solver_rc=2, timing=False)
    assert calls == []
    assert result.returncode == 2, result.stderr
    assert "Solve produced no timing; not recording." in result.stderr


def test_the_tips_say_how_to_keep_the_solver_s_status():
    text = flat(GUIDE.read_text())
    assert "The same pattern (run → parse → record → end with the solver's status) applies to every app" in text
    assert ("**Keep the solver's exit status.** After a pipe (`| tee`), `$?` is the last command's, so read "
            "`${PIPESTATUS[0]}`; make the recorder's failure non-fatal (`|| echo ...`), and end the job with the "
            "solver's status.") in text


def test_successful_solves_only_says_what_the_mps_launcher_records():
    assert ("GROMACS's `GPU/gromacs-mps-benchmark.sbatch`, which runs several simulations at once, records the sum of "
            "their ns/day when at least one of them gave a `Performance:` line, whatever their exit status.") \
        in flat(GUIDE.read_text())


def test_the_example_is_valid_bash(job):
    result = subprocess.run([BASH, "-n", str(job / "job.sh")], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


def test_a_clean_solve_with_no_timing_is_not_recorded(job):
    result, calls = run_job(job, solver_rc=0, timing=False)
    assert calls == []
    assert result.returncode == 0, result.stderr


def test_the_example_points_at_one_recorder():
    assert sum(line.startswith("RECORDER=") for line in example().splitlines()) == 1
