"""The optional uploaders record the pinning the run used, as the recorders do.

PINNING, when the job gives it (for example flexible-cores, compact, mpi-default or cpubind-bandwidth), is recorded as
pinning when it is a pinning name: up to 64 letters, digits and ._:,=+- characters, tested in the C locale, since in
some locales [a-z] leaves out i. Any other value is left out with "WARN: pinning: '<value>' is not a pinning name;
left out.". Nothing is read on the node, so a job that gives no PINNING gets no field. The field follows
threads_per_rank in the GROMACS and LAMMPS records, and cores_x_node in the Fluent record.

These tests run the three uploaders with a synthetic job's environment against the stub table of
tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_pinning.py -q
"""

from __future__ import annotations

import re
import subprocess

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NAMES = sorted(rh.UPLOADERS)
README = {"gromacs": "apps/Gromacs/dynamodb/README.md", "lammps": "apps/LAMMPS/dynamodb/README.md"}
PINNINGS = {"flexible-cores": "flexible-cores", "compact": "compact", "mpi-default": "mpi-default",
            "cpubind-bandwidth": "cpubind-bandwidth", "every-character": "Pin.0_9:a,b=c+d-e",
            "64-characters": "p" * 64}
NOT_PINNINGS = {"space": "flexible cores", "semicolon": "a;b", "65-characters": "p" * 65,
                "second-line": "compact\nspread", "quote": 'compact"x', "page": "<html><body>Forbidden</body></html>"}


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


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("value", list(PINNINGS.values()), ids=list(PINNINGS))
def test_a_pinning_name_is_recorded_as_given(name, value, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"PINNING": value})
    assert item["pinning"] == value
    assert "WARN: pinning" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_the_field_follows_threads_per_rank_or_fluents_cores_x_node(name, tmp_path, tools):
    _, item = upload(name, tmp_path, tools, env={"PINNING": "flexible-cores"})
    keys = list(item)
    assert keys[keys.index("cores_x_node" if name == "fluent" else "threads_per_rank") + 1] == "pinning", keys


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("value", list(NOT_PINNINGS.values()), ids=list(NOT_PINNINGS))
def test_a_value_that_is_not_a_pinning_name_is_left_out_with_a_warn(name, value, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"PINNING": value})
    assert "pinning" not in item
    assert f"WARN: pinning: '{value}' is not a pinning name; left out.\n" in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("value", ["flexible-cores", "mpi-default-I"])
def test_a_pinning_name_reads_in_a_turkish_locale(name, value, tmp_path, tools):
    """In a Turkish locale [a-z] leaves out i, so a name is tested in the C locale."""
    if "tr_TR.utf8" not in subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split():
        pytest.skip("the tr_TR.UTF-8 locale is not installed")
    result, item = upload(name, tmp_path, tools, env={"PINNING": value, "LC_ALL": "tr_TR.UTF-8"})
    assert item["pinning"] == value
    assert "WARN: pinning" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("env", [{}, {"PINNING": ""}], ids=["not-given", "empty"])
def test_without_a_pinning_there_is_no_field_and_no_warn(name, env, tmp_path, tools):
    """A guard: it holds on the previous scripts too."""
    result, item = upload(name, tmp_path, tools, env=env)
    assert "pinning" not in item
    assert "WARN: pinning" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", ["gromacs", "lammps"])
def test_each_readme_lists_pinning_after_threads_per_rank(name):
    names = re.findall(r"^\| `([a-z0-9_]+)` \|", (rh.REPO / README[name]).read_text(), re.M)
    assert names[names.index("threads_per_rank") + 1] == "pinning", names
