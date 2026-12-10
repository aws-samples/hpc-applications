"""How the STAR-CCM+ submit scripts give STAR-CCM+ the sim file, and how the server scripts end.

Every submit script under apps/StarCCM/scripts/ takes the sim file with -s, a path, and Slurm starts a batch job in
the directory it was submitted from. So the scripts give STAR-CCM+ the path as -s gives it (a relative path is read
from the submit directory): submitted from a directory that does not hold the sim, with -s <absolute path> as the
pages' examples are, STAR-CCM+'s last argument, the sim, names the file. Submitted from the sim's own directory with
-s <name>, it still does. The ten scripts that took only the sim's name (18.06 arm, gpu and x86, 21.02 arm and x86,
batch and server) send STAR-CCM+'s output to <sim name>.log in the submit directory, and the five server scripts
among them end with STAR-CCM+'s own status, so a server that fails ends the job as failed.

Each script names STAR-CCM+'s install under /fsx, and some put /opt/slurm/bin first on their PATH or source
/etc/profile.d/pcluster.sh, so these tests run a copy of each that names temporary directories instead (and a file
that does not exist) and differs from the script in those paths alone (checked here). They run it as a 2-node job
with stubs of STAR-CCM+ (it notes its arguments and its working directory, prints one line, and exits 1 when its last
argument names no file, else STUB_RC), module, scontrol, srun, loginctl and the recorder, and a PATH that holds no
other aws, curl, Slurm, sudo, loginctl or MPI command. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_starccm_sim_path.py -q
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT_ROOT = REPO / "apps" / "StarCCM" / "scripts"
SCRIPTS = sorted(SCRIPT_ROOT.glob("*/*/submit_*.sbatch"))
IDS = [str(p.relative_to(SCRIPT_ROOT)) for p in SCRIPTS]
# The two 21.02 GPU scripts already gave STAR-CCM+ the path; the other ten took only the sim's name.
NAMED = [p for p in SCRIPTS if p.parent != SCRIPT_ROOT / "21.02" / "gpu"]
NAMED_IDS = [str(p.relative_to(SCRIPT_ROOT)) for p in NAMED]
SERVERS = [p for p in NAMED if p.name == "submit_server.sbatch"]
SERVER_IDS = [str(p.relative_to(SCRIPT_ROOT)) for p in SERVERS]
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

HIDDEN = frozenset({"aws", "aws_completer", "curl", "srun", "sbatch", "scontrol", "squeue", "sinfo", "sudo", "mpirun",
                    "mpiexec", "starccm+", "module", "loginctl"})
SIM = "case.sim"
STARCCM_STUB = r"""#!/bin/bash
printf '%s\n' "$@" > "${STATE}/starccm.args"
printf '%s' "${PWD}" > "${STATE}/starccm.cwd"
last="${@: -1}"
echo "[stub STAR-CCM+] sim: ${last}"
[ -e "${last}" ] || { echo "stub STAR-CCM+: cannot open ${last}" >&2; exit 1; }
exit "${STUB_RC:-0}"
"""
STUBS = {
    "module": "#!/bin/bash\nexit 0\n",
    "scontrol": "#!/bin/bash\n[ \"$1 $2\" = 'show hostname' ] && printf '%s\\n' synthetic-node-1 synthetic-node-2\n",
    "srun": "#!/bin/bash\nexit 0\n",
    "loginctl": "#!/bin/bash\nexit 1\n",
    "recorder": "#!/bin/bash\necho call >> \"${STATE}/recorder.log\"\n",
}


def test_every_submit_script_is_covered():
    assert len(SCRIPTS) == 12, IDS
    assert len(NAMED) == 10 and len(SERVERS) == 5, (NAMED_IDS, SERVER_IDS)


@pytest.fixture(scope="session")
def host_tools(tmp_path_factory) -> Path:
    """A directory of links to the host's commands, without the HIDDEN ones."""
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


def runnable_copy(script: Path, work: Path, stubs: Path) -> Path:
    """The script with /fsx/Siemens/ moved under `work`, /opt/slurm/bin replaced by the stubs' directory and
    /etc/profile.d/pcluster.sh by a file that does not exist, in `work`/job: the copy differs from the script in those
    paths alone."""
    text = script.read_text()
    assert text.count("/fsx/Siemens/") == 1, "the script names its install in other places"
    assert text.count("/opt/slurm/bin") <= 1 and text.count("/etc/profile.d/pcluster.sh") <= 2
    absent = str(work / "absent-pcluster.sh")
    (work / "job").mkdir()
    copy = work / "job" / script.name
    copy.write_text(text.replace("/fsx/Siemens/", f"{work}/fsx/Siemens/").replace("/opt/slurm/bin", str(stubs))
                    .replace("/etc/profile.d/pcluster.sh", absent))
    assert copy.read_text().replace(f"{work}/fsx/Siemens/", "/fsx/Siemens/").replace(str(stubs), "/opt/slurm/bin") \
        .replace(absent, "/etc/profile.d/pcluster.sh") == text
    return copy


def run(script: Path, work: Path, tools: Path, from_sim_dir: bool, stub_rc: int = 0):
    """Run the copy of `script` as a 2-node job, with the sim in `work`/sims: from `work`/submit, a directory that
    does not hold it, with -s <its absolute path>; or, when `from_sim_dir`, from `work`/sims with -s <its name>.
    The stub STAR-CCM+ exits `stub_rc` when it finds the sim. Returns the process, the submit directory, STAR-CCM+'s
    arguments and its working directory (None for each when it did not start)."""
    version = re.search(r'^APP_VERSION="([^"]+)"$', script.read_text(), re.M).group(1)
    stubs, state, sims, submit = work / "stubs", work / "state", work / "sims", work / "submit"
    starccm = work / "fsx" / "Siemens" / version / f"STAR-CCM+{version}" / "star" / "bin" / "starccm+"
    for d in (stubs, state, sims, submit, work / "home", starccm.parent):
        d.mkdir(parents=True)
    (sims / SIM).write_text("synthetic sim\n")
    for path, text in [*((stubs / name, text) for name, text in STUBS.items()), (starccm, STARCCM_STUB)]:
        path.write_text(text)
        path.chmod(0o755)
    cwd = sims if from_sim_dir else submit
    env = {"PATH": f"{stubs}{os.pathsep}{tools}", "HOME": str(work / "home"), "LC_ALL": "C", "STATE": str(state),
           "STUB_RC": str(stub_rc), "DYNAMODB_RECORDER": str(stubs / "recorder"), "SLURM_JOB_ID": "4242",
           "SLURM_JOB_NUM_NODES": "2", "SLURM_NTASKS_PER_NODE": "8", "SLURM_NODELIST": "synthetic-node-[1-2]",
           "SLURM_SUBMIT_DIR": str(cwd)}
    sim_arg = SIM if from_sim_dir else str(sims / SIM)
    proc = subprocess.run([BASH, str(runnable_copy(script, work, stubs)), "-v", version, "-s", sim_arg], cwd=cwd,
                          env=env, capture_output=True, text=True, errors="replace", timeout=120)
    args = (state / "starccm.args").read_text().splitlines() if (state / "starccm.args").exists() else None
    ran_in = (state / "starccm.cwd").read_text() if (state / "starccm.cwd").exists() else None
    return proc, cwd, args, ran_in


@pytest.mark.parametrize("script", SCRIPTS, ids=IDS)
def test_from_another_directory_starccm_gets_the_sim_files_path(script, tmp_path, host_tools):
    proc, cwd, args, ran_in = run(script, tmp_path, host_tools, from_sim_dir=False)
    assert args is not None, proc.stdout + proc.stderr
    assert args[-1] == str(tmp_path / "sims" / SIM), args
    assert ran_in == str(cwd), ran_in
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize("script", SCRIPTS, ids=IDS)
def test_from_the_sims_own_directory_its_name_still_works(script, tmp_path, host_tools):
    proc, cwd, args, ran_in = run(script, tmp_path, host_tools, from_sim_dir=True)
    assert args is not None and args[-1] == SIM, args
    assert ran_in == str(cwd), ran_in
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize("script", NAMED, ids=NAMED_IDS)
def test_starccms_output_goes_to_the_sims_log_in_the_submit_directory(script, tmp_path, host_tools):
    proc, cwd, _, _ = run(script, tmp_path, host_tools, from_sim_dir=False)
    log = cwd / "case.log"
    assert log.is_file(), sorted(p.name for p in cwd.iterdir())
    assert log.read_text().splitlines() == [f"[stub STAR-CCM+] sim: {tmp_path / 'sims' / SIM}"], log.read_text()
    assert not (tmp_path / "sims" / "case.log").exists()


@pytest.mark.parametrize("stub_rc", [3, 1])
@pytest.mark.parametrize("script", SERVERS, ids=SERVER_IDS)
def test_a_server_script_ends_with_starccms_status(script, stub_rc, tmp_path, host_tools):
    proc, _, args, _ = run(script, tmp_path, host_tools, from_sim_dir=False, stub_rc=stub_rc)
    assert args is not None, proc.stdout + proc.stderr
    assert proc.returncode == stub_rc, proc.stdout + proc.stderr
    assert proc.stdout.splitlines()[-1].startswith("Finish: "), proc.stdout
