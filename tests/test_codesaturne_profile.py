"""code_saturne: the job scripts load Open MPI whatever status the login profile returns.

Pins that the x86 and Arm build and benchmark scripts, which run under set -eo pipefail, go on to
`module load openmpi5 libfabric-aws` when a script of /etc/profile.d returns a non-zero status, as
/etc/profile.d/debuginfod.sh does on Amazon Linux 2023 under pipefail when /etc/debuginfod holds no server list.
Each test runs a script's own lines, from the top through its module load line, with /etc/profile replaced by a
stub profile that returns 1 that way and then defines a stub module command. Every value is synthetic.
Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_codesaturne_profile.py -q
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

SCRIPTS = (
    "apps/CodeSaturne/x86/code_saturne-benchmark.sbatch",
    "apps/CodeSaturne/Arm/code_saturne-benchmark.sbatch",
    "apps/CodeSaturne/x86/build_code_saturne_9.2.sbatch",
    "apps/CodeSaturne/Arm/build_code_saturne_9.2_arm.sbatch",
)

# Amazon Linux 2023's debuginfod.sh, with its directory replaced by one that does not exist: under pipefail the
# assignment returns 1 (cat finds no *.urls file). The profile's later scripts follow it: here, the module command.
PROFILE = """\
if [ -z "$DEBUGINFOD_URLS" ]; then
    DEBUGINFOD_URLS=$(cat /dev/null "{nodir}"/*.urls 2>/dev/null | tr '\\n' ' ')
    [ -n "$DEBUGINFOD_URLS" ] && export DEBUGINFOD_URLS || unset DEBUGINFOD_URLS
fi
module() {{ echo "module $*" >> "{log}"; }}
"""


def preamble(path: str, profile: Path) -> str:
    """The script's lines from the top through its module load line, reading profile in place of /etc/profile."""
    lines = (REPO / path).read_text().splitlines()
    end = next(i for i, line in enumerate(lines) if line.startswith("module load "))
    reads = [i for i in range(end) if re.match(r"source /etc/profile\b", lines[i])]
    assert len(reads) == 1, f"{path}: one 'source /etc/profile' line before its module load line"
    out = lines[: end + 1]
    out[reads[0]] = out[reads[0]].replace("/etc/profile", str(profile), 1)
    return "\n".join(out + ['echo "PREAMBLE DONE"']) + "\n"


def run_preamble(path: str, tmp_path: Path):
    log = tmp_path / "module.log"
    profile = tmp_path / "profile"
    profile.write_text(PROFILE.format(nodir=tmp_path / "no-debuginfod", log=log))
    script = tmp_path / "preamble.sh"
    script.write_text(preamble(path, profile))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    p = subprocess.run([BASH, str(script)], capture_output=True, text=True, env=env, timeout=60)
    return p, (log.read_text() if log.exists() else "")


def test_the_stub_profile_returns_non_zero_under_pipefail(tmp_path):
    profile = tmp_path / "profile"
    profile.write_text(PROFILE.format(nodir=tmp_path / "no-debuginfod", log=tmp_path / "module.log"))
    p = subprocess.run([BASH, "-c", f'set -eo pipefail; source "{profile}"; echo READ'],
                       capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"}, timeout=60)
    assert p.returncode == 1 and "READ" not in p.stdout


@pytest.mark.parametrize("path", SCRIPTS)
def test_the_job_loads_open_mpi_when_a_profile_script_returns_non_zero(path, tmp_path):
    p, modules = run_preamble(path, tmp_path)
    assert p.returncode == 0, p.stderr
    assert "PREAMBLE DONE" in p.stdout
    assert modules.splitlines() == ["module load openmpi5 libfabric-aws"]
