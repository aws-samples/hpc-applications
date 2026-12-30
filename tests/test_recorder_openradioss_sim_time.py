"""The OpenRadioss recorder records the simulated time asked for, the engine's final time and the cycles it ran.

A record did not say how long a run simulated, so runs of one model to different end times read alike.
apps/OpenRadioss/dynamodb/record-benchmark.sh now records sim_time, as given (--sim-time T or SIM_TIME, the flag wins:
the launchers' override of the deck's end time); final_time_seconds, the first "FINAL TIME . . . <t>" line (the end
time the engine was set to run to) of the first *0001*.out listing in the run directory that holds one, as a plain
decimal; and cycles, the last "TOTAL NUMBER OF CYCLES : <n>" line of the first listing that holds one, else of
engine.log. A --char or --metric of any of the three names given by the caller wins. --help lists --sim-time T under
--element-type T.

These tests run the OpenRadioss recorder with --no-put (the record is saved as a JSON file, and AWS is not called),
with the stubs of tests/recorder_harness.py. The engine outputs are written by the tests, with synthetic values, in
the layout of OpenRadioss's own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_openradioss_sim_time.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

FIELDS = ("sim_time", "final_time_seconds", "cycles")
SIM_TIME_HELP = ("The simulated time the run was set to (or SIM_TIME: the launchers' override of the deck's end "
                 "time), recorded as sim_time, as given. The recorder also reads final_time_seconds (the listing's "
                 "FINAL TIME) and cycles (TOTAL NUMBER OF CYCLES) from the engine's output in the run directory.")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def final_time(value):
    return f" FINAL TIME . . . . . . . . . . . . . . . . . . .  {value}"


def cycles(value):
    return f"    TOTAL NUMBER OF CYCLES  :  {value}"


def write(work, name, lines, newline="\n"):
    """Write <work>/run/<name>, an engine output with the given lines between a title and NORMAL TERMINATION."""
    path = work / "run" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((newline.join([" SYNTHETIC OUTPUT", *lines, "    NORMAL TERMINATION"]) + newline).encode())


def record(work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder("OpenRadioss", work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


def test_the_flag_and_the_variable_give_sim_time(tmp_path, tools):
    item, result = record(tmp_path / "flag", tools, "--sim-time", "0.05")
    assert item["sim_time"] == "0.05", item
    (saved_file,) = result.saved()
    assert rh.raw_item(saved_file)["sim_time"] == {"S": "0.05"}
    item, _ = record(tmp_path / "variable", tools, env={"SIM_TIME": "default"})
    assert item["sim_time"] == "default", item
    item, _ = record(tmp_path / "both", tools, "--sim-time", "0.05", env={"SIM_TIME": "0.01"})
    assert item["sim_time"] == "0.05", item


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_the_listing_gives_the_final_time_and_the_cycles(newline, tmp_path, tools):
    write(tmp_path, "SYNTH_0001.out", [final_time("0.5000000E-01"), cycles(12345)], newline=newline)
    write(tmp_path, "engine.log", [cycles(999)])
    item, result = record(tmp_path, tools)
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert raw["final_time_seconds"] == {"N": "0.05"} and raw["cycles"] == {"N": "12345"}, raw
    assert "sim_time" not in item, item


def test_engine_log_gives_the_cycles_alone(tmp_path, tools):
    write(tmp_path, "engine.log", [cycles(4321)])
    item, _ = record(tmp_path, tools)
    assert item["cycles"] == 4321 and "final_time_seconds" not in item, item


def test_the_first_final_time_and_the_last_cycles_line(tmp_path, tools):
    write(tmp_path, "SYNTH_0001.out", [final_time("2.0000000E+00"), cycles(100), final_time("3.0000000E+00"),
                                       cycles(200)])
    item, _ = record(tmp_path, tools)
    assert (item["final_time_seconds"], item["cycles"]) == (2, 200), item


def test_each_from_the_first_listing_that_holds_it(tmp_path, tools):
    write(tmp_path, "A_0001.out", [cycles(111)])
    write(tmp_path, "B_0001.out", [final_time("1.2500000E-02"), cycles(222)])
    item, _ = record(tmp_path, tools)
    assert (item["final_time_seconds"], item["cycles"]) == (0.0125, 111), item


def test_the_callers_names_win(tmp_path, tools):
    write(tmp_path / "one", "SYNTH_0001.out", [final_time("0.5000000E-01"), cycles(12345)])
    item, result = record(tmp_path / "one", tools, "--metric", "cycles=7")
    assert item["cycles"] == 7 and item["final_time_seconds"] == 0.05, item
    assert result.saved()[0].read_text().count('"cycles"') == 1
    write(tmp_path / "all", "SYNTH_0001.out", [final_time("0.5000000E-01"), cycles(12345)])
    item, result = record(tmp_path / "all", tools, "--sim-time", "0.05", "--char", "sim_time=custom",
                          "--metric", "final_time_seconds=9", "--metric", "cycles=8")
    assert (item["sim_time"], item["final_time_seconds"], item["cycles"]) == ("custom", 9, 8), item
    text = result.saved()[0].read_text()
    assert all(text.count(f'"{field}"') == 1 for field in FIELDS), text


def test_help_lists_sim_time_under_element_type(tmp_path, tools):
    result = rh.run(rh.recorder("OpenRadioss"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --sim-time T ")]
    previous = next(lines[i] for i in range(start - 1, -1, -1) if lines[i].startswith("    --"))
    assert previous.startswith("    --element-type T "), previous
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith(" " * 30))
    entry = " ".join(line.strip() for line in lines[start:end])
    assert SIM_TIME_HELP in entry, entry


def test_with_nothing_given_and_no_output_none_of_the_three(tmp_path, tools):
    """Guard: a record with no simulated time given and no engine output is as before, and nothing is said."""
    item, result = record(tmp_path, tools)
    assert not any(field in item for field in FIELDS), item
    assert not any(field in result.stderr for field in FIELDS), result.stderr
