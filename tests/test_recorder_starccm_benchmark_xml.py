"""The STAR-CCM+ recorder records the time of a -benchmark run's timed iterations, from the run's XML report.

A record's time was the time given, which the launchers take as the wall clock around starccm+ (its start-up, the
model's load and every iteration), or else the last labelled "elapsed time" line of a .log in the run directory.
apps/StarCCM/dynamodb/record-benchmark.sh now reads the report of a STAR-CCM+ -benchmark run, named with
--benchmark-xml FILE or BENCHMARK_XML (the flag wins; no report is looked for, since the launchers run in the submit
directory, where an earlier run's report can be). When its <BenchmarkSamples> holds one <Sample> with
AverageElapsedTime, NumberOfSampleIterations and SampleElapsedTime above 0, the time is AverageElapsedTime x
NumberOfSampleIterations, to three decimals; a time given is kept as starccm_wall_seconds, and seconds_per_iteration
(six decimals), timed_iterations, pre_iterations (NumberOfPreSteps), preclear (the -preclear argument, a boolean) and
benchmark_sample_seconds (SampleElapsedTime, three decimals) are recorded with it, each unless the caller gives its
name. When that time and SampleElapsedTime differ by more than 5% of SampleElapsedTime, the run is not recorded: an
ERROR and exit 1, with no JSON, in every mode. A report that cannot be read, that holds more than one sample, or no
sample with the three values gives a NOTE, and the time given stays. --help's --time-to-solution SEC and
--benchmark-xml FILE entries and the guide's STAR-CCM+ row say so.

These tests run the STAR-CCM+ recorder with --no-put (the record is saved as a JSON file, and AWS is not called) or
--dry-run, with the stubs of tests/recorder_harness.py. The reports are written by the tests, with synthetic values,
in the layout of STAR-CCM+'s own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_starccm_benchmark_xml.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

# The synthetic run's description without its time (the harness's RUN_ARGS give --time-to-solution 100).
NO_TIME_ARGS = tuple(arg for i, arg in enumerate(rh.RUN_ARGS)
                     if arg != "--time-to-solution" and rh.RUN_ARGS[i - 1] != "--time-to-solution")
GIVEN = 100
REPORT_FIELDS = ("seconds_per_iteration", "timed_iterations", "pre_iterations", "preclear", "benchmark_sample_seconds",
                 "starccm_wall_seconds")


def report(avg: str | None = "0.3125000000000000", iterations: str | None = "20", sample: str | None = "6.3000000000",
           pre: str | None = "40", preclear: str | None = "true", samples: int = 1, newline: str = "\n",
           split_values: bool = False) -> str:
    """A -benchmark report in STAR-CCM+'s layout, with synthetic values. A value given as None leaves its element
    out; split_values puts each sample value on a line of its own, between its tags."""
    def element(name: str, value: str | None, units: bool = False) -> list[str]:
        if value is None:
            return []
        opening = f'<{name} Units="seconds">' if units else f"<{name}>"
        if split_values:
            return [f"      {opening}", f"        {value}", f"      </{name}>"]
        return [f"      {opening}{value}</{name}>"]
    sample_lines = (["    <Sample>"] + element("AverageElapsedTime", avg, True)
                    + element("SampleElapsedTime", sample, True) + element("NumberOfPreSteps", pre)
                    + element("NumberOfSampleIterations", iterations) + element("NumberOfSampleSteps", iterations)
                    + ["      <NumberOfWorkers>192</NumberOfWorkers>", "    </Sample>"])
    arguments = ['    <argument key="-preits" value="40" />', '    <argument key="-nits" value="20" />']
    if preclear is not None:
        arguments.append(f'    <argument key="-preclear" value="{preclear}" />')
    lines = (['<?xml version="1.0" encoding="UTF-8"?>', '<Benchmark Version="18.0">', "  <Version>21.04.007</Version>",
              "  <Arguments>", "    <commandline>starccm+ -benchmark synthetic.sim</commandline>"] + arguments
             + ["  </Arguments>", "  <Mesh>", "    <RegionMesh>", "      <NumberOfCells>2400000</NumberOfCells>",
                "    </RegionMesh>", "    <TotalNumberOfCells>2400000</TotalNumberOfCells>", "  </Mesh>",
                "  <BenchmarkSamples>", f"    <NumberOfSamples>{samples}</NumberOfSamples>"]
             + sample_lines * samples + ["  </BenchmarkSamples>", "</Benchmark>"])
    return newline.join(lines) + newline


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def write_report(work, text: str, name: str = "report.xml"):
    work.mkdir(parents=True, exist_ok=True)
    path = work / name
    path.write_bytes(text.encode())
    return path


def record(work, tools, *args, given: bool = True, env: dict | None = None):
    """Record the synthetic run (with its time of 100 s unless given is False) with --no-put; the result."""
    if given:
        return rh.run_recorder("StarCCM", work, tools, "--no-put", *args, env=env)
    return rh.run_recorder("StarCCM", work, tools, *NO_TIME_ARGS, "--no-put", *args, full=False, env=env)


def saved(result):
    """The run's one saved record, as plain values and as DynamoDB JSON."""
    assert result.returncode == 0, result.stderr
    (saved_file,) = result.saved()
    return result.saved_item(), rh.raw_item(saved_file)


def test_the_report_gives_the_time_and_the_time_given_is_starccm_wall_seconds(tmp_path, tools):
    path = write_report(tmp_path, report())
    item, raw = saved(record(tmp_path, tools, "--benchmark-xml", str(path)))
    assert {name: raw.get(name) for name in ("time_to_solution_seconds", *REPORT_FIELDS)} == {
        "time_to_solution_seconds": {"N": "6.25"}, "seconds_per_iteration": {"N": "0.3125"},
        "timed_iterations": {"N": "20"}, "pre_iterations": {"N": "40"}, "preclear": {"BOOL": True},
        "benchmark_sample_seconds": {"N": "6.3"}, "starccm_wall_seconds": {"N": str(GIVEN)}}, raw
    assert item["time_to_solution_seconds"] == pytest.approx(6.25), item


def test_the_environment_variable_names_the_report(tmp_path, tools):
    path = write_report(tmp_path, report())
    item, _ = saved(record(tmp_path, tools, env={"BENCHMARK_XML": str(path)}))
    assert (item["time_to_solution_seconds"], item["timed_iterations"], item["starccm_wall_seconds"]) == (
        pytest.approx(6.25), 20, GIVEN), item


def test_the_flag_wins_over_the_environment_variable(tmp_path, tools):
    other = write_report(tmp_path, report(avg="0.5", sample="10"), name="other.xml")
    path = write_report(tmp_path, report())
    item, _ = saved(record(tmp_path, tools, "--benchmark-xml", str(path), env={"BENCHMARK_XML": str(other)}))
    assert (item["time_to_solution_seconds"], item["seconds_per_iteration"]) == (
        pytest.approx(6.25), pytest.approx(0.3125)), item


def test_with_no_time_given_the_report_gives_the_time_and_no_starccm_wall_seconds(tmp_path, tools):
    path = write_report(tmp_path, report())
    item, _ = saved(record(tmp_path, tools, "--benchmark-xml", str(path), given=False))
    assert item["time_to_solution_seconds"] == pytest.approx(6.25), item
    assert "starccm_wall_seconds" not in item, item


def test_preclear_false_is_recorded_as_false(tmp_path, tools):
    path = write_report(tmp_path, report(preclear="false"))
    _, raw = saved(record(tmp_path, tools, "--benchmark-xml", str(path)))
    assert raw["preclear"] == {"BOOL": False}, raw


def test_a_report_on_one_line_is_read(tmp_path, tools):
    path = write_report(tmp_path, report(newline=""))
    item, _ = saved(record(tmp_path, tools, "--benchmark-xml", str(path)))
    assert (item["time_to_solution_seconds"], item["pre_iterations"], item["preclear"]) == (
        pytest.approx(6.25), 40, True), item


def test_a_report_with_carriage_returns_is_read(tmp_path, tools):
    path = write_report(tmp_path, report(newline="\r\n", split_values=True))
    item, _ = saved(record(tmp_path, tools, "--benchmark-xml", str(path)))
    assert (item["time_to_solution_seconds"], item["seconds_per_iteration"], item["timed_iterations"],
            item["benchmark_sample_seconds"]) == (pytest.approx(6.25), pytest.approx(0.3125), 20,
                                                  pytest.approx(6.3)), item


def test_a_time_4_6_percent_from_the_sample_time_is_kept(tmp_path, tools):
    path = write_report(tmp_path, report(sample="5.9751"))
    item, _ = saved(record(tmp_path, tools, "--benchmark-xml", str(path)))
    assert (item["time_to_solution_seconds"], item["benchmark_sample_seconds"]) == (
        pytest.approx(6.25), pytest.approx(5.975)), item


def test_a_time_more_than_5_percent_from_the_sample_time_is_not_recorded(tmp_path, tools):
    path = write_report(tmp_path, report(sample="6.6"))
    result = record(tmp_path, tools, "--benchmark-xml", str(path))
    assert result.returncode == 1, result.stderr
    assert "ERROR:" in result.stderr and "differ by more than 5%; nothing recorded." in result.stderr, result.stderr
    assert result.saved() == [], result.saved()


def test_the_5_percent_refusal_also_stops_a_dry_run(tmp_path, tools):
    path = write_report(tmp_path, report(sample="6.6"))
    result = rh.run_recorder("StarCCM", tmp_path, tools, "--dry-run", "--benchmark-xml", str(path))
    assert result.returncode == 1, result.stderr
    assert "differ by more than 5%; nothing recorded." in result.stderr, result.stderr
    assert "{" not in result.stdout, result.stdout


@pytest.mark.parametrize("case, text, note", [
    ("two samples", report(samples=2), "holds 2 samples, not one."),
    ("no AverageElapsedTime", report(avg=None), "holds no sample with AverageElapsedTime"),
    ("0 iterations", report(iterations="0"), "holds no sample with AverageElapsedTime"),
])
def test_a_report_with_no_usable_sample_gives_a_note_and_the_time_given_stays(tmp_path, tools, case, text, note):
    path = write_report(tmp_path, text)
    result = record(tmp_path, tools, "--benchmark-xml", str(path))
    item, _ = saved(result)
    assert "NOTE: timed_iterations not recorded:" in result.stderr and note in result.stderr, result.stderr
    assert item["time_to_solution_seconds"] == GIVEN, item
    assert not set(REPORT_FIELDS) & set(item), item


def test_a_report_that_is_not_there_gives_a_note_and_the_time_given_stays(tmp_path, tools):
    result = record(tmp_path, tools, "--benchmark-xml", str(tmp_path / "missing.xml"))
    item, _ = saved(result)
    assert "NOTE: timed_iterations not recorded:" in result.stderr and "cannot be read." in result.stderr, result.stderr
    assert item["time_to_solution_seconds"] == GIVEN, item
    assert not set(REPORT_FIELDS) & set(item), item


def test_the_names_the_caller_gives_win(tmp_path, tools):
    path = write_report(tmp_path, report())
    result = record(tmp_path, tools, "--benchmark-xml", str(path), "--metric", "timed_iterations=25", "--metric",
                    "starccm_wall_seconds=99", "--char", "preclear=false")
    item, _ = saved(result)
    (saved_file,) = result.saved()
    text = saved_file.read_text()
    assert (item["timed_iterations"], item["starccm_wall_seconds"], str(item["preclear"]).lower()) == (
        25, 99, "false"), item
    assert [text.count(f'"{name}":') for name in ("timed_iterations", "starccm_wall_seconds", "preclear")] == [
        1, 1, 1], text
    assert item["seconds_per_iteration"] == pytest.approx(0.3125), item


def test_help_documents_the_benchmark_xml_option(tmp_path, tools):
    result = rh.run_recorder("StarCCM", tmp_path, tools, "--help", full=False)
    assert result.returncode == 0, result.stderr
    text = " ".join(result.stdout.split())
    assert ("--benchmark-xml FILE The XML report of a STAR-CCM+ -benchmark run (or BENCHMARK_XML); no report is "
            "read unless one is named.") in text, result.stdout
    assert "a time given is kept as starccm_wall_seconds" in text, result.stdout
    assert "--run-dir DIR Dir to scan for the solver .log" in text, result.stdout


def test_help_says_the_reports_time_wins_over_the_time_given(tmp_path, tools):
    result = rh.run_recorder("StarCCM", tmp_path, tools, "--help", full=False)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (at,) = [i for i, line in enumerate(lines) if line.startswith("    --time-to-solution SEC ")]
    assert lines[at] == '    --time-to-solution SEC    Wall-clock time; the --benchmark-xml time wins.', lines[at]
    assert lines[at + 1].startswith("    --"), lines[at + 1]


def test_the_guide_says_what_the_star_ccm_recorder_does():
    guide = (rh.REPO / "apps" / "BENCHMARK-RECORDERS.md").read_text()
    (row,) = [line for line in guide.splitlines() if line.startswith("| **STAR-CCM+** |")]
    for words in ("`--benchmark-xml FILE`", "`-benchmark` run", "`starccm_wall_seconds`", "`timed_iterations`",
                  "`AverageElapsedTime` x `NumberOfSampleIterations`"):
        assert words in row, (words, row)


def test_with_no_report_named_a_report_in_the_run_directory_is_not_read(tmp_path, tools):
    write_report(tmp_path / "run", report())
    item, _ = saved(record(tmp_path, tools))
    assert item["time_to_solution_seconds"] == GIVEN, item
    assert not set(REPORT_FIELDS) & set(item), item
