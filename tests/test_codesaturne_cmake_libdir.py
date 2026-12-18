"""code_saturne: the builds install PT-Scotch's and HYPRE's libraries in <prefix>/lib.

Pins that the x86 and Arm build scripts' cmake_install, which builds PT-Scotch and HYPRE, gives cmake
-DCMAKE_INSTALL_LIBDIR=lib, so that both install their libraries in <prefix>/lib, where code_saturne's configure
(--with-scotch, --with-hypre-lib) and env.sh's LD_LIBRARY_PATH look for them, on every image: CMake's GNUInstallDirs
gives lib64 on Amazon Linux 2023. Each test runs a build's own cmake_install function and its own calls of it, with a
stub cmake that records its arguments and stub unpack, log and die. Every value is synthetic.
Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_codesaturne_cmake_libdir.py -q
"""
from __future__ import annotations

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
LIBRARIES = ("scotch", "hypre")

STUB_CMAKE = """#!/bin/bash
n=$(ls "$CALLS" | wc -l)
printf '%s\\n' "$@" > "$CALLS/$(printf %03d "$n")"
"""


def function_lines(path: str) -> list[str]:
    """The build's cmake_install function, from its first line to its closing brace."""
    lines = (REPO / path).read_text().splitlines()
    start = lines.index("cmake_install() {")
    return lines[start:lines.index("}", start) + 1]


def call_lines(path: str) -> list[str]:
    """The build's own cmake_install calls, each with its continuation lines."""
    out, going_on = [], False
    for line in (REPO / path).read_text().splitlines():
        if going_on or line.startswith("cmake_install "):
            out.append(line)
            going_on = line.endswith("\\")
    return out


def run(path: str, tmp_path: Path) -> list[list[str]]:
    """Runs the build's cmake_install calls with the stub cmake; returns each cmake call's arguments, in order."""
    (tmp_path / "bin").mkdir()
    (tmp_path / "calls").mkdir()
    stub = tmp_path / "bin" / "cmake"
    stub.write_text(STUB_CMAKE)
    stub.chmod(0o755)
    text = "\n".join([
        "set -eo pipefail",
        "log() { :; }",
        'die() { echo "ERROR: $*" >&2; exit 1; }',
        'unpack() { echo "${1%.tar.gz}"; }',
        f'BUILD_DIR="{tmp_path}/build" PREFIX="{tmp_path}/prefix" CC=gcc CXX=g++ FC=gfortran NPROC=2',
        'mkdir -p "$BUILD_DIR"',
        *function_lines(path),
        *call_lines(path),
        'echo "CALLS DONE"',
    ]) + "\n"
    script = tmp_path / "calls.sh"
    script.write_text(text)
    p = subprocess.run([BASH, str(script)], capture_output=True, text=True, timeout=60,
                       env={"PATH": f"{tmp_path}/bin:/usr/bin:/bin", "CALLS": str(tmp_path / "calls")})
    assert p.returncode == 0 and "CALLS DONE" in p.stdout, p.stderr
    return [f.read_text().splitlines() for f in sorted((tmp_path / "calls").iterdir())]


@pytest.mark.parametrize("path", BUILDS)
def test_cmake_install_runs_its_three_cmake_steps_for_scotch_and_hypre(path, tmp_path):
    calls = run(path, tmp_path)
    assert [c[0] for c in calls] == ["-S", "--build", "--install"] * 2
    assert [a for c in calls if c[0] == "-S" for a in c if a.startswith("-DCMAKE_INSTALL_PREFIX=")] == [
        f"-DCMAKE_INSTALL_PREFIX={tmp_path}/prefix/{name}" for name in LIBRARIES]


@pytest.mark.parametrize("library", LIBRARIES)
@pytest.mark.parametrize("path", BUILDS)
def test_the_configure_step_installs_the_libraries_in_lib(path, library, tmp_path):
    configure = [c for c in run(path, tmp_path)
                 if c[0] == "-S" and f"-DCMAKE_INSTALL_PREFIX={tmp_path}/prefix/{library}" in c]
    assert len(configure) == 1
    assert [a for a in configure[0] if a.startswith("-DCMAKE_INSTALL_LIBDIR=")] == ["-DCMAKE_INSTALL_LIBDIR=lib"]
