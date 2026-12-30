"""The GROMACS scanner's --help prints its header comment, and no code line.

scan_sweep.sh -h or --help prints its header comment, from line 2 up to the first line that is not a comment, as the
recorders' --help does: each line keeps its "# ", and the scanner ends with status 0. It printed lines 2 to 30 before,
which cut a longer header short and added the code lines after a shorter one.

These tests run the scanner, and a copy of it with a longer header, with bash. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_scan_sweep_help.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

SCANNER = rh.REPO / "apps/Gromacs/dynamodb/scan_sweep.sh"
USAGE = ("#   ./scan_sweep.sh                       # latest sweep (last 24 hours)",
         "#   ./scan_sweep.sh --since 2026-05-26    # all rows on/after the date",
         "#   ./scan_sweep.sh --raw                 # dump every matching row as JSON")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def header(text: str) -> list[str]:
    """The header comment's lines: line 2 up to the first line that is not a comment."""
    lines = []
    for line in text.splitlines()[1:]:
        if not line.startswith("#"):
            break
        lines.append(line)
    return lines


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_help_prints_the_header_and_no_code_line(flag, tmp_path, tools):
    result = rh.run(SCANNER, tmp_path, tools, flag)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == header(SCANNER.read_text()), result.stdout
    assert "set -euo pipefail" not in result.stdout and "REGION=" not in result.stdout, result.stdout


def test_a_longer_header_is_printed_whole(tmp_path, tools):
    lines = SCANNER.read_text().splitlines(keepends=True)
    copy = tmp_path / "scan_sweep.sh"
    copy.write_text(lines[0] + "".join(f"# synthetic header line {n}\n" for n in range(1, 11)) + "".join(lines[1:]))
    result = rh.run(copy, tmp_path / "copy", tools, "--help")
    assert result.returncode == 0, result.stderr
    printed = result.stdout.splitlines()
    assert printed == header(copy.read_text()) and printed[-1].startswith("# ---"), result.stdout


def test_the_usage_lines_are_printed(tmp_path, tools):
    """A guard: it holds on the previous script too."""
    result = rh.run(SCANNER, tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    for line in USAGE:
        assert line in result.stdout.splitlines(), result.stdout
