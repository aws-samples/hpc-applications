"""The OpenFOAM recorder records each phase's wall-clock seconds.

A record held one time, simpleFoam's, so the time of a job that starts from a mesh decomposed once beforehand could
not be told apart from the decomposition, which grows with the subdomain count.
apps/OpenFoam/dynamodb/record-benchmark.sh now records decomposition_seconds, renumber_seconds, potential_seconds and
simplefoam_seconds, the wall-clock seconds of decomposePar, renumberMesh, potentialFoam and simpleFoam, as given
(--decomposition-seconds S, --renumber-seconds S, --potential-seconds S and --simplefoam-seconds S, or
DECOMPOSITION_SECONDS, RENUMBER_SECONDS, POTENTIAL_SECONDS and SIMPLEFOAM_SECONDS; the flag wins). Each is a
non-negative number of seconds; a value of another form is left out, with a WARN. A --char or --metric of any of the
four names given by the caller wins. --help lists the four options under --mesh-cells-million X.

These tests run the OpenFOAM recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py and synthetic values.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_openfoam_phases.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

PHASES = (("--decomposition-seconds", "DECOMPOSITION_SECONDS", "decomposition_seconds", "812.4"),
          ("--renumber-seconds", "RENUMBER_SECONDS", "renumber_seconds", "35"),
          ("--potential-seconds", "POTENTIAL_SECONDS", "potential_seconds", "12.25"),
          ("--simplefoam-seconds", "SIMPLEFOAM_SECONDS", "simplefoam_seconds", "4021.5"))
FIELDS = tuple(field for _, _, field, _ in PHASES)


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder("OpenFoam", work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


def test_the_flags_give_the_four_phases(tmp_path, tools):
    item, result = record(tmp_path, tools, *[arg for flag, _, _, value in PHASES for arg in (flag, value)])
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert {field: raw.get(field) for field in FIELDS} == {field: {"N": value} for _, _, field, value in PHASES}, raw
    assert item["time_to_solution_seconds"] == 100, item


def test_the_variables_give_the_four_phases(tmp_path, tools):
    item, _ = record(tmp_path, tools, env={variable: value for _, variable, _, value in PHASES})
    assert {field: item.get(field) for field in FIELDS} == {
        "decomposition_seconds": 812.4, "renumber_seconds": 35, "potential_seconds": 12.25,
        "simplefoam_seconds": 4021.5}, item


def test_the_flag_wins_over_the_variable(tmp_path, tools):
    item, _ = record(tmp_path, tools, "--renumber-seconds", "40",
                     env={"RENUMBER_SECONDS": "35", "SIMPLEFOAM_SECONDS": "900"})
    assert (item["renumber_seconds"], item["simplefoam_seconds"]) == (40, 900), item


@pytest.mark.parametrize("value", ["-3", "1e3", "12m", "1,5", " 7"])
def test_a_value_of_another_form_is_left_out_with_a_warn(value, tmp_path, tools):
    item, result = record(tmp_path, tools, "--potential-seconds", value, "--simplefoam-seconds", "900")
    assert "potential_seconds" not in item and item["simplefoam_seconds"] == 900, item
    assert f"WARN: potential_seconds: '{value}' is not a number of seconds; left out." in result.stderr, result.stderr


def test_the_callers_names_win(tmp_path, tools):
    item, result = record(tmp_path, tools, "--renumber-seconds", "35", "--simplefoam-seconds", "900",
                          "--metric", "renumber_seconds=99")
    assert (item["renumber_seconds"], item["simplefoam_seconds"]) == (99, 900), item
    assert result.saved()[0].read_text().count('"renumber_seconds"') == 1


def test_help_lists_the_four_phases_under_mesh_cells_million(tmp_path, tools):
    result = rh.run(rh.recorder("OpenFoam"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("    --")]
    words = [lines[i].split()[0] for i in starts]
    at = words.index("--mesh-cells-million")
    assert words[at + 1:at + 5] == [flag for flag, _, _, _ in PHASES], words
    text = " ".join(line.strip() for line in lines[starts[at + 1]:starts[at + 5]])
    for _, variable, field, _ in PHASES:
        assert f"(or {variable}), recorded as {field}." in text, text
    assert ("Each of the four is a non-negative number of seconds, else left out with a WARN; none is read on the "
            "node.") in text, text


def test_with_no_phase_given_none_is_recorded(tmp_path, tools):
    """Guard: a record with no phase given is as before, and nothing is said."""
    item, result = record(tmp_path, tools)
    assert not any(field in item for field in FIELDS), item
    assert not any(field in result.stderr for field in FIELDS), result.stderr
