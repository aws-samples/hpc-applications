"""The CFX recorder records the run's iteration limit, whether the run reached it, and the mesh's element count.

A CFX run stops at its residual target or at its maximum number of iterations, whichever comes first, so its
iteration count alone does not say which one ended it; and the element count of the mesh it solved was not recorded
(mesh_cells_million is the size the caller gives, the case's published one). apps/CFX/dynamodb/record-benchmark.sh
now reads the solver's output file (--solver-output FILE or CFX_SOLVER_OUTPUT; the flag wins; by default the last
<case>_NNN.out in the run directory, as CFX.sbatch finds it) for max_iterations (the first "Maximum Number of
Iterations = N"), reached_max_iterations (true when the run counted that many "OUTER LOOP ITERATION =" lines or its
termination summary names "(Maximum number of outer iterations)", false when the maximum is known, the summary is
there and neither holds) and mesh_elements_million (the "Global Number of Elements", else the domains' "Total Number
of Elements" when they all give the same, in millions). Nothing is recorded from a file that is not there, a file
given that cannot be read gives a NOTE, and a --char or --metric of any of the three names given by the caller wins.

These tests run the CFX recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. The output files are written by the tests, with synthetic values, in the
layout of the solver's own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_cfx_iterations.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

FIELDS = ("max_iterations", "reached_max_iterations", "mesh_elements_million")
SOLVER_OUTPUT_HELP = ("The solver's output file (or CFX_SOLVER_OUTPUT; default: the last <case>_NNN.out in the run "
                      "directory), read for max_iterations (its Maximum Number of Iterations), "
                      "reached_max_iterations (whether the run counted that many outer loop iterations) and "
                      "mesh_elements_million (the mesh's elements, in millions).")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def solver_output(path, maximum=10, iterations=10, summary="maximum", domains=(1500000,), global_elements=None):
    """A solver output file: the maximum (None: no such line), each domain's element count (twice, as the solver
    prints it), the global count, the outer loop iterations, and the termination summary (None: none, the run cut
    short; "maximum": the maximum reached; any other text: that condition)."""
    lines = [" CFX Command Language for Run", " +" + "-" * 68 + "+", ""]
    if maximum is not None:
        lines += ["   SOLVER CONTROL:", f"       Maximum Number of Iterations = {maximum}", ""]
    for number, elements in enumerate(domains, 1):
        lines += [f" Domain Name : Domain {number}",
                  f"     Total Number of Nodes                                =   {elements // 2}",
                  f"     Total Number of Elements                             =   {elements}", ""]
    if global_elements is not None:
        lines += [" Global Statistics",
                  f"     Global Number of Elements                            =   {global_elements}", ""]
    for number, elements in enumerate(domains, 1):
        lines += [f" Domain Name : Domain {number}",
                  f"     Total Number of Elements                             =   {elements}"]
    for i in range(1, iterations + 1):
        lines += [" " + "=" * 70, f" OUTER LOOP ITERATION = {i:4d}                    CPU SECONDS = {i:.3E}",
                  " " + "-" * 70]
    if summary is not None:
        lines += ["", " +" + "-" * 68 + "+", " |              Termination and Interrupt Condition Summary            |",
                  " +" + "-" * 68 + "+", ""]
        if summary == "maximum":
            lines += [" CFD Solver: Run duration reached", "   (Maximum number of outer iterations)"]
        else:
            lines += [f" CFD Solver: {summary}"]
    lines += ["", " This run of the ANSYS CFX Solver has finished."]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    return path


def record(work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder("CFX", work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


def test_a_run_that_reached_its_maximum(tmp_path, tools):
    out = solver_output(tmp_path / "files" / "airfoil_001.out")
    item, result = record(tmp_path, tools, "--solver-output", str(out))
    assert item["max_iterations"] == 10 and item["reached_max_iterations"] is True, item
    assert item["mesh_elements_million"] == 1.5, item
    assert not any(field in result.stderr for field in FIELDS), result.stderr
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert raw["reached_max_iterations"] == {"BOOL": True} and raw["max_iterations"] == {"N": "10"}, raw


def test_the_summary_alone_says_the_maximum_was_reached(tmp_path, tools):
    out = solver_output(tmp_path / "files" / "airfoil_001.out", iterations=4)
    item, _ = record(tmp_path, tools, "--solver-output", str(out))
    assert item["reached_max_iterations"] is True, item


def test_the_count_alone_says_the_maximum_was_reached(tmp_path, tools):
    out = solver_output(tmp_path / "files" / "airfoil_001.out", summary=None)
    item, _ = record(tmp_path, tools, "--solver-output", str(out))
    assert item["reached_max_iterations"] is True, item


def test_a_run_its_residual_target_stopped(tmp_path, tools):
    out = solver_output(tmp_path / "files" / "airfoil_001.out", maximum=100, iterations=37,
                        summary="All target criteria reached")
    item, _ = record(tmp_path, tools, "--solver-output", str(out))
    assert item["max_iterations"] == 100 and item["reached_max_iterations"] is False, item


def test_a_run_short_of_its_maximum_with_no_summary_gives_no_reached_field(tmp_path, tools):
    out = solver_output(tmp_path / "files" / "airfoil_001.out", maximum=100, iterations=37, summary=None)
    item, _ = record(tmp_path, tools, "--solver-output", str(out))
    assert item["max_iterations"] == 100 and "reached_max_iterations" not in item, item


def test_the_default_file_is_the_last_case_output_in_the_run_directory(tmp_path, tools):
    solver_output(tmp_path / "run" / "airfoil_001.out", maximum=5, iterations=5)
    solver_output(tmp_path / "run" / "airfoil_002.out", maximum=20, iterations=20)
    item, _ = record(tmp_path, tools)
    assert item["max_iterations"] == 20 and item["reached_max_iterations"] is True, item


def test_the_variable_names_the_file_and_the_flag_wins(tmp_path, tools):
    first = solver_output(tmp_path / "files" / "a_001.out", maximum=30, iterations=30)
    second = solver_output(tmp_path / "files" / "b_001.out", maximum=40, iterations=40)
    item, _ = record(tmp_path / "variable", tools, env={"CFX_SOLVER_OUTPUT": str(first)})
    assert item["max_iterations"] == 30, item
    item, _ = record(tmp_path / "flag", tools, "--solver-output", str(second), env={"CFX_SOLVER_OUTPUT": str(first)})
    assert item["max_iterations"] == 40, item


def test_two_domains_with_a_global_count(tmp_path, tools):
    out = solver_output(tmp_path / "files" / "pump_001.out", domains=(1000000, 2000000), global_elements=3000000)
    item, _ = record(tmp_path, tools, "--solver-output", str(out))
    assert item["mesh_elements_million"] == 3, item


def test_two_domains_without_a_global_count_give_no_element_count(tmp_path, tools):
    out = solver_output(tmp_path / "files" / "pump_001.out", domains=(1000000, 2000000))
    item, _ = record(tmp_path, tools, "--solver-output", str(out))
    assert "mesh_elements_million" not in item and item["max_iterations"] == 10, item


def test_a_file_given_that_cannot_be_read_gives_a_note(tmp_path, tools):
    missing = tmp_path / "files" / "missing_001.out"
    item, result = record(tmp_path, tools, "--solver-output", str(missing))
    assert not any(field in item for field in FIELDS), item
    assert (f"NOTE: max_iterations, reached_max_iterations and mesh_elements_million not recorded: cannot read "
            f"'{missing}'." in result.stderr), result.stderr


def test_the_callers_names_win(tmp_path, tools):
    out = solver_output(tmp_path / "files" / "airfoil_001.out")
    item, result = record(tmp_path, tools, "--solver-output", str(out), "--char", "max_iterations=5",
                          "--metric", "mesh_elements_million=2")
    assert str(item["max_iterations"]) == "5" and item["mesh_elements_million"] == 2, item
    assert item["reached_max_iterations"] is True, item
    (saved_file,) = result.saved()
    text = saved_file.read_text()
    assert text.count('"max_iterations"') == 1 and text.count('"mesh_elements_million"') == 1, text


def test_the_given_mesh_cells_million_is_kept_beside_the_element_count(tmp_path, tools):
    out = solver_output(tmp_path / "files" / "airfoil_001.out")
    item, _ = record(tmp_path, tools, "--solver-output", str(out), "--mesh-cells-million", "103.78")
    assert item["mesh_cells_million"] == 103.78 and item["mesh_elements_million"] == 1.5, item


def test_with_no_output_file_none_of_the_three_and_nothing_is_said(tmp_path, tools):
    """Guard: a record with no solver output is as before."""
    item, result = record(tmp_path, tools)
    assert not any(field in item for field in FIELDS), item
    assert not any(field in result.stderr for field in FIELDS), result.stderr


def test_an_output_with_no_maximum_gives_no_reached_field(tmp_path, tools):
    """Guard: a run whose output names no maximum (a transient run's) says nothing of reaching one."""
    solver_output(tmp_path / "run" / "rotor_001.out", maximum=None, iterations=0, summary="Run duration reached")
    item, _ = record(tmp_path, tools)
    assert "max_iterations" not in item and "reached_max_iterations" not in item, item


def test_help_places_the_option_under_mesh_cells_million(tmp_path, tools):
    result = rh.run(rh.recorder("CFX"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --solver-output FILE ")]
    previous = next(lines[i] for i in range(start - 1, -1, -1) if lines[i].startswith("    --"))
    assert previous.startswith("    --mesh-cells-million X "), previous
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith(" " * 30))
    entry = " ".join(line.strip() for line in lines[start:end])
    assert SOLVER_OUTPUT_HELP in entry, entry
