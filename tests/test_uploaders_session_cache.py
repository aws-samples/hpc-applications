"""The optional uploaders' AWS calls leave nothing in the home directory.

AWS CLI v2 keeps a session cache under $HOME/.aws/cli/cache (an identifier the CLI sends with its calls, no
credential). On a cluster the home directory is often shared by every node and every job, so each uploader
(Utils/record-results/Fluent-Benchmarks.sh, apps/Gromacs/dynamodb/record_to_dynamodb.sh and
apps/LAMMPS/dynamodb/record_to_dynamodb.sh) runs its put with AWS_CLI_SESSION_ID_DISABLED=true, which turns that
cache off; an older CLI ignores the variable. The Fluent uploader, which a job may source, sets it on its AWS call
alone, never in the job's environment.

These tests run the three uploaders with a synthetic job's environment and the stub aws of tests/recorder_harness.py,
which, like AWS CLI v2, writes the cache unless the variable is true, and a HOME of the test's own. Every value is
synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_session_cache.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def puts(result: rh.Result) -> list[dict]:
    return [call for call in result.stubs.aws_calls() if "put-item" in call["args"]]


@pytest.mark.parametrize("name", sorted(rh.UPLOADERS))
def test_the_put_runs_without_a_session_cache(name, tmp_path, tools):
    result = rh.run_uploader(name, tmp_path, tools)
    assert result.returncode == 0, result.stderr
    (call,) = puts(result)
    assert call["env"]["AWS_CLI_SESSION_ID_DISABLED"] == "true"
    assert sorted(p.relative_to(result.home).as_posix() for p in result.home.rglob("*")) == []


@pytest.mark.parametrize("name", sorted(rh.UPLOADERS))
def test_the_row_is_still_stored(name, tmp_path, tools):
    result = rh.run_uploader(name, tmp_path, tools)
    assert result.returncode == 0, result.stderr
    (row,) = result.stubs.rows(rh.UPLOADER_TABLES[name]).values()
    assert row == rh.uploader_item(name, tmp_path)


def test_a_job_that_sources_the_fluent_uploader_keeps_its_environment(tmp_path, tools):
    job = tmp_path / "job.sh"
    job.write_text('. "$1"\nprintf "%s\\n" "${AWS_CLI_SESSION_ID_DISABLED-unset}" > "$2"\n')
    seen = tmp_path / "seen.txt"
    result = rh.run_uploader("fluent", tmp_path, tools, str(rh.UPLOADERS["fluent"]), str(seen), script=job)
    assert result.returncode == 0, result.stderr
    assert seen.read_text() == "unset\n"
    assert len(result.stubs.rows(rh.UPLOADER_TABLES["fluent"])) == 1
