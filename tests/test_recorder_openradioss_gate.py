"""The OpenRadioss recorder does not record a run the engine stopped early.

OpenRadioss ends a run that reaches one of its error limits with "RUN KILLED: <reason>" and still prints NORMAL
TERMINATION, so such a run could give a record. apps/OpenRadioss/dynamodb/record-benchmark.sh now stops when
engine.log or a *0001*.out listing in the run directory holds "RUN KILLED": it prints "ERROR: <file> says the engine
stopped the run early ('RUN KILLED: <reason>'); nothing recorded.", saves no JSON and exits 1, in --dry-run too.
--help says so in a closing paragraph.

These tests run the OpenRadioss recorder with --no-put (the record is saved as a JSON file, and AWS is not called) and
with --dry-run, with the stubs of tests/recorder_harness.py. The engine outputs are written by the tests, with
synthetic values and a synthetic reason, in the layout of OpenRadioss's own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_openradioss_gate.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

KILLED = "RUN KILLED: SYNTHETIC LIMIT REACHED"
GATE_HELP = ('A run whose engine.log or *0001*.out listing in the run directory holds "RUN KILLED" (the engine '
             'stopped it early) is not recorded: the recorder prints an ERROR and exits 1, with no JSON, in every '
             'mode.')


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def write(work, name, killed=None, newline="\n"):
    """Write <work>/run/<name>, an engine output: progress lines, the line `killed` (None: none), the closing ELAPSED
    TIME line and NORMAL TERMINATION; return its path."""
    lines = [" OpenRadioss Engine", " ELAPSED TIME=        12.40 s  REMAINING TIME=        100.10 s",
             *([killed] if killed is not None else []), " ELAPSED TIME     =        13.25 s",
             "    NORMAL TERMINATION"]
    path = work / "run" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((newline.join(lines) + newline).encode())
    return path


def refused(result, path, reason=KILLED):
    assert result.returncode == 1, result.stdout + result.stderr
    message = f"ERROR: {path} says the engine stopped the run early ('{reason}'); nothing recorded."
    assert message in result.stderr.splitlines(), result.stderr
    assert result.saved() == [] and "{" not in result.stdout, result.stdout


@pytest.mark.parametrize("name", ["engine.log", "SYNTH_0001.out"])
@pytest.mark.parametrize("mode", ["--no-put", "--dry-run"])
def test_run_killed_refuses_the_run(name, mode, tmp_path, tools):
    path = write(tmp_path, name, killed=f" {KILLED}")
    refused(rh.run_recorder("OpenRadioss", tmp_path, tools, mode), path)


def test_the_reason_is_named_from_run_killed_on_without_trailing_blanks(tmp_path, tools):
    path = write(tmp_path, "engine.log", killed=f" *** {KILLED}   ", newline="\r\n")
    refused(rh.run_recorder("OpenRadioss", tmp_path, tools, "--no-put"), path)


def test_help_says_so_after_help(tmp_path, tools):
    result = rh.run(rh.recorder("OpenRadioss"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    text = " ".join(line.strip() for line in result.stdout.splitlines())
    assert GATE_HELP in text, text
    assert text.index(GATE_HELP) > text.index("Show this help."), text


def test_a_complete_run_records(tmp_path, tools):
    """Guard: an engine output with no RUN KILLED line records."""
    write(tmp_path, "engine.log")
    write(tmp_path, "SYNTH_0001.out")
    result = rh.run_recorder("OpenRadioss", tmp_path, tools, "--no-put")
    assert result.returncode == 0, result.stderr
    assert result.saved_item()["instance_type"] == "hpc7a.96xlarge"
    assert "stopped the run early" not in result.stderr, result.stderr


def test_with_no_engine_output_the_run_records(tmp_path, tools):
    """Guard: a run directory with no engine output records the values given."""
    result = rh.run_recorder("OpenRadioss", tmp_path, tools, "--no-put")
    assert result.returncode == 0, result.stderr
    assert result.saved_item()["time_to_solution_seconds"] == 100
