"""Where the OpenRadioss builds and benchmarks take the source and the models from.

apps/OpenRadioss/x86/build_openradioss_x86.sbatch and apps/OpenRadioss/Arm/build_openradioss_arm.sbatch clone the tag
from OPENRADIOSS_REPO, a git URL or a local clone, which has no default: without it a build stops with a message
before it makes its build directory, installs anything or runs git, and with it `git clone` gets that repository.
apps/OpenRadioss/x86/openradioss-benchmark.sbatch and apps/OpenRadioss/Arm/openradioss-benchmark.sbatch read the
model's input decks from MODEL_DIR, and when it is empty or missing unpack MODEL_ARCHIVE, a zip archive's path or a
URL, into it; MODEL_ARCHIVE has no default. Without either a benchmark stops with a message that names both, before it
makes its run directory; a download the server refuses stops it with curl's status, before anything is unpacked; a
staged MODEL_DIR downloads and unpacks nothing; a local archive is unpacked with no download.

These tests run each script itself with stubs of git, sudo, gcc, gfortran and cmake and the stub module command of
tests/openmpi_module_stub.py (the builds), and of curl (the instance metadata and the model download), unzip, mpirun,
fi_info, ldd, scontrol, srun, the OpenRadioss starter and engine and the recorder (the benchmarks), and a PATH that
holds no other git, sudo, curl, unzip, aws, MPI, module or Slurm command, from a temporary directory: nothing is
cloned, installed or downloaded. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_openradioss_source.py -q
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import openmpi_module_stub as ms

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "apps" / "OpenRadioss"
BUILDS = {"x86": APP / "x86" / "build_openradioss_x86.sbatch", "Arm": APP / "Arm" / "build_openradioss_arm.sbatch"}
LAUNCHERS = {"x86": APP / "x86" / "openradioss-benchmark.sbatch", "Arm": APP / "Arm" / "openradioss-benchmark.sbatch"}
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

# Host commands the scripts must not find: the stubs stand in for them.
HIDDEN = frozenset({"aws", "cmake", "curl", "dnf", "fi_info", "gcc", "gfortran", "git", "ldd", "module", "mpiexec",
                    "mpirun", "sbatch", "scontrol", "sinfo", "squeue", "srun", "sudo", "unzip"})
REPO_URL = "https://git.example.com/synthetic/OpenRadioss.git"
MODEL_URL = "https://models.example.com/synthetic/Neon1m11_2017.zip"
DECKS = ("NEON1M11_0000.rad", "NEON1M11_0001.rad")
DECK_TEXT = "#RADIOSS synthetic\n/RUN/NEON1M11/1\n   1   0.08\n"

# The builds' stubs. git logs each call to STATE/git.log; a clone stops the build there (exit 3), as nothing is
# cloned. sudo logs each call to STATE/sudo.log and installs nothing.
GIT_STUB = r"""#!/bin/bash
printf '%s\n' "$*" >> "${STATE}/git.log"
[ "${1:-}" = clone ] && { echo "stub git: nothing cloned" >&2; exit 3; }
exit 0
"""
BUILD_STUBS = {
    "git": GIT_STUB,
    "sudo": "#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"${STATE}/sudo.log\"\nexit 0\n",
    "gcc": "#!/bin/bash\necho 'gcc (stub) 11.5.0'\n",
    "gfortran": "#!/bin/bash\necho 'GNU Fortran (stub) 11.5.0'\n",
    "cmake": "#!/bin/bash\necho 'cmake version 3.22.2 (stub)'\n",
}

# The benchmarks' stubs. curl logs each request's arguments to STATE/curl.log, answers the instance metadata, and
# answers a model download as STUB_DOWNLOAD says: refuse (the default) as curl -f does on an HTTP 404, with exit 22
# and nothing written; ok with a stand-in archive in the -o file. unzip logs its arguments to STATE/unzip.log and
# writes the two decks into its -d directory.
CURL_STUB = r"""#!/bin/bash
printf '%s\n' "$*" >> "${STATE}/curl.log"
case "$*" in
    *169.254.169.254*latest/api/token*) printf '%s' stub-token; exit 0 ;;
    *169.254.169.254*meta-data/instance-type*) printf '%s' "${STUB_TYPE}"; exit 0 ;;
    *169.254.169.254*) exit 22 ;;
esac
if [ "${STUB_DOWNLOAD:-refuse}" != ok ]; then echo "curl: (22) The requested URL returned error: 404" >&2; exit 22; fi
out="" prev=""
for a in "$@"; do [ "${prev}" = -o ] && out="${a}"; prev="${a}"; done
[ -n "${out}" ] && echo "stand-in archive" > "${out}"
exit 0
"""
UNZIP_STUB = r"""#!/bin/bash
printf '%s\n' "$*" >> "${STATE}/unzip.log"
dir="" prev=""
for a in "$@"; do [ "${prev}" = -d ] && dir="${a}"; prev="${a}"; done
mkdir -p "${dir}"
for d in NEON1M11_0000.rad NEON1M11_0001.rad; do
    printf '#RADIOSS synthetic\n/RUN/NEON1M11/1\n   1   0.08\n' > "${dir}/${d}"
done
"""
SOLVER = "#!/bin/bash\necho \"[stub $(basename \"$0\")] $*\" | tee -a \"${STATE}/solver.log\"\n"
BENCH_STUBS = {
    "curl": CURL_STUB,
    "unzip": UNZIP_STUB,
    "mpirun": "#!/bin/bash\nif [ \"${1:-}\" = --version ]; then echo 'mpirun (Open MPI) 4.1.7'; exit 0; fi\n"
              "echo ' ELAPSED TIME = 1.50 s'\n",
    "fi_info": "#!/bin/bash\nprintf '%s\\n' 'provider: efa' '    fabric: efa' '    domain: stub-rdm'"
               " '    version: 1.0'\n",
    "ldd": "#!/bin/bash\nprintf '\\t%s\\n' 'libmpi.so.40 => /stub/lib/libmpi.so.40'"
           " 'libfabric.so.1 => /stub/lib/libfabric.so.1'\n",
    "scontrol": "#!/bin/bash\necho 'NodeName=node1 Arch=x86_64 CoresPerSocket=96'\n"
                "echo '   NodeAddr=node1 NodeHostName=node1 Version=25.05.0'\n",
    "srun": "#!/bin/bash\nexit 0\n",
    "sudo": "#!/bin/bash\nexit 0\n",
    "starter_linux64_gf": SOLVER, "engine_linux64_gf_ompi": SOLVER,
    "starter_linuxa64_gf": SOLVER, "engine_linuxa64_gf_ompi": SOLVER,
    "recorder": "#!/bin/bash\necho call >> \"${STATE}/recorder.log\"\n",
}
TYPES = {"x86": "hpc8a.96xlarge", "Arm": "m8g.48xlarge"}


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


def write_stubs(directory: Path, stubs: dict[str, str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in stubs.items():
        (directory / name).write_text(text)
        (directory / name).chmod(0o755)


def lines(path: Path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


def build(arch: str, work: Path, tools: Path, repo: str | None):
    """Run one build script as a 1-node job, from `work`/submit, with OPENRADIOSS_REPO set to `repo` (unset when
    None), on a stub node with the Open MPI modules of tests/openmpi_module_stub.py's OTHER_NAMES. Returns the process
    and the state directory the stubs log to."""
    stubs, state, base, ompi = work / "stubs", work / "state", work / "base", work / "openmpi"
    for d in (state, base, work / "submit"):
        d.mkdir(parents=True)
    write_stubs(stubs, BUILD_STUBS)
    write_stubs(ompi / "bin", {"mpirun": "#!/bin/bash\necho 'mpirun (Open MPI) 4.1.7'\n"})
    env = {"PATH": f"{stubs}{os.pathsep}{tools}", "HOME": str(work), "LC_ALL": "C", "STATE": str(state),
           "BASE_DIR": str(base), "OPENMPI_ROOT": str(ompi), "TARGET": "graviton4", "COMPILE_CORES": "2",
           "SLURM_JOB_ID": "4242", "SLURM_JOB_NUM_NODES": "1", "SLURM_SUBMIT_DIR": str(work / "submit"),
           **ms.module_stub(work / "module", ms.OTHER_NAMES).env}
    if repo is not None:
        env["OPENRADIOSS_REPO"] = repo
    proc = subprocess.run([BASH, str(BUILDS[arch])], cwd=work / "submit", env=env, capture_output=True, text=True,
                          errors="replace", timeout=120)
    return proc, state


def bench(arch: str, work: Path, tools: Path, model_dir: str = "staged", archive: str | None = None,
          download: str = "refuse"):
    """Run one benchmark launcher as a 1-node job of 192 ranks, from `work`/submit, with MODEL_DIR `staged` (the two
    decks in it), `empty` or `missing`, and MODEL_ARCHIVE set to `archive` (unset when None); the stub curl answers
    a download as `download` says. Returns the process, the state directory, MODEL_DIR and BASE_DIR."""
    stubs, state, base, model = work / "stubs", work / "state", work / "base", work / "models" / "neon1m"
    for d in (state, base, work / "submit"):
        d.mkdir(parents=True)
    write_stubs(stubs, BENCH_STUBS)
    if model_dir != "missing":
        model.mkdir(parents=True)
    if model_dir == "staged":
        for deck in DECKS:
            (model / deck).write_text(DECK_TEXT)
    (work / "openradioss-env.sh").write_text("# synthetic\n")
    env = {"PATH": f"{stubs}{os.pathsep}{tools}", "HOME": str(work), "LC_ALL": "C", "STATE": str(state),
           "STUB_TYPE": TYPES[arch], "STUB_DOWNLOAD": download, "BASE_DIR": str(base),
           "OPENRADIOSS_ENV": str(work / "openradioss-env.sh"), "MODEL_DIR": str(model),
           "DYNAMODB_RECORDER": str(stubs / "recorder"), "SLURM_JOB_NAME": "openradioss", "SLURM_JOB_ID": "4242",
           "SLURM_JOB_NUM_NODES": "1", "SLURM_NTASKS_PER_NODE": "192", "SLURM_NODELIST": "node1",
           "SLURM_CLUSTER_NAME": "test", "SLURM_SUBMIT_DIR": str(work / "submit")}
    if archive is not None:
        env["MODEL_ARCHIVE"] = archive
    proc = subprocess.run([BASH, str(LAUNCHERS[arch])], cwd=work / "submit", env=env, capture_output=True, text=True,
                          errors="replace", timeout=120)
    return proc, state, model, base


METADATA_HOST = "169.254.169.254"


def url_hosts(request: str) -> set[str]:
    """The host of each http or https URL among a logged curl request's arguments."""
    return {urlsplit(word).hostname for word in request.split() if urlsplit(word).scheme in ("http", "https")}


def downloads(state: Path) -> list[str]:
    """The curl requests that were not to the instance metadata: every request but those whose URLs all have the
    metadata address as their host, compared exactly."""
    return [r for r in lines(state / "curl.log") if url_hosts(r) != {METADATA_HOST}]


def completed(proc, state: Path) -> None:
    """The job ran to its end: the starter ran (the engine runs under the stub mpirun, which starts nothing), and the
    recorder was called once."""
    assert proc.returncode == 0, proc.stdout + proc.stderr
    starter = lines(state / "solver.log")
    assert len(starter) == 1 and starter[0].startswith("[stub starter_"), proc.stdout + proc.stderr
    assert lines(state / "recorder.log") == ["call"], proc.stdout + proc.stderr


@pytest.mark.parametrize("arch", BUILDS)
def test_a_build_without_openradioss_repo_stops_before_it_does_anything(arch, tmp_path, host_tools):
    proc, state = build(arch, tmp_path, host_tools, repo=None)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "ERROR: set OPENRADIOSS_REPO to a git URL or the absolute path of a local clone of OpenRadioss" \
        in proc.stderr, proc.stderr
    assert "that holds the tag latest-20260319." in proc.stderr, proc.stderr
    assert lines(state / "git.log") == [] and lines(state / "sudo.log") == [], proc.stdout + proc.stderr
    assert sorted(p.name for p in (tmp_path / "base").iterdir()) == [], "the build made a directory"


@pytest.mark.parametrize("repo", [REPO_URL, "/synthetic/clones/OpenRadioss"], ids=["a git URL", "a local clone"])
@pytest.mark.parametrize("arch", BUILDS)
def test_a_build_clones_the_tag_from_openradioss_repo(arch, repo, tmp_path, host_tools):
    proc, state = build(arch, tmp_path, host_tools, repo=repo)
    # Every git call, compared exactly: git-lfs's set-up, then one clone of the repository the test gave and of no
    # other (the stub clone stops the build there).
    assert lines(state / "git.log") == [
        "lfs install --skip-smudge",
        f"clone --depth=1 --branch latest-20260319 {repo} OpenRadioss",
    ], proc.stdout + proc.stderr


@pytest.mark.parametrize("model_dir", ["empty", "missing"])
@pytest.mark.parametrize("arch", LAUNCHERS)
def test_a_benchmark_with_no_model_and_no_archive_stops_before_its_run_directory(arch, model_dir, tmp_path,
                                                                                 host_tools):
    proc, state, model, base = bench(arch, tmp_path, host_tools, model_dir=model_dir)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"ERROR: MODEL_DIR ({model}) holds no neon1m model, and MODEL_ARCHIVE is not set" in proc.stderr, \
        proc.stderr
    assert not (base / "Run").exists(), sorted(p.name for p in base.iterdir())
    assert downloads(state) == [] and lines(state / "unzip.log") == [], proc.stdout + proc.stderr
    assert lines(state / "solver.log") == [], proc.stdout


@pytest.mark.parametrize("arch", LAUNCHERS)
def test_a_refused_download_stops_the_job_before_anything_is_unpacked(arch, tmp_path, host_tools):
    proc, state, model, _ = bench(arch, tmp_path, host_tools, model_dir="empty", archive=MODEL_URL)
    assert proc.returncode == 22, proc.stdout + proc.stderr
    assert "curl: (22) The requested URL returned error: 404" in proc.stdout + proc.stderr
    requests = downloads(state)
    assert requests == [f"-fL -o {model}.zip {MODEL_URL}"], requests
    words = requests[0].split()
    assert "-fL" in words and words[words.index("-o") + 1] == f"{model}.zip", requests
    assert lines(state / "unzip.log") == [] and lines(state / "solver.log") == [], proc.stdout + proc.stderr


@pytest.mark.parametrize("arch", LAUNCHERS)
def test_a_download_is_unpacked_into_model_dir(arch, tmp_path, host_tools):
    proc, state, model, _ = bench(arch, tmp_path, host_tools, model_dir="empty", archive=MODEL_URL, download="ok")
    completed(proc, state)
    requests = downloads(state)
    assert requests == [f"-fL -o {model}.zip {MODEL_URL}"], requests
    assert lines(state / "unzip.log") == [f"-q -d {model} {model}.zip"], proc.stdout
    assert not Path(f"{model}.zip").exists(), "the downloaded archive was left in place"


@pytest.mark.parametrize("archive", [None, MODEL_URL], ids=["no archive", "an archive URL"])
@pytest.mark.parametrize("arch", LAUNCHERS)
def test_a_staged_model_dir_downloads_and_unpacks_nothing(arch, archive, tmp_path, host_tools):
    proc, state, _, _ = bench(arch, tmp_path, host_tools, model_dir="staged", archive=archive)
    completed(proc, state)
    assert downloads(state) == [] and lines(state / "unzip.log") == [], proc.stdout


@pytest.mark.parametrize("model_dir", ["empty", "missing"])
@pytest.mark.parametrize("arch", LAUNCHERS)
def test_a_local_archive_is_unpacked_with_no_download(arch, model_dir, tmp_path, host_tools):
    archive = tmp_path / "archives" / "Neon1m11_2017.zip"
    archive.parent.mkdir()
    archive.write_bytes(b"synthetic archive\n")
    proc, state, model, _ = bench(arch, tmp_path, host_tools, model_dir=model_dir, archive=str(archive))
    completed(proc, state)
    assert downloads(state) == [], downloads(state)
    assert lines(state / "unzip.log") == [f"-q -d {model} {archive}"], proc.stdout
    assert archive.read_bytes() == b"synthetic archive\n", "the archive was changed"
