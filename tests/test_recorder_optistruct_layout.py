"""The OptiStruct recorder records the MPI processes per node and the OpenMP threads per process.

A record did not say how a run split its cores between MPI processes and OpenMP threads unless the caller added them
with --char, so runs of one model at different layouts read alike.
apps/Optistruct/dynamodb/record-benchmark.sh now records mpi_ranks_per_node and threads_per_rank as given
(--mpi-ranks-per-node N and --threads-per-rank N, or MPI_RANKS_PER_NODE and THREADS_PER_RANK; the flag wins), each a
positive whole number; a value of another form is left out, with a WARN. A --char or --metric of either name given by
the caller wins. --help lists the two options under --num-cores N, whose entry now says that with OpenMP threads the
cores are the MPI processes times the threads per process.

These tests run the OptiStruct recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py and synthetic values.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_optistruct_layout.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

FIELDS = ("mpi_ranks_per_node", "threads_per_rank")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder("Optistruct", work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


def test_the_flags_give_the_layout(tmp_path, tools):
    item, result = record(tmp_path, tools, "--mpi-ranks-per-node", "24", "--threads-per-rank", "8")
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert {field: raw.get(field) for field in FIELDS} == {"mpi_ranks_per_node": {"N": "24"},
                                                           "threads_per_rank": {"N": "8"}}, raw
    assert item["num_cores"] == 192, item


def test_the_variables_give_the_layout(tmp_path, tools):
    item, _ = record(tmp_path, tools, env={"MPI_RANKS_PER_NODE": "48", "THREADS_PER_RANK": "4"})
    assert (item["mpi_ranks_per_node"], item["threads_per_rank"]) == (48, 4), item


def test_the_flag_wins_over_the_variable(tmp_path, tools):
    item, _ = record(tmp_path, tools, "--threads-per-rank", "2", env={"MPI_RANKS_PER_NODE": "96",
                                                                       "THREADS_PER_RANK": "4"})
    assert (item["mpi_ranks_per_node"], item["threads_per_rank"]) == (96, 2), item


@pytest.mark.parametrize("value", ["0", "4.0", "x", "-2", " 3"])
def test_a_value_of_another_form_is_left_out_with_a_warn(value, tmp_path, tools):
    item, result = record(tmp_path, tools, "--threads-per-rank", value, "--mpi-ranks-per-node", "24")
    assert "threads_per_rank" not in item and item["mpi_ranks_per_node"] == 24, item
    assert f"WARN: threads_per_rank: '{value}' is not a positive whole number; left out." in result.stderr, \
        result.stderr


def test_the_callers_names_win(tmp_path, tools):
    item, result = record(tmp_path, tools, "--mpi-ranks-per-node", "12", "--threads-per-rank", "8",
                          "--char", "mpi_ranks_per_node=24")
    assert (str(item["mpi_ranks_per_node"]), item["threads_per_rank"]) == ("24", 8), item
    assert result.saved()[0].read_text().count('"mpi_ranks_per_node"') == 1


def test_help_lists_the_layout_under_num_cores(tmp_path, tools):
    result = rh.run(rh.recorder("Optistruct"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("    --")]
    words = [lines[i].split()[0] for i in starts]
    at = words.index("--num-cores")
    assert words[at:at + 4] == ["--num-cores", "--mpi-ranks-per-node", "--threads-per-rank", "--num-nodes"], words
    entry = [" ".join(" ".join(lines[starts[at + k]:starts[at + k + 1]]).split()) for k in range(3)]
    assert entry[0] == ("--num-cores N Total cores (MPI ranks) used. With OpenMP threads, the MPI processes times the "
                        "threads per process."), entry[0]
    assert entry[1].startswith("--mpi-ranks-per-node N MPI processes per node (or MPI_RANKS_PER_NODE), recorded as "
                               "mpi_ranks_per_node: a positive whole number"), entry[1]
    assert entry[2].startswith("--threads-per-rank N OpenMP threads per MPI process (or THREADS_PER_RANK), recorded "
                               "as threads_per_rank: a positive whole number"), entry[2]
    assert all(text.endswith("else left out with a WARN. Not read on the node.") for text in entry[1:]), entry


def test_with_no_layout_given_none_is_recorded(tmp_path, tools):
    """Guard: a record with no layout given is as before, and nothing is said."""
    item, result = record(tmp_path, tools)
    assert not any(field in item for field in FIELDS), item
    assert not any(field in result.stderr for field in FIELDS), result.stderr
