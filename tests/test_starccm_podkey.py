"""How the STAR-CCM+ submit scripts hand STAR-CCM+ the PoD key.

STAR-CCM+ writes its command line into its log, and a -benchmark run also into its XML and HTML reports, so a key
passed with -podkey ends up in those files (and in the process list). Every submit script under
apps/StarCCM/scripts/ therefore passes the key, from PODLIC or from -l, in LM_PROJECT, the variable STAR-CCM+'s launcher
sets from -podkey, and keeps it off STAR-CCM+'s command line; with no key, it passes none and adds no -podkey.

Each script names STAR-CCM+'s install under /fsx, and some put /opt/slurm/bin first on their PATH or source
/etc/profile.d/pcluster.sh, so these tests run a copy of each that names temporary directories instead (and a file
that does not exist) and differs from the script in those paths alone (checked here). They run it as a 2-node job
with stubs of STAR-CCM+ (it notes its arguments, and whether LM_PROJECT holds the key, never the key itself), module,
scontrol, srun and the recorder, and a PATH that holds no other aws, curl, Slurm, sudo or MPI command. Every value is
synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_starccm_podkey.py -q
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = sorted(REPO.glob("apps/StarCCM/scripts/*/*/submit_*.sbatch"))
IDS = [str(p.relative_to(REPO / "apps" / "StarCCM" / "scripts")) for p in SCRIPTS]
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

KEY = "SYNTHETIC-POD-KEY-9876543210"
HIDDEN = frozenset({"aws", "aws_completer", "curl", "srun", "sbatch", "scontrol", "squeue", "sinfo", "sudo", "mpirun",
                    "mpiexec", "starccm+", "module"})
STARCCM_STUB = r"""#!/bin/bash
printf '%s\n' "$@" > "${STATE}/starccm.args"
if [ "${LM_PROJECT+set}" != set ]; then echo unset; elif [ "${LM_PROJECT}" = "${STUB_KEY}" ]; then echo key
else echo other; fi > "${STATE}/starccm.lm_project"
echo "[stub STAR-CCM+] done"
"""
STUBS = {
    "module": "#!/bin/bash\nexit 0\n",
    "scontrol": "#!/bin/bash\n[ \"$1 $2\" = 'show hostname' ] && printf '%s\\n' synthetic-node-1 synthetic-node-2\n",
    "srun": "#!/bin/bash\nexit 0\n",
    "recorder": "#!/bin/bash\necho call >> \"${STATE}/recorder.log\"\n",
}


def test_every_submit_script_is_covered():
    assert len(SCRIPTS) == 12, IDS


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
    /etc/profile.d/pcluster.sh by a file that does not exist: the copy differs from the script in those paths alone."""
    text = script.read_text()
    assert text.count("/fsx/Siemens/") == 1, "the script names its install in other places"
    assert text.count("/opt/slurm/bin") <= 1 and text.count("/etc/profile.d/pcluster.sh") <= 2
    absent = str(work / "absent-pcluster.sh")
    copy = work / script.name
    copy.write_text(text.replace("/fsx/Siemens/", f"{work}/fsx/Siemens/").replace("/opt/slurm/bin", str(stubs))
                    .replace("/etc/profile.d/pcluster.sh", absent))
    assert copy.read_text().replace(f"{work}/fsx/Siemens/", "/fsx/Siemens/").replace(str(stubs), "/opt/slurm/bin") \
        .replace(absent, "/etc/profile.d/pcluster.sh") == text
    return copy


def run(script: Path, work: Path, tools: Path, env_key: str | None, arg_key: str | None):
    """Run the copy of `script` as a 2-node job from `work`, with PODLIC set to `env_key` (None: not set) and
    `-l arg_key` given (None: not given). Returns the process and the state directory."""
    version = re.search(r'^APP_VERSION="([^"]+)"$', script.read_text(), re.M).group(1)
    stubs, state = work / "stubs", work / "state"
    starccm = work / "fsx" / "Siemens" / version / f"STAR-CCM+{version}" / "star" / "bin" / "starccm+"
    for d in (stubs, state, starccm.parent):
        d.mkdir(parents=True)
    for path, text in [*((stubs / name, text) for name, text in STUBS.items()), (starccm, STARCCM_STUB)]:
        path.write_text(text)
        path.chmod(0o755)
    env = {"PATH": f"{stubs}{os.pathsep}{tools}", "HOME": str(work), "LC_ALL": "C", "STATE": str(state),
           "STUB_KEY": KEY, "DYNAMODB_RECORDER": str(stubs / "recorder"), "SLURM_JOB_ID": "4242",
           "SLURM_JOB_NUM_NODES": "2", "SLURM_NTASKS_PER_NODE": "8", "SLURM_NODELIST": "synthetic-node-[1-2]",
           "SLURM_SUBMIT_DIR": str(work)}
    if env_key is not None:
        env["PODLIC"] = env_key
    args = ["-v", version, "-s", str(work / "synthetic.sim")]
    if arg_key is not None:
        args += ["-l", arg_key]
    proc = subprocess.run([BASH, str(runnable_copy(script, work, stubs)), *args], cwd=work, env=env,
                          capture_output=True, text=True, errors="replace", timeout=120)
    return proc, state


def assert_started_without_the_key_on_its_command_line(proc, work: Path, state: Path, lm_project: str) -> list[str]:
    """STAR-CCM+ started, with LM_PROJECT as `lm_project` says, with neither the key nor -podkey on its command
    line, and the key in nothing the job printed or wrote under `work`. Returns STAR-CCM+'s arguments."""
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (state / "starccm.lm_project").read_text().split() == [lm_project]
    args = (state / "starccm.args").read_text().splitlines()
    on_command_line = any(KEY in arg for arg in args)
    assert not on_command_line, "the key is on STAR-CCM+'s command line"
    assert "-podkey" not in args, args
    assert "-power" in args and "-licpath" in args, args
    assert KEY not in proc.stdout + proc.stderr, "the key is in the job's output"
    stored = [str(f.relative_to(work)) for f in work.rglob("*")
              if f.is_file() and f.name != "starccm.args" and KEY.encode() in f.read_bytes()]
    assert stored == [], f"the key is in {stored}"
    return args


@pytest.mark.parametrize("script", SCRIPTS, ids=IDS)
def test_the_key_from_podlic_reaches_starccm_in_lm_project(script, tmp_path, host_tools):
    proc, state = run(script, tmp_path, host_tools, env_key=KEY, arg_key=None)
    assert_started_without_the_key_on_its_command_line(proc, tmp_path, state, "key")


@pytest.mark.parametrize("script", SCRIPTS, ids=IDS)
def test_the_key_from_l_reaches_starccm_in_lm_project(script, tmp_path, host_tools):
    proc, state = run(script, tmp_path, host_tools, env_key=None, arg_key=KEY)
    assert_started_without_the_key_on_its_command_line(proc, tmp_path, state, "key")


@pytest.mark.parametrize("script", SCRIPTS, ids=IDS)
def test_with_no_key_starccm_gets_none(script, tmp_path, host_tools):
    proc, state = run(script, tmp_path, host_tools, env_key=None, arg_key=None)
    args = assert_started_without_the_key_on_its_command_line(proc, tmp_path, state, "unset")
    assert args[args.index("-licpath") + 1] == "1999@flex.cd-adapco.com", args
