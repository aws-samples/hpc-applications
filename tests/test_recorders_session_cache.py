"""The recorders' AWS calls leave nothing in the home directory.

AWS CLI v2 keeps a session cache under $HOME/.aws/cli/cache (an identifier the CLI sends with its calls, no
credential). On a cluster the home directory is often shared by every node and every job, so each recorder runs its
AWS call with AWS_CLI_SESSION_ID_DISABLED=true, which turns that cache off; an older CLI ignores the variable.

These tests run all twelve recorders with the stub aws of tests/recorder_harness.py, which, like AWS CLI v2, writes
the cache unless the variable is true, and a HOME of the test's own. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_session_cache.py -q
"""
from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


@pytest.mark.parametrize("app", rh.APPS)
def test_the_put_runs_without_a_session_cache(app, tmp_path, tools):
    result = rh.run_recorder(app, tmp_path, tools)
    assert result.returncode == 0, result.stderr
    calls = result.stubs.aws_calls()
    assert [call["args"][:2] for call in calls] == [["dynamodb", "put-item"]]
    assert calls[0]["env"]["AWS_CLI_SESSION_ID_DISABLED"] == "true"
    assert sorted(p.relative_to(result.home).as_posix() for p in result.home.rglob("*")) == []


@pytest.mark.parametrize("app", rh.APPS)
def test_the_row_is_still_stored(app, tmp_path, tools):
    result = rh.run_recorder(app, tmp_path, tools)
    assert result.returncode == 0, result.stderr
    assert "Stored in DynamoDB" in result.stdout
    (row,) = result.stubs.rows().values()
    assert (row["instance_type"], row["num_cores"], row[rh.given_time_attribute(app)]) == ("hpc7a.96xlarge", 192, 100)
    assert row == result.saved_item()
