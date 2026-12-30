"""Stubs and a runner for the tests of the benchmark recorders and the optional uploaders (tests/test_recorder*.py,
tests/test_uploaders*.py).

The twelve contribution recorders (apps/<App>/dynamodb/record-benchmark.sh) and the three optional uploaders
(Utils/record-results/Fluent-Benchmarks.sh, apps/Gromacs/dynamodb/record_to_dynamodb.sh and
apps/LAMMPS/dynamodb/record_to_dynamodb.sh) run here under bash, from a directory of the test's own, with a clean
environment: PATH holds the stubs and links to the host's commands but those in HIDDEN, through which a recorder would
otherwise reach the instance metadata, AWS, an MPI, a GPU toolkit or Slurm. HOME is a directory of the test's own. The
stubs:

* curl answers the instance metadata (IMDSv2) from a dict the test gives: the token request, then each path under
  latest/meta-data/. A path the dict does not hold is an HTTP 404: with curl's -f, exit 22 and no output; without
  it, a page and exit 0. With no dict at all, every request is a refused connection (exit 7), as off EC2.
* aws keeps DynamoDB tables in a JSON file. `dynamodb put-item --table-name T --item file://F` stores the item by its
  table's key (TABLE_KEYS: the uploaders' tables by the live tables' keys; every other table, the recorders' included,
  by record_id) and refuses an item without it (ValidationException), and a second put of a key replaces the row, as
  DynamoDB does, unless the put carries --condition-expression "attribute_not_exists(<the key's first attribute>)":
  DynamoDB then refuses it with ConditionalCheckFailedException and leaves the row as it was, and so does the stub (exit
  254, the AWS CLI's status for an error the service returns). With STUB_AWS_MODE=deny every put is refused with
  AccessDeniedException. Any other call is answered from a file the test gives (answers/<service>.<operation>.json on
  stdout, exit 0, or answers/<service>.<operation>.error on stderr, exit 254); with neither, exit 252. Like AWS CLI v2,
  the stub writes its session cache, $HOME/.aws/cli/cache/session.db, unless AWS_CLI_SESSION_ID_DISABLED is true. It
  logs every call: its arguments and the variables in LOGGED_ENV.

run_uploader() runs an uploader as its launcher does: from <work>/run, with a synthetic job's environment
(UPLOADER_ENV) and RECORDER_SYSROOT an empty directory, <work>/sysroot, where a test puts the node's files, and, for
Fluent, a hostfile and the benchmark's output (FLUENT_OUT).

Every value is synthetic, and nothing reaches AWS or the network.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")

APPS = ("AnsysMechanical", "CFX", "Fluent", "Gromacs", "LAMMPS", "LS-Dyna", "NAMD", "OpenFoam", "OpenRadioss",
        "Optistruct", "StarCCM", "WRF")
UPLOADERS = {
    "fluent": REPO / "Utils" / "record-results" / "Fluent-Benchmarks.sh",
    "gromacs": REPO / "apps" / "Gromacs" / "dynamodb" / "record_to_dynamodb.sh",
    "lammps": REPO / "apps" / "LAMMPS" / "dynamodb" / "record_to_dynamodb.sh",
}

# A run described in full, so that no recorder needs Slurm, the instance metadata or an MPI. Synthetic values.
RUN_ARGS = ("--instance-type", "hpc7a.96xlarge", "--os", "Amazon Linux 2023", "--num-cores", "192",
            "--num-nodes", "1", "--mpi", "openmpi", "--version", "1.0", "--case", "synthetic-case",
            "--time-to-solution", "100", "--source", "TestSuite")
# The attribute each recorder keeps the time given (--time-to-solution) under: the record's time,
# time_to_solution_seconds, but for NAMD's, whose time is 86,400 x days/ns and which keeps a time given (NAMD's
# WallClock) as wallclock_seconds.
GIVEN_TIME_ATTRIBUTES = {"NAMD": "wallclock_seconds"}

# Host commands the scripts must not find: the stubs stand in for aws and curl, and the scripts read versions and
# counts from these commands when they are on the PATH.
HIDDEN = frozenset({"aws", "aws_completer", "curl", "mpirun", "mpiexec", "fi_info", "ompi_info", "nvcc",
                    "nvidia-smi", "srun", "sbatch", "scontrol", "squeue", "sinfo", "sacct"})

# The variables the stub aws logs with each call.
LOGGED_ENV = ("AWS_CLI_SESSION_ID_DISABLED", "AWS_REGION", "AWS_DEFAULT_REGION")

CONDITION = "attribute_not_exists(record_id)"

# The key of each table an uploader writes, as the live tables have it, and each uploader's table. Every other table,
# the recorders' included, is keyed by record_id.
TABLE_KEYS = {"Fluent_Benchmarks": ("working_dir",), "Gromacs_Benchmarks": ("job_id", "config"),
              "LAMMPS_Benchmarks": ("job_id", "config")}
UPLOADER_TABLES = {"fluent": "Fluent_Benchmarks", "gromacs": "Gromacs_Benchmarks", "lammps": "LAMMPS_Benchmarks"}

CURL_STUB = r'''#!{python}
"""Stub curl: the instance metadata from STUB_IMDS (a JSON dict), every request logged to STUB_CURL_LOG."""
import json, os, re, sys
args = sys.argv[1:]
with open(os.environ["STUB_CURL_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
imds = os.environ.get("STUB_IMDS")
if not imds:
    sys.exit(7)
answers = json.load(open(imds))
fail_on_http_error = any(a == "--fail" or re.fullmatch(r"-[A-Za-z]*f[A-Za-z]*", a) for a in args)
urls = [a for a in args if a.startswith("http://169.254.169.254/")]
url = urls[-1] if urls else ""
if url.endswith("/latest/api/token"):
    sys.stdout.write("stub-token")
    sys.exit(0)
prefix = "http://169.254.169.254/latest/meta-data/"
key = url[len(prefix):] if url.startswith(prefix) else None
if key is not None and key in answers:
    sys.stdout.write(str(answers[key]))
    sys.exit(0)
if fail_on_http_error:
    sys.exit(22)
sys.stdout.write("<?xml version=\"1.0\"?><html><body>404 - Not Found</body></html>")
sys.exit(0)
'''

AWS_STUB = r'''#!{python}
"""Stub aws: DynamoDB tables kept in STUB_AWS_STATE/tables.json, every call logged to STUB_AWS_STATE/calls.jsonl."""
import json, os, sys
from pathlib import Path
state = Path(os.environ["STUB_AWS_STATE"])
args = sys.argv[1:]
with open(state / "calls.jsonl", "a") as log:
    log.write(json.dumps({{"args": args, "env": {{k: os.environ.get(k) for k in {logged_env!r}}}}}) + "\n")
if os.environ.get("AWS_CLI_SESSION_ID_DISABLED", "").lower() != "true":
    cache = Path(os.environ.get("HOME", "/nonexistent")) / ".aws" / "cli" / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "session.db").write_text("stub session id\n")
words, opts, i = [], {{}}, 0
while i < len(args):
    a = args[i]
    if a.startswith("--"):
        if i + 1 < len(args) and not args[i + 1].startswith("--"):
            opts[a[2:]] = args[i + 1]
            i += 2
        else:
            opts[a[2:]] = True
            i += 1
    else:
        words.append(a)
        i += 1
service, operation = (words + ["", ""])[:2]
def fail(code, message, operation_name):
    sys.stderr.write("\nAn error occurred (%s) when calling the %s operation: %s\n" % (code, operation_name, message))
    sys.exit(254)
if (service, operation) == ("dynamodb", "put-item"):
    if os.environ.get("STUB_AWS_MODE") == "deny":
        fail("AccessDeniedException", "User is not authorized to perform: dynamodb:PutItem", "PutItem")
    item_arg = str(opts.get("item", ""))
    item = json.loads(Path(item_arg[len("file://"):]).read_text() if item_arg.startswith("file://") else item_arg)
    table = str(opts.get("table-name", ""))
    keys = {table_keys!r}.get(table, ("record_id",))
    missing = [k for k in keys if k not in item]
    if missing:
        fail("ValidationException", "One or more parameter values were invalid: Missing the key %s in the item"
             % missing[0], "PutItem")
    key = "|".join(str(next(iter(item[k].values()))) for k in keys)
    tables_file = state / "tables.json"
    tables = json.loads(tables_file.read_text()) if tables_file.exists() else {{}}
    rows = tables.setdefault(table, {{}})
    condition = opts.get("condition-expression")
    known = "attribute_not_exists(%s)" % keys[0]
    if condition is not None and condition != known:
        fail("ValidationException", "the stub knows only the condition %s" % known, "PutItem")
    if condition is not None and key in rows:
        fail("ConditionalCheckFailedException", "The conditional request failed", "PutItem")
    rows[key] = item
    tables_file.write_text(json.dumps(tables, indent=1, sort_keys=True))
    sys.exit(0)
answers = state / "answers"
if (answers / ("%s.%s.json" % (service, operation))).exists():
    sys.stdout.write((answers / ("%s.%s.json" % (service, operation))).read_text())
    sys.exit(0)
if (answers / ("%s.%s.error" % (service, operation))).exists():
    sys.stderr.write((answers / ("%s.%s.error" % (service, operation))).read_text())
    sys.exit(254)
sys.stderr.write("stub aws: no answer for %s %s\n" % (service, operation))
sys.exit(252)
'''


def recorder(app: str) -> Path:
    return REPO / "apps" / app / "dynamodb" / "record-benchmark.sh"


def host_tools(directory: Path) -> Path:
    """A directory of links to the host's commands, without the HIDDEN ones."""
    directory.mkdir(parents=True, exist_ok=True)
    for entry_dir in os.environ.get("PATH", "").split(os.pathsep):
        try:
            entries = list(os.scandir(entry_dir or "."))
        except OSError:
            continue
        for entry in entries:
            link = directory / entry.name
            if entry.name in HIDDEN or link.is_symlink() or link.exists():
                continue
            try:
                if entry.is_file() and os.access(entry.path, os.X_OK):
                    link.symlink_to(entry.path)
            except OSError:
                continue
    return directory


def write_executable(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(0o755)
    return path


class Stubs:
    """The stub commands of one run, in <work>/stubs, and their state in <work>/stub-state."""

    def __init__(self, work: Path, imds: dict | None = None, aws: bool = True, aws_mode: str = "table"):
        self.dir = work / "stubs"
        self.state = work / "stub-state"
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.state / "answers").mkdir(parents=True, exist_ok=True)
        self.curl_log = self.state / "curl-calls.jsonl"
        self.curl_log.touch()
        self.imds_file = None
        if imds is not None:
            self.imds_file = self.state / "imds.json"
            self.imds_file.write_text(json.dumps(imds))
        write_executable(self.dir / "curl", CURL_STUB.format(python=sys.executable))
        self.aws_mode = aws_mode
        if aws:
            write_executable(self.dir / "aws", AWS_STUB.format(python=sys.executable, logged_env=LOGGED_ENV,
                                                               table_keys=TABLE_KEYS))

    def tool(self, name: str, script: str) -> Path:
        """Add a stub command (a shell script) to the stubs' directory."""
        return write_executable(self.dir / name, "#!/bin/sh\n" + script)

    def answer(self, service: str, operation: str, text: str, error: bool = False) -> None:
        """What the stub aws answers to another call: text on stdout (exit 0), or on stderr (exit 254)."""
        (self.state / "answers" / f"{service}.{operation}.{'error' if error else 'json'}").write_text(text)

    def env(self) -> dict:
        env = {"STUB_CURL_LOG": str(self.curl_log), "STUB_AWS_STATE": str(self.state), "STUB_AWS_MODE": self.aws_mode}
        if self.imds_file is not None:
            env["STUB_IMDS"] = str(self.imds_file)
        return env

    def aws_calls(self) -> list[dict]:
        log = self.state / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def curl_calls(self) -> list[list[str]]:
        return [json.loads(line) for line in self.curl_log.read_text().splitlines()]

    def tables(self) -> dict:
        tables_file = self.state / "tables.json"
        return json.loads(tables_file.read_text()) if tables_file.exists() else {}

    def rows(self, table: str | None = None) -> dict:
        """The rows of one table (the only one when no name is given), by their key (the record_id, or a TABLE_KEYS
        table's key values joined by |), as plain values."""
        tables = self.tables()
        if table is None:
            assert len(tables) <= 1, sorted(tables)
            table = next(iter(tables), None)
        return {key: plain(item) for key, item in tables.get(table, {}).items()}


@dataclass
class Result:
    proc: subprocess.CompletedProcess
    work: Path
    out: Path
    home: Path
    stubs: Stubs

    @property
    def returncode(self) -> int:
        return self.proc.returncode

    @property
    def stdout(self) -> str:
        return self.proc.stdout

    @property
    def stderr(self) -> str:
        return self.proc.stderr

    def saved(self) -> list[Path]:
        return sorted(self.out.glob("*.json")) if self.out.exists() else []

    def saved_item(self) -> dict:
        """The one JSON record the run saved, as plain values."""
        files = self.saved()
        assert len(files) == 1, (files, self.stderr)
        return plain(json.loads(files[0].read_text()))

    def dry_run_item(self) -> dict:
        return dry_run_item(self.stdout)


def run(script: Path, work: Path, tools: Path, *args: str, imds: dict | None = None, aws: bool = True,
        aws_mode: str = "table", env: dict | None = None, stubs: Stubs | None = None, timeout: int = 120) -> Result:
    """Run `script` under bash from <work>/run, with HOME <work>/home and the stubs first on the PATH."""
    work.mkdir(parents=True, exist_ok=True)
    stubs = stubs or Stubs(work, imds=imds, aws=aws, aws_mode=aws_mode)
    home, run_dir, out = work / "home", work / "run", work / "out"
    home.mkdir(exist_ok=True)
    run_dir.mkdir(exist_ok=True)
    full_env = {"PATH": f"{stubs.dir}{os.pathsep}{tools}", "HOME": str(home), "LC_ALL": "C", **stubs.env(),
                **(env or {})}
    proc = subprocess.run([BASH, str(script), *args], cwd=run_dir, env=full_env, capture_output=True, text=True,
                          errors="replace", timeout=timeout)
    return Result(proc=proc, work=work, out=out, home=home, stubs=stubs)


def run_recorder(app: str, work: Path, tools: Path, *extra: str, full: bool = True, **kwargs) -> Result:
    """Run one recorder with the synthetic run description (unless full=False), --run-dir <work>/run and
    --out <work>/out, then the extra arguments."""
    args = [*(RUN_ARGS if full else ()), "--run-dir", str(work / "run"), "--out", str(work / "out"), *extra]
    return run(recorder(app), work, tools, *args, **kwargs)


# A synthetic job for each uploader: the variables its launcher exports (the GROMACS and LAMMPS benchmark scripts'
# DynamoDB blocks), or that a Fluent job sets before it runs the Fluent uploader. run_uploader() adds the run
# directory (WORKDIR; Fluent's workdir) and RECORDER_SYSROOT.
FLUENT_CASE = "synthetic_case"
UPLOADER_ENV = {
    "fluent": {"benchmark_name": FLUENT_CASE, "instanceType": "hpc7a.96xlarge", "FLUENT_ARCH": "lnamd64",
               "fluentversion": "v261", "libfabric_version": "2.4.0", "SLURM_JOB_ID": "1001", "SLURM_NPROCS": "192",
               "SLURM_JOB_NUM_NODES": "1"},
    "gromacs": {"SLURM_JOB_ID": "1001", "SLURM_JOB_NUM_NODES": "1", "SLURM_CLUSTER_NAME": "synthetic",
                "MODEL": "benchMEM", "NRANK_TOTAL": "192", "NRANK_PER_NODE": "192", "THREADS_PER_RANK": "1",
                "INSTANCE_TYPE": "hpc7a.96xlarge", "REGION": "us-east-2", "GROMACS_TAG": "v2024.4",
                "MPI_STACK": "openmpi-4", "MPI_VERSION": "4.1.7", "LIBFABRIC_VERSION": "2.4.0", "EFA_VERSION": "201.0",
                "KERNEL_VERSION": "6.12.0", "OS_PRETTY": "Amazon Linux 2023", "PC_VERSION": "3.16.3",
                "ATOMS": "81743", "LOOP_STEPS": "10000", "NS_PER_DAY": "100.5", "HOUR_PER_NS": "0.239",
                "WALL_TIME": "120.5"},
    "lammps": {"SLURM_JOB_ID": "1001", "SLURM_JOB_NUM_NODES": "1", "SLURM_CLUSTER_NAME": "synthetic", "MODEL": "lj",
               "SCALE": "8", "NRANK_TOTAL": "192", "NRANK_PER_NODE": "192", "THREADS_PER_RANK": "1",
               "INSTANCE_TYPE": "hpc7a.96xlarge", "REGION": "us-east-2", "LAMMPS_TAG": "stable_2Aug2023_update3",
               "MPI_STACK": "openmpi-4", "ATOMS": "2048000", "LOOP_STEPS": "15000", "LOOP_TIME": "100.5",
               "TIMESTEPS_PER_SEC": "149.25", "ATOM_STEPS_PER_SEC": "305664000", "WALL_TIME": "105.5"},
}

# The Fluent benchmark's output (<case>-<cores>.out), with every line the Fluent uploader reads.
FLUENT_OUT = ("  Read case time                  =    12.5\n"
              "  Read data time                  =    3.25\n"
              "  Solver wall time per iteration  =    0.875 sec\n"
              "  Solver speed                    =    98.75\n"
              "  Solver rating                   =    1000.0\n")


def run_uploader(name: str, work: Path, tools: Path, *args: str, env: dict | None = None,
                 fluent_out: str | None = FLUENT_OUT, script: Path | None = None, **kwargs) -> Result:
    """Run one uploader (UPLOADERS[name]) as its launcher does: from <work>/run, with UPLOADER_ENV[name], the run
    directory as WORKDIR (Fluent's workdir) and RECORDER_SYSROOT an empty directory, <work>/sysroot, where a test
    puts the node's files; for Fluent, <work>/run also holds a hostfile and the benchmark's output, fluent_out (none
    when it is None). env adds to that environment, and a None value leaves that variable unset. script, when given,
    runs instead of the uploader (a job that sources it, say), with the same environment and args."""
    run_dir, sysroot = work / "run", work / "sysroot"
    run_dir.mkdir(parents=True, exist_ok=True)
    sysroot.mkdir(exist_ok=True)
    full = {**UPLOADER_ENV[name], ("workdir" if name == "fluent" else "WORKDIR"): str(run_dir),
            "RECORDER_SYSROOT": str(sysroot)}
    if name == "fluent":
        (run_dir / "hostfile").write_text("node-1\n")
        if fluent_out is not None:
            (run_dir / f"{FLUENT_CASE}-192.out").write_text(fluent_out)
    for variable, value in (env or {}).items():
        if value is None:
            full.pop(variable, None)
        else:
            full[variable] = value
    return run(script or UPLOADERS[name], work, tools, *args, env=full, **kwargs)


def uploader_json(name: str, work: Path) -> Path:
    """The JSON an uploader writes in <work>/run: Fluent's <case>.json, the others' dynamodb_record.json."""
    return work / "run" / (f"{FLUENT_CASE}.json" if name == "fluent" else "dynamodb_record.json")


def uploader_item(name: str, work: Path) -> dict:
    """The record an uploader wrote, as plain values."""
    return plain(json.loads(uploader_json(name, work).read_text()))


def given_time_attribute(app: str) -> str:
    """The attribute <app>'s recorder keeps the time given (--time-to-solution) under: GIVEN_TIME_ATTRIBUTES."""
    return GIVEN_TIME_ATTRIBUTES.get(app, "time_to_solution_seconds")


def plain(value):
    """DynamoDB JSON to plain values: S to str, N to int or float, BOOL to bool, NULL to None, L to list, M to dict."""
    if isinstance(value, dict) and len(value) == 1:
        (kind, inner), = value.items()
        if kind == "S":
            return inner
        if kind == "N":
            number = float(inner)
            return int(number) if number.is_integer() and "." not in inner and "e" not in inner.lower() else number
        if kind == "BOOL":
            return bool(inner)
        if kind == "NULL":
            return None
        if kind == "L":
            return [plain(v) for v in inner]
        if kind == "M":
            return {k: plain(v) for k, v in inner.items()}
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return value


def dry_run_item(stdout: str) -> dict:
    """The item a --dry-run prints after its '# DRY RUN' line, as plain values."""
    lines = stdout.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("{"))
    return plain(json.loads("\n".join(lines[start:])))


def raw_item(path: Path) -> dict:
    """A saved record as DynamoDB JSON (to check the types: {"N": ...}, {"S": ...}, {"BOOL": ...})."""
    return json.loads(path.read_text())
