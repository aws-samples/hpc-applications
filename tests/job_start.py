"""Shared checks for the tests of how the job scripts are submitted and how they start (tests/test_job_start_*.py).

A job submitted with an sbatch --export list (any value but ALL or NIL, NONE included) starts with Slurm loading the
user's login environment (su - <user>) on the job's first node. That opens and closes a systemd-logind session, and
where logind removes a user's IPC objects once the user's last session has ended (RemoveIPC=yes, its default), the
user's files in /dev/shm on that node are removed about 10 seconds later, the shared memory MPI creates for the ranks
on the node among them. So:

- the examples pass their settings in the job's environment (VAR=value sbatch ...), never in an --export list:
  export_lists() finds what is left;
- a job script that starts MPI waits, at most 30 s, while systemd-logind closes such a session, before MPI starts.
  The wait's code is WAIT_CODE, the lines of apps/NAMD/x86/namd-benchmark.sbatch, under the comment WAIT_COMMENT, or
  the same lines as the body of a function in an application's lib/. find_waits() finds it in a file,
  assert_wait_placed() checks it and where it is, and run_lines() runs its own lines in bash with stub loginctl and
  sleep commands.

Every value is synthetic.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import textwrap
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")
BASH_SHEBANGS = ("#!/bin/bash", "#!/usr/bin/env bash")

# The comment above the wait in every job script, one paragraph (each script wraps it to its own width).
WAIT_COMMENT = (
    "Wait while systemd-logind closes this user's session. A job submitted with an sbatch --export list (any value "
    "but ALL or NIL, NONE included) starts with Slurm loading the user's login environment (su - <user>) on the "
    "job's first node. That opens and closes a systemd-logind session, and where logind removes a user's IPC objects "
    "once the user's last session has ended (RemoveIPC=yes, its default), it removes the user's files in /dev/shm "
    "about 10 seconds later (UserStopDelaySec), the shared memory MPI creates for the ranks on a node among them. So "
    "while logind is closing this user, the job waits, at most 30 s, before MPI starts: logind is done with the user "
    "right after that clean-up. With no such session (a job submitted without an --export list, a user with an open "
    "session or lingering), loginctl answers at once and nothing waits.")

# The wait's code: (nesting level, line), as apps/NAMD/x86/namd-benchmark.sbatch has it.
WAIT_CODE = (
    (0, "LOGIND_WAITED=0"),
    (0, "if command -v loginctl >/dev/null 2>&1; then"),
    (1, 'while [ "$(loginctl show-user "$(id -u)" -p State --value 2>/dev/null)" = closing ] '
        "&& (( LOGIND_WAITED < 60 )); do"),
    (2, "sleep 0.5"),
    (2, "LOGIND_WAITED=$(( LOGIND_WAITED + 1 ))"),
    (1, "done"),
    (1, "if (( LOGIND_WAITED > 0 )); then"),
    (2, 'echo "==> waited $(( LOGIND_WAITED / 2 )).$(( LOGIND_WAITED % 2 * 5 )) s while systemd-logind closed this '
        "user's session, before starting MPI\""),
    (1, "fi"),
    (0, "fi"),
)
WAITED = "==> waited {} s while systemd-logind closed this user's session, before starting MPI"


def wait_block(indent: str = "", unit: str = "    ", width: int = 116) -> list[str]:
    """The comment and the code, at `indent`, nested by `unit`, the comment wrapped to `width` columns."""
    comment = textwrap.wrap(WAIT_COMMENT, width=width - len(indent) - 2, break_on_hyphens=False,
                            break_long_words=False)
    return [f"{indent}# {line}" for line in comment] + [indent + unit * level + text for level, text in WAIT_CODE]


@dataclass
class Wait:
    """One wait found in a file: 0-based line indexes of its first comment line, its code's first line and its
    closing fi, and what it holds."""
    start: int
    code_start: int
    end: int
    comment: str
    code: tuple


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip(" "))]


def find_waits(text: str) -> list[Wait]:
    """Every wait in `text`: each `LOGIND_WAITED=0` line, the comment lines right above it at its indentation, and
    its lines down to the first `fi` at that indentation. Its code is given as (nesting level, text), the level from
    the first nested line's indentation."""
    lines = text.splitlines()
    found = []
    for i, line in enumerate(lines):
        if line.strip() != "LOGIND_WAITED=0":
            continue
        indent = _indent(line)
        start = i
        while start > 0 and lines[start - 1].startswith(indent + "#") and _indent(lines[start - 1]) == indent:
            start -= 1
        comment = " ".join(lines[j][len(indent):].lstrip("#").strip() for j in range(start, i))
        end = next((j for j in range(i + 1, len(lines)) if lines[j] == indent + "fi"), None)
        if end is None:
            continue
        unit = next((len(_indent(lines[j])) - len(indent) for j in range(i + 1, end)
                     if len(_indent(lines[j])) > len(indent)), 4)
        code = tuple(((len(_indent(lines[j])) - len(indent)) // max(unit, 1), lines[j].strip())
                     for j in range(i, end + 1))
        found.append(Wait(start, i, end, comment, code))
    return found


def read(path: str) -> str:
    return (REPO / path).read_text()


def first_line(text: str, pattern: str, after: int = -1) -> int | None:
    """The 0-based index of the first line after `after` that matches `pattern` (a regular expression)."""
    rx = re.compile(pattern)
    return next((i for i, line in enumerate(text.splitlines()) if i > after and rx.search(line)), None)


def logical_lines(text: str):
    """(index of its first physical line, the line with its continuation lines joined), for every line that is not a
    comment."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        first, parts = i, [lines[i]]
        while parts[-1].rstrip().endswith("\\") and i + 1 < len(lines):
            i += 1
            parts.append(lines[i])
        joined = " ".join(p.rstrip().rstrip("\\") for p in parts)
        if not joined.lstrip().startswith("#"):
            yield first, joined
        i += 1


# An MPI launcher at the start of a command: the start of the line, after `$(`, `&&`, `||`, `;`, `|`, `(` (not an
# array's `=(`) or `!`.
MPI_LAUNCHER = re.compile(r"(?:^|\$\(|&&|\|\||;|\||(?<!=)\(|!)\s*(?:time\s+)?(mpirun|mpiexec(?:\.hydra)?|srun)"
                          r"(?=\s|$)")
# What such a launch may run with no MPI in it: a shell's -c command, or one of these commands.
NOT_MPI = re.compile(r"(?:^|\s)(?:/bin/|/usr/bin/)?(?:bash|sh)\s+-c\b|(?:^|\s)(?:mkdir|hostname|true|cat|rm|ls|"
                     r"nproc|lscpu|nvidia-smi|curl|sudo|sync)\b|\s(?:--version|-V)\b")


def _unquoted(line: str) -> str:
    """`line` with the text of its quoted strings blanked out, but for the command substitutions in double quotes."""
    out, quote, depth = [], None, 0
    i = 0
    while i < len(line):
        c = line[i]
        if quote == "'":
            out.append(" ")
            quote = None if c == "'" else quote
        elif quote == '"' and depth == 0:
            if c == "\\" and i + 1 < len(line):
                out.append("  ")
                i += 1
            elif c == '"':
                out.append(c)
                quote = None
            elif line.startswith("$(", i):
                out.append("$(")
                depth, i = 1, i + 1
            else:
                out.append(" ")
        else:
            if c == "\\" and i + 1 < len(line):
                out.append(line[i:i + 2])
                i += 1
            elif c in "'\"" and depth == 0:
                out.append(c)
                quote = c
            elif depth and line.startswith("$(", i):
                out.append("$(")
                depth, i = depth + 1, i + 1
            else:
                if depth and c == "(":
                    depth += 1
                elif depth and c == ")":
                    depth -= 1
                out.append(c)
        i += 1
    return "".join(out)


def mpi_launches(text: str) -> list[int]:
    """0-based indexes of the lines that start an MPI launcher running an MPI program: a launch whose command is not a
    shell's -c, --version or one of the plain commands in NOT_MPI. Quoted text is not read but for the command
    substitutions in it."""
    found = []
    for first, line in logical_lines(text):
        bare = _unquoted(line)
        for m in MPI_LAUNCHER.finditer(bare):
            # The launch's own command: up to the first pipe, list operator, redirection or closing parenthesis.
            stop = re.search(r"[|;&<>)]", bare[m.end():])
            command = line[m.end():m.end() + stop.start()] if stop else line[m.end():]
            if not NOT_MPI.search(command):
                found.append(first)
                break
    return found


@dataclass(frozen=True)
class Launch:
    """Where a script starts MPI: `first` matches the line of its first MPI launch (the application, or the
    application's own launcher), `timer` the line that starts timing the run, when it has one, `call` the line that
    calls the wait from a lib/ (None for a wait written in the script)."""
    first: str
    timer: str | None = None
    call: str | None = None


def assert_wait_placed(path: str, launch: Launch) -> None:
    """`path` runs under bash and holds the wait once, as WAIT_CODE under WAIT_COMMENT (or a call of it,
    `launch.call`), before its first MPI launch and its timer, at the start of a command (not inside a continued
    line), with no MPI launch above it."""
    text = read(path)
    lines = text.splitlines()
    # The wait is bash ((( )) arithmetic): under a POSIX sh such as dash it would not run as written.
    assert lines[0] in BASH_SHEBANGS, f"{path}: runs under {lines[0]!r}, and the wait needs bash"
    if launch.call is None:
        waits = find_waits(text)
        assert len(waits) == 1, f"{path}: {len(waits)} waits"
        wait = waits[0]
        assert wait.comment == WAIT_COMMENT, f"{path}: the comment above the wait differs"
        assert wait.code == WAIT_CODE, f"{path}: the wait's code differs"
        at, end = wait.start, wait.end
    else:
        calls = [i for i, line in enumerate(lines) if re.search(launch.call, line)]
        assert len(calls) == 1, f"{path}: {len(calls)} calls of the wait"
        at = end = calls[0]
    assert at == 0 or not lines[at - 1].rstrip().endswith("\\"), f"{path}: the wait is inside a continued line"
    first = first_line(text, launch.first)
    assert first is not None, f"{path}: no line matches {launch.first!r}"
    assert end < first, f"{path}: the wait (line {at + 1}) is not before the first MPI launch (line {first + 1})"
    if launch.timer is not None:
        timer = first_line(text, launch.timer)
        assert timer is not None, f"{path}: no line matches {launch.timer!r}"
        assert end < timer, f"{path}: the wait (line {at + 1}) is not before the run's timer (line {timer + 1})"
    above = [i + 1 for i in mpi_launches(text) if i < at]
    assert above == [], f"{path}: MPI launches above the wait, at lines {above}"


def assert_lib_wait(path: str, function: str) -> None:
    """`path`, a lib/ file, defines `function` once, whose body is WAIT_CODE, under comment lines that hold
    WAIT_COMMENT."""
    text = read(path)
    lines = text.splitlines()
    waits = find_waits(text)
    assert len(waits) == 1, f"{path}: {len(waits)} waits"
    wait = waits[0]
    assert wait.code == WAIT_CODE, f"{path}: the wait's code differs"
    assert lines[wait.code_start - 1] == f"{function}() {{", f"{path}: the wait is not the body of {function}"
    assert lines[wait.end + 1] == "}", f"{path}: {function} holds more than the wait"
    assert [line for line in lines if re.match(rf"{function}\(\)", line)] == [f"{function}() {{"]
    above = wait.code_start - 1
    start = above
    while start > 0 and lines[start - 1].startswith("#"):
        start -= 1
    comment = " ".join(line.lstrip("#").strip() for line in lines[start:above])
    assert WAIT_COMMENT in comment, f"{path}: the comment above {function} does not hold the wait's paragraph"


def lines_from(path: str, start: str) -> list[str]:
    """The lines of `path` from the first one that matches `start` to the next `fi` at the start of a line."""
    lines = read(path).splitlines()
    at = first_line("\n".join(lines), start)
    assert at is not None, f"{path}: no line matches {start!r}"
    end = next(j for j in range(at, len(lines)) if lines[j] == "fi")
    return lines[at:end + 1]


def wait_lines(path: str) -> list[str]:
    """The wait's own lines in `path`, comment and code, as the file has them."""
    waits = find_waits(read(path))
    assert len(waits) == 1, f"{path}: {len(waits)} waits"
    return read(path).splitlines()[waits[0].start:waits[0].end + 1]


@dataclass
class Ran:
    proc: subprocess.CompletedProcess
    loginctl: list[str]
    sleeps: list[str]

    @property
    def out(self) -> list[str]:
        return self.proc.stdout.splitlines()


LOGINCTL_STUB = r"""#!/bin/bash
# Logs its arguments and answers `show-user <uid> -p State --value` as STUB_LOGIND says: none (exit 1, as for a user
# systemd-logind does not know), active, or closing:<n> (closing for its first n calls, then exit 1, as once logind
# has freed the user).
printf '%s\n' "$*" >> "${STUB_STATE}/loginctl.log"
calls=$(wc -l < "${STUB_STATE}/loginctl.log")
case "${STUB_LOGIND:-none}" in
    active) echo active; exit 0 ;;
    closing:*) [ "${calls}" -le "${STUB_LOGIND#closing:}" ] && { echo closing; exit 0; }; exit 1 ;;
    *) exit 1 ;;
esac
"""
SLEEP_STUB = """#!/bin/bash
printf '%s\\n' "$*" >> "${STUB_STATE}/sleep.log"
"""


def run_lines(lines: list[str], tmp_path: Path, logind: str = "none", loginctl: bool = True,
              prelude: str = "", env: dict | None = None) -> Ran:
    """Run `lines` (after `prelude`) in bash -euo pipefail, with a PATH of stub sleep and, when `loginctl`, stub
    loginctl, then a few of the host's tools with no other loginctl or sleep in reach, and `env` added."""
    stubs = tmp_path / "stubs"
    state = tmp_path / "state"
    for d in (stubs, state):
        d.mkdir(exist_ok=True)
    for name, body in (("sleep", SLEEP_STUB), ("loginctl", LOGINCTL_STUB)):
        if name == "loginctl" and not loginctl:
            continue
        (stubs / name).write_text(body)
        (stubs / name).chmod(0o755)
    host = tmp_path / "host"
    host.mkdir(exist_ok=True)
    for tool in ("id", "wc", "cat", "printf", "env", "dirname", "basename", "readlink", "date", "grep", "sed"):
        real = shutil.which(tool, path="/usr/bin:/bin")
        if real and not (host / tool).exists():
            (host / tool).symlink_to(real)
    script = tmp_path / "wait.sh"
    script.write_text("set -euo pipefail\n" + prelude + "\n".join(textwrap.dedent("\n".join(lines)).splitlines())
                      + "\necho \"rc=$?\"\n")
    run_env = {"PATH": f"{stubs}:{host}", "STUB_STATE": str(state), "STUB_LOGIND": logind, "HOME": str(tmp_path),
               "LC_ALL": "C", **(env or {})}
    proc = subprocess.run([BASH, "--noprofile", "--norc", str(script)], env=run_env, capture_output=True, text=True,
                          timeout=60)

    def log(name):
        f = state / f"{name}.log"
        return f.read_text().splitlines() if f.exists() else []

    return Ran(proc, log("loginctl"), log("sleep"))


QUERY = f"show-user {os.getuid()} -p State --value"
# (STUB_LOGIND, loginctl on the PATH, loginctl calls, sleep calls, the waited line or None)
WAIT_CASES = {
    "closing for 3 answers": ("closing:3", True, [QUERY] * 4, ["0.5"] * 3, WAITED.format("1.5")),
    "closing for 1 answer": ("closing:1", True, [QUERY] * 2, ["0.5"], WAITED.format("0.5")),
    "closing for 7 answers": ("closing:7", True, [QUERY] * 8, ["0.5"] * 7, WAITED.format("3.5")),
    "closing past 30 s": ("closing:1000", True, [QUERY] * 61, ["0.5"] * 60, WAITED.format("30.0")),
    "no session": ("none", True, [QUERY], [], None),
    "an open session": ("active", True, [QUERY], [], None),
    "no loginctl": ("closing:3", False, [], [], None),
}


def assert_wait_behaves(ran: Ran, case: str) -> None:
    logind, _, calls, sleeps, line = WAIT_CASES[case]
    assert ran.proc.returncode == 0, ran.proc.stdout + ran.proc.stderr
    assert ran.loginctl == calls
    assert ran.sleeps == sleeps
    assert ran.out == ([line] if line else []) + ["rc=0"]
    assert ran.proc.stderr == ""


# An sbatch --export list: any value but ALL or NIL alone.
EXPORT_LIST = re.compile(r"--export=(?!(?:ALL|NIL)(?:[\s\"'`)]|$))")
# A line that names the list as the form not to use: the pages' "Passing settings" sentence.
NAMES_THE_LIST = "With an `--export` list instead"


def export_lists(*dirs: str) -> list[str]:
    """Every line of the text files under `dirs`, as the checkout holds them (images and archives left out), that
    holds an sbatch --export list and is not the pages' sentence that names it as the form not to use."""
    found = []
    for d in dirs:
        for path in sorted((REPO / d).rglob("*")):
            if not path.is_file() or "/.git/" in str(path) or path.suffix in (".png", ".gz", ".pdf"):
                continue
            try:
                text = path.read_text()
            except UnicodeDecodeError:
                continue
            for n, line in enumerate(text.splitlines(), 1):
                if EXPORT_LIST.search(line) and NAMES_THE_LIST not in line:
                    found.append(f"{path.relative_to(REPO)}:{n}: {line.strip()}")
    return found
