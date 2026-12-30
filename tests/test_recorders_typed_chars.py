"""Each recorder stores a --char value as a number or as true or false under the names that are numbers or yes/no
answers, and as text under any other name.

A characteristic given with --char NAME=VALUE was stored as text whatever its name. A reader that takes such a field as
a number reads only a plain decimal (12, -3, 0.5) and leaves any other text out (" 1", "+1", "1e0"), and one that takes
it as true or false needs a word it knows. So each application's dynamodb/record-benchmark.sh lists the names it
stores as a JSON number (NUMBER_CHARS) and as true or false (BOOL_CHARS): under those names a value of another form is
left out, with a WARN, and every other name keeps its text. --help gives the rule on the --char line.

These tests run all twelve recorders with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_typed_chars.py -q
"""
from __future__ import annotations

import json
import re

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

# The names each recorder stores as numbers, and as true or false.
NUMBER_CHARS = {
    "AnsysMechanical": "mdofs num_gpus",
    "CFX": "mesh_cells_million num_iterations",
    "Fluent": "mesh_cells_million num_cells_million num_gpus num_iterations warmup_iterations timed_iterations",
    "Gromacs": "atoms_million atoms dt_ps nsteps timed_steps pme_ranks nstlist mpi_ranks_per_node threads_per_rank",
    "LAMMPS": "atoms_million atoms scale timesteps mpi_ranks_per_node threads_per_rank",
    "LS-Dyna": "num_elements_million num_nodes_million termination_time_seconds mpi_ranks_per_node threads_per_rank",
    "NAMD": "atoms procs_per_node pes_per_proc timestep_fs numsteps mpi_ranks_per_node threads_per_rank",
    "OpenFoam": "mesh_cells_million num_iterations mpi_ranks_per_node threads_per_rank",
    "OpenRadioss": "num_elements_million",
    "Optistruct": "mpi_ranks_per_node threads_per_rank",
    "StarCCM": "mesh_cells_million pre_iterations timed_iterations mpi_ranks_per_node threads_per_rank",
    "WRF": ("e_we e_sn e_vert dx_m num_cells_million time_step_seconds simulated_minutes num_timesteps "
            "history_interval_minutes io_form nproc_x nproc_y mpi_ranks_per_node threads_per_rank"),
}
BOOL_CHARS = {"Gromacs": "pme_tuning", "NAMD": "tiles", "OpenFoam": "pre_decomposed", "StarCCM": "preclear"}
BOOL_APPS = tuple(BOOL_CHARS)

TRUE_WORDS = ("true", "on", "yes", "ON", "True")
FALSE_WORDS = ("false", "off", "no", "OFF", "False")
NOT_NUMBERS = (" 1", "+1", "1e0", "12abc", "1,5")
# NAMD's recorder takes an exponent in a number (its --metric values can be 1.5e-3), so 1e0 is a number there.
NAMD_NUMBERS = ("1e0", "1.5e-3", "-2E+4")
NUMBER_FORM = {app: "a plain decimal, such as 12 or 0.5" for app in rh.APPS} | {"NAMD": "such as 12, 0.5 or 1.5e-3"}
NOT_BOOLS = ("maybe", "1", "y")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(app, work, tools, *chars):
    """Record the synthetic run with --no-put and the given --char values; the saved JSON's text, and the result."""
    args = []
    for char in chars:
        args += ["--char", char]
    result = rh.run_recorder(app, work, tools, "--no-put", *args)
    assert result.returncode == 0, result.stderr
    (saved,) = result.saved()
    text = saved.read_text()
    json.loads(text)
    return text, result


def values(names: str) -> dict[str, str]:
    """A distinct plain decimal for each name: 0.25 for the first, then 10, 11, ..."""
    words = names.split()
    return {name: ("0.25" if i == 0 else str(9 + i)) for i, name in enumerate(words)}


@pytest.mark.parametrize("app", rh.APPS)
def test_the_number_names_are_stored_as_numbers(app, tmp_path, tools):
    given = values(NUMBER_CHARS[app])
    text, result = record(app, tmp_path, tools, *(f"{name}={value}" for name, value in given.items()))
    for name, value in given.items():
        assert f'"{name}": {{"N": "{value}"}}' in text, (name, text)
        assert f'"{name}": {{"S"' not in text, (name, text)
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("word", TRUE_WORDS + FALSE_WORDS)
@pytest.mark.parametrize("app", BOOL_APPS)
def test_the_true_or_false_names_are_stored_as_true_or_false(app, word, tmp_path, tools):
    name = BOOL_CHARS[app]
    text, result = record(app, tmp_path, tools, f"{name}={word}")
    want = "true" if word in TRUE_WORDS else "false"
    assert f'"{name}": {{"BOOL": {want}}}' in text, text
    assert rh.plain(json.loads(text))[name] is (want == "true")
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("app, value", [(app, value) for app in rh.APPS for value in NOT_NUMBERS
                                        if not (app == "NAMD" and value in NAMD_NUMBERS)])
def test_another_form_under_a_number_name_is_left_out_with_a_warn(app, value, tmp_path, tools):
    name = NUMBER_CHARS[app].split()[0]
    text, result = record(app, tmp_path, tools, f"{name}={value}")
    assert f'"{name}"' not in text, text
    assert f"WARN: {name}: '{value}' is not a number; left out." in result.stderr, result.stderr


@pytest.mark.parametrize("value", NAMD_NUMBERS)
def test_namd_takes_an_exponent(value, tmp_path, tools):
    text, result = record("NAMD", tmp_path, tools, f"atoms={value}")
    assert f'"atoms": {{"N": "{value}"}}' in text, text
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("value", NOT_BOOLS)
@pytest.mark.parametrize("app", BOOL_APPS)
def test_another_word_under_a_true_or_false_name_is_left_out_with_a_warn(app, value, tmp_path, tools):
    name = BOOL_CHARS[app]
    text, result = record(app, tmp_path, tools, f"{name}={value}")
    assert f'"{name}"' not in text, text
    assert f"WARN: {name}: '{value}' is not true or false; left out." in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_every_other_name_keeps_its_text(app, tmp_path, tools):
    """Guard: a name in neither list stays text, even when its value reads as a number or as on."""
    text, result = record(app, tmp_path, tools, "layout=2", "notes=12.5", "switch=on")
    for name, value in (("layout", "2"), ("notes", "12.5"), ("switch", "on")):
        assert f'"{name}": {{"S": "{value}"}}' in text, (name, text)
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("app, char, name, value", [
    ("OpenRadioss", "sim_time=0.05", "sim_time", "0.05"),
    ("OpenRadioss", "sim_time=default", "sim_time", "default"),
    ("NAMD", "avx512_tiles=on", "avx512_tiles", "on"),
    ("Gromacs", "cuda_version=12.4", "cuda_version", "12.4"),
])
def test_names_that_are_text_stay_text(app, char, name, value, tmp_path, tools):
    """Guard: OpenRadioss's simulated time, NAMD's avx512_tiles and a CUDA version are text."""
    text, _ = record(app, tmp_path, tools, char)
    assert f'"{name}": {{"S": "{value}"}}' in text, text


@pytest.mark.parametrize("app", rh.APPS)
def test_an_empty_value_adds_nothing(app, tmp_path, tools):
    """Guard: --char NAME= adds no attribute and says nothing, as before."""
    names = [NUMBER_CHARS[app].split()[0], *BOOL_CHARS.get(app, "").split(), "layout"]
    text, result = record(app, tmp_path, tools, *(f"{name}=" for name in names))
    for name in names:
        assert f'"{name}"' not in text, (name, text)
    assert "WARN" not in result.stderr, result.stderr


def char_option(help_text: str) -> str:
    """The --char line of --help's OPTIONS and its continuation lines, joined into one line."""
    lines = help_text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("    --char "))
    block = [lines[start]]
    for line in lines[start + 1:]:
        if not line.startswith(" " * 30) or not line.strip():
            break
        block.append(line)
    return re.sub(r"\s+", " ", " ".join(block))


@pytest.mark.parametrize("app", rh.APPS)
def test_help_gives_the_rule_on_the_char_line(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    option = char_option(result.stdout)
    assert f"Stored as text, but as a number ({NUMBER_FORM[app]}) under" in option, option
    assert "under those names another value is left out, with a WARN." in option, option
    for name in NUMBER_CHARS[app].split() + BOOL_CHARS.get(app, "").split():
        assert re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", option), (name, option)
    if app in BOOL_CHARS:
        assert "as true or false (true, false, on, off, yes or no) under" in option, option
