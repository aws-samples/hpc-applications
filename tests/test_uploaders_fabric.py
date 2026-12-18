"""The optional uploaders record the fabric the run used and the bytes its EFA devices sent, as the recorders do.

FABRIC, when the job gives it, is recorded as fabric when it is a fabric name: at most 32 lowercase letters, digits and
_;+- characters (for example efa, tcp, shm on one node, or a layered libfabric provider such as tcp;ofi_rxm).
EFA_BYTES_SENT, the bytes the EFA devices sent during the run summed over the nodes, is recorded as efa_bytes_sent
when it is a whole number. Each is tested in the C locale, and on its own: a value of another form is left out with a
WARN, and the other field is kept. Nothing is read on the node. The fields follow efa_version in the GROMACS and
LAMMPS records, and libfabric_version in the Fluent record.

These tests run the three uploaders with a synthetic job's environment against the stub table of
tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_fabric.py -q
"""

from __future__ import annotations

import re

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NAMES = sorted(rh.UPLOADERS)
README = {"gromacs": "apps/Gromacs/dynamodb/README.md", "lammps": "apps/LAMMPS/dynamodb/README.md"}
FIELDS = ("fabric", "efa_bytes_sent")
BAD_FABRICS = {"capitals": "EFA", "space": "efa tcp", "slash": "ef/a", "33-characters": "f" * 33}
BAD_BYTES = {"negative": "-1", "decimal": "1.5", "suffix": "12k", "exponent": "1e9"}


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def upload(name: str, work, tools, env: dict | None = None) -> tuple[rh.Result, dict]:
    """Run one uploader; it must end with status 0 and store the JSON it wrote. Returns the result and that record."""
    result = rh.run_uploader(name, work, tools, env=env)
    assert result.returncode == 0, result.stderr
    item = rh.uploader_item(name, work)
    assert list(result.stubs.rows(rh.UPLOADER_TABLES[name]).values()) == [item]
    return result, item


def fabric(item: dict) -> dict:
    return {k: item[k] for k in FIELDS if k in item}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("given, nbytes", [("efa", "123456789012"), ("tcp;ofi_rxm", "0"), ("shm", "7"),
                                           ("f" * 32, "1")], ids=["efa", "layered-provider", "shm", "32-characters"])
def test_both_are_recorded_as_given(name, given, nbytes, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"FABRIC": given, "EFA_BYTES_SENT": nbytes})
    assert fabric(item) == {"fabric": given, "efa_bytes_sent": int(nbytes)}
    assert "WARN: fabric" not in result.stderr and "WARN: efa_bytes_sent" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_the_fields_follow_the_efa_provider_version(name, tmp_path, tools):
    _, item = upload(name, tmp_path, tools, env={"FABRIC": "efa", "EFA_BYTES_SENT": "42"})
    keys = list(item)
    i = keys.index("libfabric_version" if name == "fluent" else "efa_version")
    assert keys[i + 1:i + 3] == list(FIELDS), keys


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("given", list(BAD_FABRICS.values()), ids=list(BAD_FABRICS))
def test_a_fabric_of_another_form_is_left_out_with_a_warn_and_the_bytes_kept(name, given, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"FABRIC": given, "EFA_BYTES_SENT": "100"})
    assert fabric(item) == {"efa_bytes_sent": 100}
    assert f"WARN: fabric: '{given}' is not a fabric name; left out.\n" in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("given", list(BAD_BYTES.values()), ids=list(BAD_BYTES))
def test_a_byte_count_of_another_form_is_left_out_with_a_warn_and_the_fabric_kept(name, given, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"FABRIC": "efa", "EFA_BYTES_SENT": given})
    assert fabric(item) == {"fabric": "efa"}
    assert f"WARN: efa_bytes_sent: '{given}' is not a whole number of bytes; left out.\n" in result.stderr, \
        result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("env", [{}, {"FABRIC": "", "EFA_BYTES_SENT": ""}], ids=["not-given", "empty"])
def test_without_them_there_is_no_field_and_no_warn(name, env, tmp_path, tools):
    """A guard: it holds on the previous scripts too."""
    result, item = upload(name, tmp_path, tools, env=env)
    assert fabric(item) == {}
    assert "WARN: fabric" not in result.stderr and "WARN: efa_bytes_sent" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", ["gromacs", "lammps"])
def test_each_readme_lists_both_fields_after_efa_version(name):
    names = re.findall(r"^\| `([a-z0-9_]+)` \|", (rh.REPO / README[name]).read_text(), re.M)
    i = names.index("efa_version")
    assert names[i + 1:i + 3] == list(FIELDS), names
