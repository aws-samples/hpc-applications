"""The NAMD recorder does not record a run whose output reports an error.

A run NAMD stopped with an error could still give a record: the recorder read the last "Benchmark time:" line and the
WallClock it found, whatever else the output said. apps/NAMD/dynamodb/record-benchmark.sh now stops when namd.out in
the run directory, or the file the results were read from (another *.out or *.log with a "Benchmark time:" line),
holds a line that starts with "FATAL ERROR" or "ERROR:", NAMD's error lines: it prints "ERROR: <file> reports an
error ('<the first such line>'); nothing recorded.", saves no JSON and exits 1, in --dry-run too. A Warning: line, or
"ERROR" inside a line, does not stop it. --help says so after its namd.out paragraph.

These tests run the NAMD recorder with --no-put (the record is saved as a JSON file, and AWS is not called) and with
--dry-run, with the stubs of tests/recorder_harness.py. The output files are written by the tests, with synthetic
values, in the layout of NAMD's own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_namd_gate.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

ARGS = ("--instance-type", "hpc7a.96xlarge", "--os", "Amazon Linux 2023", "--num-cores", "192", "--num-nodes", "1",
        "--mpi", "openmpi", "--version", "1.0", "--case", "synthetic-case", "--source", "TestSuite")
RESULTS = ["Info: NAMD 9.8.7 for Linux-AVX512-MPI-smp", "Info: 456789 ATOMS",
           "Info: Benchmark time: 96 CPUs 0.1 s/step 0.625 days/ns 500 MB memory",
           "WallClock: 321.250000  CPUTime: 300.000000  Memory: 500.000000 MB"]
GATE_HELP = ('A run whose namd.out (or the file the results were read from) holds a line that starts with "FATAL '
             'ERROR" or "ERROR:" is not recorded: the recorder prints an ERROR and exits 1, with no JSON, in every '
             'mode.')


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def write(work, name, lines):
    """Write <work>/run/<name> with the given lines, and return its path."""
    path = work / "run" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    return path


def record(work, tools, *args):
    return rh.run_recorder("NAMD", work, tools, *ARGS, *args, full=False)


def refused(result, path, line):
    assert result.returncode == 1, result.stdout + result.stderr
    message = f"ERROR: {path} reports an error ('{line}'); nothing recorded."
    assert message in result.stderr.splitlines(), result.stderr
    assert result.saved() == [] and "{" not in result.stdout, result.stdout


@pytest.mark.parametrize("line", ["FATAL ERROR: synthetic error for the test", "ERROR: synthetic error for the test"])
@pytest.mark.parametrize("mode", ["--no-put", "--dry-run"])
def test_an_error_line_in_namd_out_refuses_the_run(line, mode, tmp_path, tools):
    path = write(tmp_path, "namd.out", [*RESULTS[:2], line, *RESULTS[2:]])
    refused(record(tmp_path, tools, mode), path, line)


def test_the_first_error_line_is_named(tmp_path, tools):
    path = write(tmp_path, "namd.out", [*RESULTS, "ERROR: the first synthetic error", "FATAL ERROR: the second"])
    refused(record(tmp_path, tools, "--no-put"), path, "ERROR: the first synthetic error")


def test_an_error_in_namd_out_refuses_the_results_of_another_log(tmp_path, tools):
    path = write(tmp_path, "namd.out", ["Info: NAMD 9.8.7 for Linux-AVX512-MPI-smp", "FATAL ERROR: synthetic stop"])
    write(tmp_path, "run.log", RESULTS)
    refused(record(tmp_path, tools, "--no-put"), path, "FATAL ERROR: synthetic stop")


def test_an_error_in_the_file_the_results_were_read_from_refuses_the_run(tmp_path, tools):
    path = write(tmp_path, "run.log", [*RESULTS, "ERROR: synthetic error in the log"])
    refused(record(tmp_path, tools, "--no-put"), path, "ERROR: synthetic error in the log")


def test_a_line_ending_in_a_carriage_return_is_read_without_it(tmp_path, tools):
    path = tmp_path / "run" / "namd.out"
    path.parent.mkdir(parents=True)
    path.write_bytes(("\r\n".join([*RESULTS, "FATAL ERROR: synthetic stop"]) + "\r\n").encode())
    refused(record(tmp_path, tools, "--no-put"), path, "FATAL ERROR: synthetic stop")


def test_help_says_so_after_the_namd_out_paragraph(tmp_path, tools):
    result = rh.run(rh.recorder("NAMD"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    text = " ".join(line.strip() for line in result.stdout.splitlines())
    assert GATE_HELP in text, text
    assert text.index(GATE_HELP) > text.index('"Info: TIMESTEP" (timestep_fs).'), text


@pytest.mark.parametrize("lines", [RESULTS, [*RESULTS[:2], "Warning: synthetic warning", *RESULTS[2:]],
                                   [*RESULTS[:2], "Info: SYNTHETIC ERROR: not at the start", *RESULTS[2:]]],
                         ids=["complete", "warning", "inside-a-line"])
def test_a_complete_output_records(lines, tmp_path, tools):
    """Guard: an output with no error line records, a Warning: line and ERROR inside a line included."""
    write(tmp_path, "namd.out", lines)
    result = record(tmp_path, tools, "--no-put")
    assert result.returncode == 0, result.stderr
    assert result.saved_item()["days_per_ns"] == 0.625
    assert "reports an error" not in result.stderr, result.stderr


def test_with_no_output_the_run_records(tmp_path, tools):
    """Guard: a run directory with no NAMD output records the values given."""
    result = record(tmp_path, tools, "--no-put", "--days-per-ns", "0.5")
    assert result.returncode == 0, result.stderr
    assert result.saved_item()["days_per_ns"] == 0.5
