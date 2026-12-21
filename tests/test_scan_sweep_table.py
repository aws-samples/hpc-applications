"""The GROMACS scanner prints its table on the Python of an Amazon Linux 2023 node (3.9).
scan_sweep.sh pipes the rows to an embedded Python program that prints one header line and one line per instance type,
node count and model. Its header was an f-string whose replacement fields held escaped quotes, which Python before
3.12 refuses ("f-string expression part cannot include a backslash"), so on Python 3.9, 3.10 and 3.11 the scanner
printed a SyntaxError and no table. These tests run the scanner with the stub aws answering the scan, and python3 the
interpreter running the tests; and check that no f-string of the program holds a backslash in a replacement field,
which also holds where the tests run on Python 3.12 or later. Every value is synthetic.
Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_scan_sweep_table.py -q
"""
from __future__ import annotations
import json
import re
import sys
import pytest
import recorder_harness as rh
pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")
SCANNER = rh.REPO / "apps/Gromacs/dynamodb/scan_sweep.sh"
HEADER = "%-20s%6s%14s%34s%20s" % ("instance", "nodes", "model", "ns_per_day_replicates", "mean_ns_per_day")
ITEMS = {"Items": [
    {"instance_type": {"S": "m7a.48xlarge"}, "nodes": {"N": "2"}, "model": {"S": "benchMEM"},
     "ns_per_day": {"N": "100.5"}, "timestamp": {"S": "2026-06-01T10:00:00Z"}},
    {"instance_type": {"S": "m7a.48xlarge"}, "nodes": {"N": "2"}, "model": {"S": "benchMEM"},
     "ns_per_day": {"N": "99.5"}, "timestamp": {"S": "2026-06-01T11:00:00Z"}},
    {"instance_type": {"S": "c7a.48xlarge"}, "nodes": {"N": "1"}, "model": {"S": "benchRIB"},
     "ns_per_day": {"N": "12.25"}, "timestamp": {"S": "2026-06-02T09:00:00Z"}},
], "Count": 3, "ScannedCount": 3}
@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))
def embedded_program(text: str) -> str:
    """The Python program the scanner pipes the rows to: the single-quoted argument of `python3 -c`."""
    match = re.search(r"python3 -c '\n(.*?)\n'", text, re.S)
    assert match, "no python3 -c program found"
    return match.group(1)
def run_scan(tmp_path, tools):
    stubs = rh.Stubs(tmp_path)
    stubs.answer("dynamodb", "scan", json.dumps(ITEMS))
    stubs.tool("python3", f'exec "{sys.executable}" "$@"\n')
    result = rh.run(SCANNER, tmp_path, tools, "--since", "2026-01-01", stubs=stubs)
    return result, stubs
def test_the_scan_prints_the_table(tmp_path, tools):
    result, stubs = run_scan(tmp_path, tools)
    assert result.returncode == 0, result.stderr
    assert "SyntaxError" not in result.stderr, result.stderr
    assert result.stdout.splitlines() == [
        HEADER,
        "%-20s%6d%14s%34s%20.3f" % ("c7a.48xlarge", 1, "benchRIB", "[12.250]", 12.25),
        "%-20s%6d%14s%34s%20.3f" % ("m7a.48xlarge", 2, "benchMEM", "[99.500, 100.500]", 100.0),
    ], result.stdout
    calls = [call["args"] for call in stubs.aws_calls()]
    assert len(calls) == 1 and calls[0][:2] == ["dynamodb", "scan"], calls
def test_no_fstring_replacement_field_holds_a_backslash():
    """Python before 3.12 refuses a backslash in an f-string's replacement field, so no line of the program that
    holds an f-string has a backslash between an opening and a closing brace."""
    bad = [line for line in embedded_program(SCANNER.read_text()).splitlines()
           if re.search(r"\bf[\"']", line) and re.search(r"\{[^{}]*\\[^{}]*\}", line)]
    assert not bad, bad
def test_the_program_compiles():
    """The program compiles on the interpreter running the tests (before Python 3.12, the old header did not)."""
    compile(embedded_program(SCANNER.read_text()), "scan_sweep.sh", "exec")
def test_the_raw_dump_is_unchanged(tmp_path, tools):
    """A guard: --raw prints the scan's JSON and no table, on the previous script too."""
    stubs = rh.Stubs(tmp_path)
    stubs.answer("dynamodb", "scan", json.dumps(ITEMS))
    result = rh.run(SCANNER, tmp_path, tools, "--since", "2026-01-01", "--raw", stubs=stubs)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ITEMS and HEADER not in result.stdout, result.stdout
