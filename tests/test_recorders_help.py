"""What each recorder's --help prints before its option list.

Each application's dynamodb/record-benchmark.sh prints, with --help, its own header comment (from line 2 to the last
line before the first line that is not a comment, each line without its leading "# "), then the option list. The
header is read from the file each time, so a header that gains or loses a line prints whole, and no code line after
it is printed.

These tests run all twelve recorders with --help, and a copy of each with one more header line, with a PATH that holds
no aws, curl, MPI or Slurm command. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_help.py -q
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

# Code lines that follow the header in every recorder.
CODE_LINES = ("set -uo pipefail", "readonly APPLICATION=")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def header(script: Path) -> str:
    """The header comment as --help prints it: line 2 up to the first line that is not a comment, '# ' stripped."""
    lines = script.read_text().splitlines()
    out = []
    for line in lines[1:]:
        if not line.startswith("#"):
            break
        out.append(re.sub(r"^# ?", "", line))
    return "".join(line + "\n" for line in out)


def before_options(stdout: str) -> str:
    """What --help prints before its option list (the header, then a blank line, then OPTIONS)."""
    index = stdout.index("\nOPTIONS\n")
    return stdout[:index]


def help_text(script: Path, work: Path, tools: Path) -> str:
    result = rh.run(script, work, tools, "--help", aws=False)
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize("app", rh.APPS)
def test_help_prints_the_header_and_no_code_line(app, tmp_path, tools):
    text = help_text(rh.recorder(app), tmp_path, tools)
    assert before_options(text) == header(rh.recorder(app))
    for code in CODE_LINES:
        assert code not in text, code


@pytest.mark.parametrize("app", rh.APPS)
def test_a_header_one_line_longer_prints_whole(app, tmp_path, tools):
    """A copy with one more line in its header prints that line and the header's last line, and still no code."""
    copy = tmp_path / "record-benchmark.sh"
    shutil.copy(rh.recorder(app), copy)
    lines = copy.read_text().splitlines(keepends=True)
    lines.insert(2, "# A synthetic line added to the header by the test.\n")
    copy.write_text("".join(lines))
    text = help_text(copy, tmp_path / "work", tools)
    assert "A synthetic line added to the header by the test." in text
    assert before_options(text) == header(copy)
    last = header(copy).splitlines()[-1]
    assert last in before_options(text)
    for code in CODE_LINES:
        assert code not in text, code
