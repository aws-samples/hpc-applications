"""The Ansys Mechanical recorder records only the solver families the dataset reads, and FSx scratch in its word.

The recorder stored any --solver-type, --char solver_type or SOLVER_TYPE as given, so a record could hold a family
that matches none of the five a reader groups runs by (sparse-direct-symmetric, sparse-direct-nonsymmetric,
sparse-direct-complex, pcg-iterative, jcg-iterative); and AnsysMechanical.sbatch's --char scratch_mode=shared,
its word for the shared run directory, does not say which file system that is. apps/AnsysMechanical/dynamodb/
record-benchmark.sh now records the family chosen (the flag, then the char, then the variable, as before) only when it
is one of the five: another value is left out with a WARN, and with none given a NOTE says how to give one. A
--char scratch_mode=shared is recorded as fsx, the dataset's word for FSx for Lustre, when the run directory is on a
Lustre file system (findmnt); on any other it stays shared.

These tests run the recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with the
stubs of tests/recorder_harness.py and a findmnt stub that names the run directory's file system. Every value is
synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_mechanical_fields.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

FAMILIES = ("sparse-direct-symmetric", "sparse-direct-nonsymmetric", "sparse-direct-complex", "pcg-iterative",
            "jcg-iterative")
NOT_FAMILIES = ("sparse", "PCG", "unknown", "Sparse-Direct-Symmetric")
NOTE = ("NOTE: solver_type not recorded: no solver family given (--solver-type sparse-direct-symmetric, "
        "sparse-direct-nonsymmetric, sparse-direct-complex, pcg-iterative or jcg-iterative).")
SOLVER_FAMILY_HELP = "Also SOLVER_TYPE, or --char solver_type=T. Another value is left out, with a WARN."
SCRATCH_HELP = ("A --char scratch_mode=shared is recorded as fsx when this directory is on a Lustre file system "
                "(FSx for Lustre).")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(work, tools, *args, fstype: str | None = "xfs", env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments, findmnt naming fstype (None: a findmnt that
    answers nothing); the item saved, the saved file's text, and the run's result."""
    stubs = rh.Stubs(work)
    stubs.tool("findmnt", f"echo {fstype}\n" if fstype is not None else "exit 1\n")
    result = rh.run_recorder("AnsysMechanical", work, tools, "--no-put", *args, env=env, stubs=stubs)
    assert result.returncode == 0, result.stderr
    (saved_file,) = result.saved()
    return result.saved_item(), saved_file.read_text(), result


def source(how, value):
    """The arguments and environment that give the solver family `value` through `how`."""
    if how == "flag":
        return ("--solver-type", value), None
    if how == "char":
        return ("--char", f"solver_type={value}"), None
    return (), {"SOLVER_TYPE": value}


def test_shared_scratch_on_lustre_is_recorded_as_fsx(tmp_path, tools):
    item, text, _ = record(tmp_path, tools, "--solver-type", "pcg-iterative", "--char", "scratch_mode=shared",
                           fstype="lustre")
    assert item["scratch_mode"] == "fsx", item
    assert text.count('"scratch_mode"') == 1, text


@pytest.mark.parametrize("how", ("flag", "char", "env"))
@pytest.mark.parametrize("value", NOT_FAMILIES)
def test_a_value_outside_the_families_is_left_out_with_a_warn(value, how, tmp_path, tools):
    args, env = source(how, value)
    item, text, result = record(tmp_path, tools, *args, env=env)
    assert "solver_type" not in item and '"solver_type"' not in text, item
    assert (f"WARN: solver_type: '{value}' is not one of the solver families (sparse-direct-symmetric, "
            f"sparse-direct-nonsymmetric, sparse-direct-complex, pcg-iterative, jcg-iterative); left out."
            in result.stderr), result.stderr


def test_with_no_family_given_a_note_says_how_to_give_one(tmp_path, tools):
    item, _, result = record(tmp_path, tools)
    assert "solver_type" not in item, item
    assert NOTE in result.stderr, result.stderr


@pytest.mark.parametrize("how", ("flag", "char", "env"))
@pytest.mark.parametrize("family", FAMILIES)
def test_each_family_is_recorded_once(family, how, tmp_path, tools):
    """Guard: a family from the list is recorded as before, once, from any of its three sources."""
    args, env = source(how, family)
    item, text, result = record(tmp_path, tools, *args, env=env)
    assert item["solver_type"] == family and text.count('"solver_type"') == 1, item
    assert "solver families" not in result.stderr, result.stderr


@pytest.mark.parametrize("fstype", ("xfs", "nfs4", None))
def test_shared_scratch_elsewhere_stays_shared(fstype, tmp_path, tools):
    """Guard: off Lustre, or with findmnt answering nothing, the sbatch's word is kept."""
    item, _, _ = record(tmp_path, tools, "--solver-type", "pcg-iterative", "--char", "scratch_mode=shared",
                        fstype=fstype)
    assert item["scratch_mode"] == "shared", item


def test_nvme_scratch_is_kept_on_any_file_system(tmp_path, tools):
    """Guard: only the word shared is read against the run directory's file system."""
    item, _, _ = record(tmp_path, tools, "--solver-type", "pcg-iterative", "--char", "scratch_mode=nvme",
                        fstype="lustre")
    assert item["scratch_mode"] == "nvme", item


def entry(lines, word):
    """The text of one OPTIONS entry of --help: its first line and the lines in its description column."""
    (start,) = [i for i, line in enumerate(lines) if line.startswith(f"    --{word} ")]
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith(" " * 30))
    return " ".join(line.strip() for line in lines[start:end])


def test_help_names_the_families_rule_and_the_scratch_word(tmp_path, tools):
    result = rh.run(rh.recorder("AnsysMechanical"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert SOLVER_FAMILY_HELP in entry(lines, "solver-type T"), entry(lines, "solver-type T")
    assert SCRATCH_HELP in entry(lines, "run-dir DIR"), entry(lines, "run-dir DIR")
