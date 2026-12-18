"""The GROMACS and LAMMPS uploaders record the run's Region under the recorders' rule.
The region recorded is RUN_REGION when the job sets it, else REGION (the launcher reads it from the instance
metadata), and only when it is a Region name: ^[a-z]{2}(-[a-z]+)+-[0-9]+$, tested in the C locale, since in some
locales [a-z] leaves out i. Any other value, a proxy's page, a zone name, capitals, other text or a second line, is
recorded empty, with "WARN: region: '<value>' is not a Region name; recorded empty.", as when the launcher reads none.
REGION may be unset.

These tests run the two uploaders with a synthetic job's environment against the stub table of
tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_region.py -q
"""

from __future__ import annotations

import subprocess

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NAMES = ["gromacs", "lammps"]
NOT_REGIONS = {"proxy-page": "<html><body>Access denied by the proxy</body></html>", "zone": "us-east-2b",
               "capitals": "US-EAST-2", "other-text": "unknown", "second-line": "us-east-2\neu-north-1"}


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
def test_run_region_wins_over_region(name, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"RUN_REGION": "eu-north-1", "REGION": "us-east-2"})
    assert item["region"] == "eu-north-1"
    assert "WARN: region" not in result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("value", list(NOT_REGIONS.values()), ids=list(NOT_REGIONS))
def test_a_value_that_is_not_a_region_name_is_recorded_empty(name, value, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"REGION": value})
    assert item["region"] == ""
    assert f"WARN: region: '{value}' is not a Region name; recorded empty.\n" in result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_a_run_region_that_is_not_a_region_name_is_not_replaced_by_region(name, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"RUN_REGION": "eu-north-1b", "REGION": "us-east-2"})
    assert item["region"] == ""
    assert "WARN: region: 'eu-north-1b' is not a Region name; recorded empty.\n" in result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_region_may_be_unset(name, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"REGION": None})
    assert item["region"] == ""
    assert "WARN: region" not in result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("value", ["us-east-2", ""], ids=["region-name", "empty"])
def test_a_region_name_or_none_is_recorded_as_given(name, value, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, env={"REGION": value})
    assert item["region"] == value
    assert "WARN: region" not in result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_a_region_with_an_i_is_kept_in_a_turkish_locale(name, tmp_path, tools):
    """In a Turkish locale [a-z] leaves out i, so a Region name is tested in the C locale."""
    if "tr_TR.utf8" not in subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split():
        pytest.skip("the tr_TR.UTF-8 locale is not installed")
    result, item = upload(name, tmp_path, tools, env={"REGION": "il-central-1", "LC_ALL": "tr_TR.UTF-8"})
    assert item["region"] == "il-central-1"
    assert "WARN: region" not in result.stderr
