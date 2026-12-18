"""The LS-DYNA recorder records where the run ended: its problem time, its cycles, and its total energy ratio.

A record said how long a run took but not how far it got, so a run that stopped before its deck's end time read
like a full one, and nothing showed the energy balance that tells a sound run from a drifting one. apps/LS-Dyna/dynamodb/record-benchmark.sh now stores problem_time_seconds and cycles, the last
"Problem time =" and "Problem cycle =" lines LS-DYNA prints when the run ends (capital P: the progress lines that
say "problem cycle" do not count), from the run directory's d3hsp, mes0000 or messag, the first that holds them;
and final_total_energy_ratio, the last "total energy / initial energy" of glstat (--glstat FILE or GLSTAT, the
flag wins; default <run dir>/glstat). A number in E notation is written as a plain decimal. Nothing is recorded
from a file that is not there, a glstat given that cannot be read gives a NOTE, and a --char or --metric of any of
the three names given by the caller wins.

These tests run the LS-DYNA recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. The d3hsp, mes0000, messag and glstat files are written by the tests, with
synthetic values, in the layout of LS-DYNA's own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_lsdyna_glstat.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

FIELDS = ("problem_time_seconds", "cycles", "final_total_energy_ratio")
GLSTAT_HELP = ("LS-DYNA's glstat (or GLSTAT; default: <run dir>/glstat), read for final_total_energy_ratio. "
               "problem_time_seconds and cycles are read from the run directory's d3hsp, mes0000 or messag.")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def messages(path, ends=(("1.2000E-01", 7095),)):
    """A d3hsp, mes0000 or messag file: a header, two progress lines, and one closing summary per (time, cycle) in
    ends (none: a run with no closing summary)."""
    lines = [" ls-dyna smp d R13.1.0 ", "", "     termination time.......................    1.2000E-01", "",
             " problem cycle      =      2000", " problem time       =    3.0000E-02", ""]
    for time, cycle in ends:
        lines += [" N o r m a l    t e r m i n a t i o n", "", f" Problem time       =    {time}",
                  f" Problem cycle      =      {cycle}", " Total CPU time     =        1 seconds", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    return path


def glstat(path, ratios=("1.00000E+00", "1.01500E+00", "1.02036E+00")):
    """A glstat file: one block per ratio, the last the run's end."""
    lines = []
    for number, ratio in enumerate(ratios, 1):
        lines += [f" dt of cycle {number * 1000}  is controlled by shell  42",
                  f" time...........................   {number}.0000E-02",
                  f" total energy / initial energy..   {ratio}", " energy ratio w/o eroded energy.   1.00000E+00", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    return path


def record(work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder("LS-Dyna", work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


def test_the_runs_end_is_read_from_d3hsp_and_the_ratio_from_glstat(tmp_path, tools):
    messages(tmp_path / "run" / "d3hsp")
    glstat(tmp_path / "run" / "glstat")
    item, result = record(tmp_path, tools)
    assert item["problem_time_seconds"] == 0.12 and item["cycles"] == 7095, item
    assert item["final_total_energy_ratio"] == 1.02036, item
    assert not any(field in result.stderr for field in FIELDS), result.stderr
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert raw["problem_time_seconds"] == {"N": "0.12"} and raw["final_total_energy_ratio"] == {"N": "1.02036"}, raw


@pytest.mark.parametrize("name", ("mes0000", "messag"))
def test_the_message_file_is_read_when_d3hsp_holds_no_end(name, tmp_path, tools):
    messages(tmp_path / "run" / "d3hsp", ends=())
    messages(tmp_path / "run" / name, ends=(("8.0000E-02", 4500),))
    item, _ = record(tmp_path, tools)
    assert item["problem_time_seconds"] == 0.08 and item["cycles"] == 4500, item


def test_the_last_closing_summary_is_used(tmp_path, tools):
    messages(tmp_path / "run" / "d3hsp", ends=(("5.0000E-02", 3000), ("1.2000E-01", 7095)))
    item, _ = record(tmp_path, tools)
    assert item["problem_time_seconds"] == 0.12 and item["cycles"] == 7095, item


def test_the_variable_and_the_flag_name_the_glstat(tmp_path, tools):
    first = glstat(tmp_path / "files" / "glstat-a", ratios=("9.95000E-01",))
    second = glstat(tmp_path / "files" / "glstat-b", ratios=("1.00700E+00",))
    item, _ = record(tmp_path / "variable", tools, env={"GLSTAT": str(first)})
    assert item["final_total_energy_ratio"] == 0.995, item
    item, _ = record(tmp_path / "flag", tools, "--glstat", str(second), env={"GLSTAT": str(first)})
    assert item["final_total_energy_ratio"] == 1.007, item


def test_a_glstat_given_that_cannot_be_read_gives_a_note(tmp_path, tools):
    missing = tmp_path / "files" / "glstat"
    item, result = record(tmp_path, tools, "--glstat", str(missing))
    assert "final_total_energy_ratio" not in item, item
    assert f"NOTE: final_total_energy_ratio not recorded: cannot read '{missing}'." in result.stderr, result.stderr


def test_the_callers_names_win(tmp_path, tools):
    messages(tmp_path / "run" / "d3hsp")
    glstat(tmp_path / "run" / "glstat")
    item, result = record(tmp_path, tools, "--metric", "cycles=5", "--char", "final_total_energy_ratio=1.5")
    assert item["cycles"] == 5 and str(item["final_total_energy_ratio"]) == "1.5", item
    assert item["problem_time_seconds"] == 0.12, item
    (saved_file,) = result.saved()
    text = saved_file.read_text()
    assert text.count('"cycles"') == 1 and text.count('"final_total_energy_ratio"') == 1, text


def test_with_no_files_none_of_the_three_and_nothing_is_said(tmp_path, tools):
    """Guard: a record with none of the files is as before."""
    item, result = record(tmp_path, tools)
    assert not any(field in item for field in FIELDS), item
    assert not any(field in result.stderr for field in FIELDS), result.stderr


def test_the_progress_lines_do_not_count(tmp_path, tools):
    """Guard: a run with no closing summary records neither its time nor its cycles."""
    messages(tmp_path / "run" / "d3hsp", ends=())
    item, _ = record(tmp_path, tools)
    assert "problem_time_seconds" not in item and "cycles" not in item, item


def test_help_places_the_option_under_element_type(tmp_path, tools):
    result = rh.run(rh.recorder("LS-Dyna"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --glstat FILE ")]
    previous = next(lines[i] for i in range(start - 1, -1, -1) if lines[i].startswith("    --"))
    assert previous.startswith("    --element-type T "), previous
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith(" " * 30))
    entry = " ".join(line.strip() for line in lines[start:end])
    assert GLSTAT_HELP in entry, entry
