"""Each recorder records the fabric the run's MPI used and the bytes its EFA devices sent, when the caller says so.

A record named the EFA provider's version, but not whether the run's MPI used EFA, TCP or shared memory between its
processes, nor how much it sent over EFA. Each application's dynamodb/record-benchmark.sh now takes --fabric NAME
(or FABRIC) and --efa-bytes-sent N (or EFA_BYTES_SENT; each flag wins over its variable) and stores them as fabric
and efa_bytes_sent. Only a fabric name (at most 32 lowercase letters, digits and _;+-, tested in the C locale) and a
whole number of bytes count: a value of another form is left out, with a WARN, and the other field is kept. Nothing
is read on the node, so with none given the record holds neither field, and nothing is said. A --char or --metric of
either name given by the caller wins, and the item holds each name once.

These tests run all twelve recorders with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_fabric.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NOT_FABRICS = ("EFA", "efa tcp", "ef/a", "x" * 33)
NOT_BYTES = ("-1", "1.5", "12k", "1e9")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(app, work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder(app, work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


@pytest.mark.parametrize("app", rh.APPS)
def test_both_flags_are_recorded(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools, "--fabric", "efa", "--efa-bytes-sent", "123456789")
    assert item["fabric"] == "efa", item
    assert item["efa_bytes_sent"] == 123456789, item
    assert "WARN: fabric" not in result.stderr and "efa_bytes_sent" not in result.stderr, result.stderr
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert raw["fabric"] == {"S": "efa"} and raw["efa_bytes_sent"] == {"N": "123456789"}, raw


@pytest.mark.parametrize("app", rh.APPS)
def test_both_variables_are_recorded(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, env={"FABRIC": "tcp;ofi_rxm", "EFA_BYTES_SENT": "0"})
    assert item["fabric"] == "tcp;ofi_rxm", item
    assert item["efa_bytes_sent"] == 0, item


@pytest.mark.parametrize("app", rh.APPS)
def test_the_flags_win_over_the_variables(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, "--fabric", "efa", "--efa-bytes-sent", "5",
                     env={"FABRIC": "tcp", "EFA_BYTES_SENT": "9"})
    assert item["fabric"] == "efa", item
    assert item["efa_bytes_sent"] == 5, item


@pytest.mark.parametrize("value", NOT_FABRICS)
@pytest.mark.parametrize("app", rh.APPS)
def test_a_value_that_is_not_a_fabric_name_is_left_out_and_the_bytes_are_kept(app, value, tmp_path, tools):
    item, result = record(app, tmp_path, tools, "--fabric", value, "--efa-bytes-sent", "42")
    assert "fabric" not in item, item
    assert item["efa_bytes_sent"] == 42, item
    assert f"WARN: fabric: '{value}' is not a fabric name; left out." in result.stderr, result.stderr


@pytest.mark.parametrize("value", NOT_BYTES)
@pytest.mark.parametrize("app", rh.APPS)
def test_a_value_that_is_not_a_whole_number_of_bytes_is_left_out_and_the_fabric_is_kept(app, value, tmp_path,
                                                                                         tools):
    item, result = record(app, tmp_path, tools, "--fabric", "efa", "--efa-bytes-sent", value)
    assert "efa_bytes_sent" not in item, item
    assert item["fabric"] == "efa", item
    assert (f"WARN: efa_bytes_sent: '{value}' is not a whole number of bytes; left out."
            in result.stderr), result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_char_given_by_the_caller_wins_and_the_bytes_are_still_recorded(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools, "--char", "fabric=x", "--fabric", "efa", "--efa-bytes-sent", "5")
    assert item["fabric"] == "x", item
    assert item["efa_bytes_sent"] == 5, item
    (saved_file,) = result.saved()
    assert saved_file.read_text().count('"fabric"') == 1, saved_file.read_text()


@pytest.mark.parametrize("app", rh.APPS)
def test_with_none_given_there_is_no_field_and_no_message(app, tmp_path, tools):
    """Guard: nothing is read on the node, so with neither given the record holds neither field, and nothing is
    said."""
    item, result = record(app, tmp_path, tools)
    assert "fabric" not in item and "efa_bytes_sent" not in item, item
    assert "WARN: fabric" not in result.stderr and "efa_bytes_sent" not in result.stderr, result.stderr


@pytest.mark.parametrize("option, pair, key, expected", [
    ("--char", "fabric=x", "fabric", "x"),
    ("--metric", "efa_bytes_sent=7", "efa_bytes_sent", 7)])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_name_given_alone_by_the_caller_gives_one_key(app, option, pair, key, expected, tmp_path, tools):
    """Guard: a --char or --metric of either name is stored as given, once."""
    item, result = record(app, tmp_path, tools, option, pair)
    assert item[key] == expected, item
    (saved_file,) = result.saved()
    assert saved_file.read_text().count(f'"{key}"') == 1, saved_file.read_text()


@pytest.mark.parametrize("app", rh.APPS)
def test_help_names_both_options(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --fabric NAME ")]
    assert lines[start - 1].startswith("    --version VER "), lines[start - 1]
    assert lines[start + 5].startswith("    --efa-bytes-sent N "), lines[start + 5]
    fabric = " ".join(line.strip() for line in lines[start:start + 5])
    assert ("The fabric the MPI used between the nodes (or FABRIC; e.g. efa, tcp, shm on one node, or a layered "
            "libfabric provider such as tcp;ofi_rxm): up to 32 lowercase letters, digits and _;+- characters. Not "
            "read on the node.") in fabric, fabric
    sent = " ".join(line.strip() for line in lines[start + 5:start + 9])
    assert ("Bytes the EFA devices sent during the run, summed over the nodes (or EFA_BYTES_SENT; each device's "
            "hw_counters/tx_bytes after the run less before): a whole number. Not read on the node.") in sent, sent
