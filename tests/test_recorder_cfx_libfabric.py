"""The CFX recorder records the libfabric the run's MPI used: the one shipped with the MPI, or the node's.

CFX's Intel MPI runs with its own bundled libfabric unless the job sets I_MPI_OFI_LIBRARY_INTERNAL=0, which loads
the node's (the EFA installer's), and the two can time a run differently; a record did not say which one it ran
with. apps/CFX/dynamodb/record-benchmark.sh now stores mpi_libfabric, bundled or system: from --mpi-libfabric NAME
or MPI_LIBFABRIC (the flag wins; another value is left out, with a WARN), else, for an MPI whose name holds intel,
from I_MPI_OFI_LIBRARY_INTERNAL in its environment (0, no, off or disable: system; 1, yes, on or enable: bundled;
unset or another value: a NOTE). Any other MPI with nothing given: no field, and nothing is said. A --char or
--metric mpi_libfabric given by the caller wins, and the item holds the name once.

These tests run the CFX recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_cfx_libfabric.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

INTEL_WORDS = (("0", "system"), ("no", "system"), ("off", "system"), ("disable", "system"), ("OFF", "system"),
               ("1", "bundled"), ("yes", "bundled"), ("on", "bundled"), ("enable", "bundled"), ("Yes", "bundled"))
NOTE = ("NOTE: mpi_libfabric not recorded: I_MPI_OFI_LIBRARY_INTERNAL is not set to on or off; pass --mpi-libfabric "
        "bundled or system.")
MPI_LIBFABRIC_HELP = ("The libfabric the MPI used: bundled (the one shipped with the MPI) or system (the node's, "
                      "such as the EFA installer's) (or MPI_LIBFABRIC; default, for Intel MPI: from "
                      "I_MPI_OFI_LIBRARY_INTERNAL, 0 for system and 1 for bundled).")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder("CFX", work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


@pytest.mark.parametrize("name", ("bundled", "system"))
def test_the_flag_is_recorded(name, tmp_path, tools):
    item, result = record(tmp_path, tools, "--mpi-libfabric", name)
    assert item["mpi_libfabric"] == name, item
    assert "mpi_libfabric" not in result.stderr, result.stderr
    (saved_file,) = result.saved()
    assert rh.raw_item(saved_file)["mpi_libfabric"] == {"S": name}


def test_the_variable_is_recorded_and_the_flag_wins(tmp_path, tools):
    item, _ = record(tmp_path / "variable", tools, env={"MPI_LIBFABRIC": "bundled"})
    assert item["mpi_libfabric"] == "bundled", item
    item, _ = record(tmp_path / "flag", tools, "--mpi-libfabric", "system", env={"MPI_LIBFABRIC": "bundled"})
    assert item["mpi_libfabric"] == "system", item


@pytest.mark.parametrize("word, name", INTEL_WORDS)
def test_intel_mpi_s_setting_is_read(word, name, tmp_path, tools):
    item, result = record(tmp_path, tools, "--mpi", "intelmpi", env={"I_MPI_OFI_LIBRARY_INTERNAL": word})
    assert item["mpi_libfabric"] == name, item
    assert "mpi_libfabric" not in result.stderr, result.stderr


def test_the_flag_wins_over_intel_mpi_s_setting(tmp_path, tools):
    item, _ = record(tmp_path, tools, "--mpi", "Intel MPI", "--mpi-libfabric", "bundled",
                     env={"I_MPI_OFI_LIBRARY_INTERNAL": "0"})
    assert item["mpi_libfabric"] == "bundled", item


@pytest.mark.parametrize("value", ("aws", "Bundled", "system ", "efa"))
def test_a_value_of_another_form_is_left_out_with_a_warn(value, tmp_path, tools):
    item, result = record(tmp_path, tools, "--mpi", "intelmpi", "--mpi-libfabric", value,
                          env={"I_MPI_OFI_LIBRARY_INTERNAL": "0"})
    assert "mpi_libfabric" not in item, item
    assert f"WARN: mpi_libfabric: '{value}' is not bundled or system; left out." in result.stderr, result.stderr


@pytest.mark.parametrize("env", ({}, {"I_MPI_OFI_LIBRARY_INTERNAL": "maybe"}, {"I_MPI_OFI_LIBRARY_INTERNAL": ""}))
def test_intel_mpi_with_no_setting_gives_a_note(env, tmp_path, tools):
    item, result = record(tmp_path, tools, "--mpi", "intelmpi", env=env)
    assert "mpi_libfabric" not in item, item
    assert NOTE in result.stderr, result.stderr


def test_the_callers_name_wins(tmp_path, tools):
    item, result = record(tmp_path, tools, "--char", "mpi_libfabric=system", "--mpi-libfabric", "bundled")
    assert item["mpi_libfabric"] == "system", item
    (saved_file,) = result.saved()
    assert saved_file.read_text().count('"mpi_libfabric"') == 1


@pytest.mark.parametrize("env", ({}, {"I_MPI_OFI_LIBRARY_INTERNAL": "0"}))
def test_another_mpi_with_nothing_given_gives_no_field_and_no_message(env, tmp_path, tools):
    """Guard: an Open MPI run's record is as before, whatever Intel MPI's variable holds."""
    item, result = record(tmp_path, tools, env=env)
    assert "mpi_libfabric" not in item, item
    assert "mpi_libfabric" not in result.stderr, result.stderr


def test_help_places_the_option_under_discipline(tmp_path, tools):
    result = rh.run(rh.recorder("CFX"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --mpi-libfabric NAME ")]
    previous = next(lines[i] for i in range(start - 1, -1, -1) if lines[i].startswith("    --"))
    assert previous.startswith("    --discipline D "), previous
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith(" " * 30))
    entry = " ".join(line.strip() for line in lines[start:end])
    assert MPI_LIBFABRIC_HELP in entry, entry
