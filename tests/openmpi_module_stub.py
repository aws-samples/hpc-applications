"""A stub of the module command that offers given Open MPI versions, for the tests of the scripts that load Open MPI.

The tests run a build or launcher script under bash with this stub in place of Environment Modules' `module`
command: a shell function in a file that bash reads at start-up (BASH_ENV), so the script and every bash it starts
have it. The stub:

  * loads (`module load`, `module add`) only the modules it is told the node has, each named exactly or as
    <name>/<version>. A name the node does not have gets Environment Modules' message, "ERROR: Unable to locate a
    modulefile for '<name>'", on stderr and status 1; the call's other names are still loaded;
  * appends each module it loads, by its full name, to LOADEDMODULES (colon-separated, in load order), and for an
    openmpi or openmpi5 module puts that version's stub MPI commands first on PATH. `module purge` empties
    LOADEDMODULES, and `module unload <name>` takes <name> and <name>/<version> out of it;
  * logs each call to the file ModuleStub.calls() reads, one line each: the subcommand, then its arguments;
  * does nothing, with status 0, for any other subcommand.

The stub MPI commands answer as Open MPI's own do, with their version: `mpirun --version` prints "mpirun (Open MPI)
<version>", `mpicc --showme:version` "mpicc: Open MPI <version> (Language: C)", and `mpicxx --showme:version`
"mpicxx: Open MPI <version> (Language: C++)". Any other call prints nothing and exits 0.

Two sets of module names stand for two nodes: NAMES_UNTIL_NOW holds the Open MPI versions the scripts named until
now, OTHER_NAMES another release of each series. Every name is test data.

Also here, for the same tests: a directory of the host's commands without the ones a test hides (host_tools),
stubs written to a directory (write_stubs), and the Open MPI module names a script's text gives
(open_mpi_module_names).
"""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

# The Open MPI modules of two stub nodes, and the libfabric module the scripts load beside them.
NAMES_UNTIL_NOW = ("openmpi/4.1.7", "openmpi5/5.0.9amzn1", "libfabric-aws")
OTHER_NAMES = ("openmpi/4.1.8", "openmpi5/5.0.9", "libfabric-aws")
NODES = {"names until now": NAMES_UNTIL_NOW, "other names": OTHER_NAMES}

# Open MPI's two module names: openmpi (Open MPI 4) and openmpi5.
SERIES = ("openmpi", "openmpi5")

MODULE_FUNCTION = r"""# A stub of Environment Modules' module command (tests/openmpi_module_stub.py).
# STUB_MODULES: the modules this node has, colon-separated; STUB_MODULE_LOG: the file each call is logged to;
# STUB_MPI_ROOT: the directory of the stub MPI commands, one <series>-<version>/bin directory for each Open MPI module.
module() {
    local sub="${1:-}" rc=0 name m found rest
    if [ $# -gt 0 ]; then shift; fi
    printf '%s\n' "${sub}${*:+ $*}" >> "${STUB_MODULE_LOG:-/dev/null}"
    case "${sub}" in
        load|add)
            for name in "$@"; do
                found=""
                rest="${STUB_MODULES:-}:"
                while [ -n "${rest}" ]; do
                    m="${rest%%:*}"; rest="${rest#*:}"
                    case "${m}" in "${name}"|"${name}"/*) found="${m}"; break ;; esac
                done
                if [ -z "${found}" ]; then
                    echo "ERROR: Unable to locate a modulefile for '${name}'" >&2
                    rc=1
                    continue
                fi
                LOADEDMODULES="${LOADEDMODULES:+${LOADEDMODULES}:}${found}"
                export LOADEDMODULES
                case "${found}" in
                    openmpi/*|openmpi5/*)
                        PATH="${STUB_MPI_ROOT:-}/${found%%/*}-${found#*/}/bin:${PATH}"
                        export PATH ;;
                esac
            done
            return "${rc}" ;;
        purge)
            LOADEDMODULES=""
            export LOADEDMODULES
            return 0 ;;
        unload|rm)
            for name in "$@"; do
                rest="${LOADEDMODULES:-}:"
                LOADEDMODULES=""
                while [ -n "${rest}" ]; do
                    m="${rest%%:*}"; rest="${rest#*:}"
                    case "${m}" in
                        ""|"${name}"|"${name}"/*) ;;
                        *) LOADEDMODULES="${LOADEDMODULES:+${LOADEDMODULES}:}${m}" ;;
                    esac
                done
            done
            export LOADEDMODULES
            return 0 ;;
        *)
            return 0 ;;
    esac
}
"""

# One stub MPI command; @COMMAND@, @VERSION@ and @LANGUAGE@ are filled in for each.
MPI_COMMAND = r"""#!/bin/bash
case "${1:-}" in
    --version)
        if [ "@COMMAND@" = mpirun ]; then echo "mpirun (Open MPI) @VERSION@"; else echo "@COMMAND@ (GCC) stub"; fi ;;
    --showme:version)
        echo "@COMMAND@: Open MPI @VERSION@ (Language: @LANGUAGE@)" ;;
esac
exit 0
"""
MPI_COMMANDS = {"mpirun": "C", "mpicc": "C", "mpicxx": "C++", "mpifort": "Fortran"}


def series_of(name: str) -> str:
    """The module's name without its version: openmpi for openmpi/4.1.8."""
    return name.split("/", 1)[0]


def version_of(name: str) -> str:
    """The module's version: 4.1.8 for openmpi/4.1.8, and an empty string for a name without one."""
    return name.split("/", 1)[1] if "/" in name else ""


@dataclass(frozen=True)
class ModuleStub:
    """The stub of one node, written to `directory`, which offers the modules `names`."""
    directory: Path
    names: tuple[str, ...]

    @property
    def function_file(self) -> Path:
        return self.directory / "module-function.bash"

    @property
    def log(self) -> Path:
        return self.directory / "module-calls.log"

    @property
    def env(self) -> dict[str, str]:
        """The variables to add to the script's environment."""
        return {"BASH_ENV": str(self.function_file), "STUB_MODULES": ":".join(self.names),
                "STUB_MODULE_LOG": str(self.log), "STUB_MPI_ROOT": str(self.directory / "mpi")}

    def calls(self) -> list[str]:
        """Each call of the stub, in order: the subcommand, then its arguments."""
        return self.log.read_text().splitlines() if self.log.exists() else []

    def name(self, series: str) -> str:
        """The node's module of an Open MPI series, for example openmpi/4.1.8 for openmpi."""
        (name,) = [n for n in self.names if series_of(n) == series]
        return name

    def mpi_root(self, series: str) -> Path:
        """The stub install of the node's Open MPI of a series: its bin directory holds the stub MPI commands."""
        name = self.name(series)
        return self.directory / "mpi" / f"{series_of(name)}-{version_of(name)}"


def module_stub(directory: Path, names: Iterable[str]) -> ModuleStub:
    """Write the stub of a node with the modules `names` into `directory` (made if missing): the function's file,
    the stub MPI commands of each Open MPI module, and an empty call log."""
    stub = ModuleStub(Path(directory), tuple(names))
    stub.directory.mkdir(parents=True, exist_ok=True)
    stub.function_file.write_text(MODULE_FUNCTION)
    stub.log.write_text("")
    for name in stub.names:
        if series_of(name) in SERIES and version_of(name):
            commands = {command: MPI_COMMAND.replace("@COMMAND@", command).replace("@LANGUAGE@", language)
                        .replace("@VERSION@", version_of(name)) for command, language in MPI_COMMANDS.items()}
            write_stubs(stub.mpi_root(series_of(name)) / "bin", commands)
    return stub


def write_stubs(directory: Path, stubs: dict[str, str]) -> None:
    """Write each stub as an executable file of `directory` (made if missing)."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in stubs.items():
        (directory / name).write_text(text)
        (directory / name).chmod(0o755)


def host_tools(directory: Path, hidden: Iterable[str]) -> Path:
    """A directory of links to the commands on the host's PATH, without the `hidden` ones, which a test's stubs
    stand in for or which the script must not find. Returns `directory` (made if missing)."""
    directory.mkdir(parents=True, exist_ok=True)
    hidden = frozenset(hidden)
    for entry_dir in os.environ.get("PATH", "").split(os.pathsep):
        try:
            entries = list(os.scandir(entry_dir or "."))
        except OSError:
            continue
        for entry in entries:
            link = directory / entry.name
            if entry.name in hidden or link.is_symlink():
                continue
            try:
                if entry.is_file() and os.access(entry.path, os.X_OK):
                    link.symlink_to(entry.path)
            except OSError:
                continue
    return directory


MODULE_LINE = re.compile(r"^\s*module\s+(?:load|add)\s+(?P<args>.*)$")
ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?(?:OMPI_MODULE|OPENMPI_MODULE)=(?P<value>\S+)")
DEFAULT = re.compile(r"^\$\{(?:OMPI_MODULE|OPENMPI_MODULE):-(?P<default>[^}]*)\}$")
SEPARATORS = ("||", "&&", ";", "|", "&")


def open_mpi_module_names(text: str) -> list[tuple[int, str]]:
    """The Open MPI module names a script's text gives, as (line number, name), in order: each argument of a
    `module load` or `module add` line that names openmpi or openmpi5 (an argument with a variable in it is left
    out: its value comes from an assignment), and the value of each OMPI_MODULE= or OPENMPI_MODULE= assignment (for
    ${OPENMPI_MODULE:-<default>}, the default). The arguments end at a comment, a redirection or a command separator;
    lines that are comments give nothing."""
    names = []
    for number, line in enumerate(text.splitlines(), 1):
        match = MODULE_LINE.match(line)
        if match:
            for token in shlex.split(match.group("args"), comments=True):
                if token in SEPARATORS or ">" in token or "<" in token:
                    break
                if "$" not in token and series_of(token) in SERIES:
                    names.append((number, token))
            continue
        match = ASSIGNMENT.match(line)
        if match:
            (value,) = shlex.split(match.group("value"))
            default = DEFAULT.match(value)
            names.append((number, default.group("default") if default else value))
    return names
