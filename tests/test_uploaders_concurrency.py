"""The optional uploaders record the jobs on the cluster when the timed phase started and ended, as the recorders do.

CONCURRENCY_AT_START and CONCURRENCY_AT_END, when the job gives them (for example the count of running jobs from
squeue at the solver's start and end, this one included), are recorded as concurrency_at_start and concurrency_at_end
when each is a whole number, tested in the C locale, and on its own: a value of another form is left out with a WARN,
and the other field is kept. Nothing is read on the node. The fields follow wall_time_s in the GROMACS and LAMMPS
records, and HyperThread in the Fluent record.

These tests run the three uploaders with a synthetic job's environment against the stub table of
tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_concurrency.py -q
"""

from __future__ import annotations

import re

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NAMES = sorted(rh.UPLOADERS)
README = {"gromacs": "apps/Gromacs/dynamodb/README.md", "lammps": "apps/LAMMPS/dynamodb/README.md"}
FIELDS = ("concurrency_at_start", "concurrency_at_end")
BAD = {"negative": "-1", "decimal": "2.5", "word": "two", "leading-space": " 3"}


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


def concurrency(item: dict) -> dict:
    return {k: item[k] for k in FIELDS if k in item}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("start, end", [("3", "1"), ("1", "12"), ("0", "0")])
def test_both_are_recorded_as_given(name, start, end, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"CONCURRENCY_AT_START": start, "CONCURRENCY_AT_END": end})
    assert concurrency(item) == {"concurrency_at_start": int(start), "concurrency_at_end": int(end)}
    assert "WARN: concurrency" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_the_fields_follow_the_wall_time(name, tmp_path, tools):
    _, item = upload(name, tmp_path, tools, env={"CONCURRENCY_AT_START": "2", "CONCURRENCY_AT_END": "2"})
    keys = list(item)
    i = keys.index("HyperThread" if name == "fluent" else "wall_time_s")
    assert keys[i + 1:i + 3] == list(FIELDS), keys


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("value", list(BAD.values()), ids=list(BAD))
def test_a_value_of_another_form_is_left_out_with_a_warn_and_the_other_kept(name, field, value, tmp_path, tools):
    other = FIELDS[1 - FIELDS.index(field)]
    env = {field.upper(): value, other.upper(): "2"}
    result, item = upload(name, tmp_path, tools, env=env)
    assert concurrency(item) == {other: 2}
    assert f"WARN: {field}: '{value}' is not a whole number of jobs; left out.\n" in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("env", [{}, {"CONCURRENCY_AT_START": "", "CONCURRENCY_AT_END": ""}],
                         ids=["not-given", "empty"])
def test_without_them_there_is_no_field_and_no_warn(name, env, tmp_path, tools):
    """A guard: it holds on the previous scripts too."""
    result, item = upload(name, tmp_path, tools, env=env)
    assert concurrency(item) == {}
    assert "WARN: concurrency" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", ["gromacs", "lammps"])
def test_each_readme_lists_both_fields_after_wall_time_s(name):
    names = re.findall(r"^\| `([a-z0-9_]+)` \|", (rh.REPO / README[name]).read_text(), re.M)
    i = names.index("wall_time_s")
    assert names[i + 1:i + 3] == list(FIELDS), names
