"""The STAR-CCM+ recorder records the mesh's cell count from a -benchmark run's XML report.

A record's mesh size was --mesh-cells-million (or MESH_CELLS_MILLION) only, which the launchers do not pass, so their
records held no size. apps/StarCCM/dynamodb/record-benchmark.sh now reads the report of a STAR-CCM+ -benchmark run
that BENCHMARK_XML names: its <TotalNumberOfCells>, a positive whole number, is recorded as mesh_cells (unless the
caller gives that name) and, when no mesh size is given, as mesh_cells_million, the count / 10^6 to six decimals.
A report that cannot be read, or that holds no count of that form, gives neither, silently. --help's
--mesh-cells-million X entry says so.

These tests run the STAR-CCM+ recorder with --no-put (the record is saved as a JSON file, and AWS is not called),
with the stubs of tests/recorder_harness.py, and name the report with BENCHMARK_XML. The reports are written by the
tests, with synthetic values, in the layout of STAR-CCM+'s own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_starccm_cells.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

SIZE_NOTE = "no --mesh-cells-million given"


def report(cells: str | None = "9100000", newline: str = "\n", split_value: bool = False) -> str:
    """A -benchmark report in STAR-CCM+'s layout, with synthetic values (its timed window consistent); cells None
    leaves <TotalNumberOfCells> out, and split_value puts the count on a line of its own, between its tags."""
    if cells is None:
        total = []
    elif split_value:
        total = ["    <TotalNumberOfCells>", f"      {cells}", "    </TotalNumberOfCells>"]
    else:
        total = [f"    <TotalNumberOfCells>{cells}</TotalNumberOfCells>"]
    lines = (['<?xml version="1.0" encoding="UTF-8"?>', '<Benchmark Version="18.0">', "  <Version>21.04.007</Version>",
              "  <Arguments>", '    <argument key="-preits" value="40" />', '    <argument key="-nits" value="20" />',
              "  </Arguments>", "  <Mesh>", "    <RegionMesh>", "      <NumberOfCells>4550000</NumberOfCells>",
              "    </RegionMesh>"] + total
             + ["  </Mesh>", "  <BenchmarkSamples>", "    <NumberOfSamples>1</NumberOfSamples>", "    <Sample>",
                '      <AverageElapsedTime Units="seconds">0.3125</AverageElapsedTime>',
                '      <SampleElapsedTime Units="seconds">6.3</SampleElapsedTime>',
                "      <NumberOfPreSteps>40</NumberOfPreSteps>",
                "      <NumberOfSampleIterations>20</NumberOfSampleIterations>", "    </Sample>",
                "  </BenchmarkSamples>", "</Benchmark>"])
    return newline.join(lines) + newline


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(work, tools, text: str | None, *args, env: dict | None = None):
    """Record the synthetic run with --no-put, its report (text, unless None) named with BENCHMARK_XML; the item
    saved, the raw saved text and the run's result."""
    env = dict(env or {})
    if text is not None:
        work.mkdir(parents=True, exist_ok=True)
        (work / "report.xml").write_bytes(text.encode())
        env["BENCHMARK_XML"] = str(work / "report.xml")
    result = rh.run_recorder("StarCCM", work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    (saved_file,) = result.saved()
    return result.saved_item(), saved_file.read_text(), result


def test_the_report_gives_the_cell_count_and_the_mesh_size(tmp_path, tools):
    item, text, result = record(tmp_path, tools, report())
    raw = rh.raw_item(next(iter(result.saved())))
    assert (raw["mesh_cells"], raw["mesh_cells_million"]) == ({"N": "9100000"}, {"N": "9.1"}), raw
    assert SIZE_NOTE not in result.stderr, result.stderr


def test_a_count_that_is_not_a_round_million(tmp_path, tools):
    item, _, _ = record(tmp_path, tools, report(cells="2400001"))
    assert (item["mesh_cells"], item["mesh_cells_million"]) == (2400001, pytest.approx(2.400001)), item


def test_a_size_given_with_the_flag_wins_and_the_count_is_still_recorded(tmp_path, tools):
    item, _, _ = record(tmp_path, tools, report(), "--mesh-cells-million", "8.5")
    assert (item["mesh_cells"], item["mesh_cells_million"]) == (9100000, pytest.approx(8.5)), item


def test_a_size_given_in_the_environment_wins_and_the_count_is_still_recorded(tmp_path, tools):
    item, _, _ = record(tmp_path, tools, report(), env={"MESH_CELLS_MILLION": "8.5"})
    assert (item["mesh_cells"], item["mesh_cells_million"]) == (9100000, pytest.approx(8.5)), item


def test_the_mesh_cells_the_caller_gives_wins(tmp_path, tools):
    item, text, _ = record(tmp_path, tools, report(), "--metric", "mesh_cells=123")
    assert (item["mesh_cells"], item["mesh_cells_million"]) == (123, pytest.approx(9.1)), item
    assert text.count('"mesh_cells":') == 1, text


def test_a_report_with_carriage_returns_is_read(tmp_path, tools):
    item, _, _ = record(tmp_path, tools, report(newline="\r\n", split_value=True))
    assert (item["mesh_cells"], item["mesh_cells_million"]) == (9100000, pytest.approx(9.1)), item


def test_help_documents_the_cell_count(tmp_path, tools):
    result = rh.run_recorder("StarCCM", tmp_path, tools, "--help", full=False)
    assert result.returncode == 0, result.stderr
    text = " ".join(result.stdout.split())
    assert ("--mesh-cells-million X Mesh size in millions of cells. Without it, the cell count of the -benchmark "
            "report that BENCHMARK_XML names (its TotalNumberOfCells) / 10^6.") in text, result.stdout
    assert "That count is also recorded as mesh_cells, whether or not a size is given." in text, result.stdout


def test_with_no_report_named_a_report_in_the_run_directory_gives_nothing(tmp_path, tools):
    (tmp_path / "run").mkdir(parents=True, exist_ok=True)
    (tmp_path / "run" / "report.xml").write_text(report())
    item, _, result = record(tmp_path, tools, None)
    assert "mesh_cells" not in item and "mesh_cells_million" not in item, item
    assert SIZE_NOTE in result.stderr, result.stderr


def test_a_report_with_no_total_number_of_cells_gives_nothing(tmp_path, tools):
    item, _, result = record(tmp_path, tools, report(cells=None))
    assert "mesh_cells" not in item and "mesh_cells_million" not in item, item
    assert SIZE_NOTE in result.stderr, result.stderr


@pytest.mark.parametrize("cells", ["0", "9.1e6", "9,100,000"])
def test_a_count_of_another_form_gives_nothing(tmp_path, tools, cells):
    item, _, _ = record(tmp_path, tools, report(cells=cells))
    assert "mesh_cells" not in item and "mesh_cells_million" not in item, item
