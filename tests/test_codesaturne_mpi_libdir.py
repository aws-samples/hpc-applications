"""code_saturne: the jobs take Open MPI's libraries from lib, or from lib64 where lib holds no libmpi.so.

Pins that the x86 and Arm build scripts link against $MPI_HOME/lib when it holds libmpi.so and against
$MPI_HOME/lib64 otherwise (Open MPI 5's directory on Amazon Linux 2023), in LDFLAGS and its rpath, and that the
build and benchmark scripts' ldd checks accept the libmpi of that directory and refuse one from elsewhere. Each test
runs a script's own lines (its MPI_LIB lines, the build's LDFLAGS line, its ldd check) with MPI_HOME a stub
directory and a stub ldd output. Every value is synthetic.
Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_codesaturne_mpi_libdir.py -q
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

BUILDS = (
    "apps/CodeSaturne/x86/build_code_saturne_9.2.sbatch",
    "apps/CodeSaturne/Arm/build_code_saturne_9.2_arm.sbatch",
)
BENCHMARKS = (
    "apps/CodeSaturne/x86/code_saturne-benchmark.sbatch",
    "apps/CodeSaturne/Arm/code_saturne-benchmark.sbatch",
)

# Each stub Open MPI: the directories that hold libmpi.so, the directories that exist without it, and the
# directory the scripts take. "lib" is the layout of the published runs; "lib64" is Amazon Linux 2023's.
LAYOUTS = {
    "lib": (("lib",), (), "lib"),
    "lib64": (("lib64",), (), "lib64"),
    "lib-without-libmpi": (("lib64",), ("lib",), "lib64"),
}
ELSEWHERE = "/usr/lib64/openmpi/lib/libmpi.so.40"


def script_lines(path: str, pattern: str, count: int | None = None) -> list[str]:
    lines = [line for line in (REPO / path).read_text().splitlines() if re.match(pattern, line)]
    if count is not None:
        assert len(lines) == count, f"{path}: {count} line(s) matching {pattern!r}"
    return lines


def snippet(path: str) -> list[str]:
    """The script's MPI_LIB lines, its LDFLAGS line (builds only) and its ldd check on libmpi."""
    out = script_lines(path, r"MPI_LIB=")
    if path in BUILDS:
        out += script_lines(path, r"export LDFLAGS=", 1) + ['echo "LDFLAGS=$LDFLAGS"']
    return out + script_lines(path, r'grep -q "[^"]*/libmpi" ', 1)


def stub_open_mpi(tmp_path: Path, layout: str) -> tuple[Path, str]:
    holds, empty, takes = LAYOUTS[layout]
    home = tmp_path / "openmpi5"
    for d in holds:
        (home / d).mkdir(parents=True)
        (home / d / "libmpi.so").write_text("")
    for d in empty:
        (home / d).mkdir(parents=True)
    return home, takes


def run(path: str, tmp_path: Path, home: Path, libmpi: str) -> subprocess.CompletedProcess:
    (tmp_path / "ldd.txt").write_text(
        "\tlinux-vdso.so.1 (0x0000ffff00000000)\n"
        f"\tlibmpi.so.40 => {libmpi} (0x0000ffff00010000)\n"
        "\tlibc.so.6 => /lib64/libc.so.6 (0x0000ffff00020000)\n")
    text = "\n".join([
        "set -eo pipefail",
        'die() { echo "ERROR: $*" >&2; exit 1; }',
        f'MPI_HOME="{home}" BUILD_DIR="{tmp_path}" RD="{tmp_path}" lib="{tmp_path}/libsaturne.so"',
        *snippet(path),
        'echo "CHECK PASSED"',
    ]) + "\n"
    script = tmp_path / "snippet.sh"
    script.write_text(text)
    return subprocess.run([BASH, str(script)], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin"}, timeout=60)


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("path", BUILDS)
def test_the_build_links_open_mpi_from_the_directory_that_holds_libmpi(path, layout, tmp_path):
    home, takes = stub_open_mpi(tmp_path, layout)
    p = run(path, tmp_path, home, f"{home}/{takes}/libmpi.so.40")
    assert p.returncode == 0, p.stderr
    assert f"LDFLAGS=-L{home}/{takes} -Wl,-rpath,{home}/{takes} -lmpi" in p.stdout.splitlines()


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("path", BUILDS + BENCHMARKS)
def test_the_ldd_check_accepts_the_libmpi_of_that_directory(path, layout, tmp_path):
    home, takes = stub_open_mpi(tmp_path, layout)
    p = run(path, tmp_path, home, f"{home}/{takes}/libmpi.so.40")
    assert p.returncode == 0, p.stderr
    assert "CHECK PASSED" in p.stdout


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("path", BUILDS + BENCHMARKS)
def test_the_ldd_check_refuses_a_libmpi_from_elsewhere(path, layout, tmp_path):
    home, _ = stub_open_mpi(tmp_path, layout)
    p = run(path, tmp_path, home, ELSEWHERE)
    assert p.returncode == 1
    assert "does not link" in p.stderr and "CHECK PASSED" not in p.stdout
