"""Each optional uploader writes a row once.

Each uploader puts its record with a condition on its table's key, so DynamoDB refuses a put for a key the table
already holds and leaves that row as it was: attribute_not_exists(job_id) for the GROMACS and LAMMPS uploaders, whose
tables are keyed by job_id and config (DynamoDB checks the item with the same key), and
attribute_not_exists(working_dir) for the Fluent uploader. A refused put says so in a NOTE, with the path of the kept
JSON, and ends with status 0, as before; any other refused write keeps the AWS CLI's message and its status (the
GROMACS and LAMMPS uploaders still exit 0, with their WARNING). The CLI's error goes to a file beside the JSON, removed
after the put.

These tests run the three uploaders with a synthetic job's environment against the stub table of
tests/recorder_harness.py, which keeps the uploaders' tables by those keys and refuses a second put of a key only when
the put carries the condition, as DynamoDB does. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_write_once.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NAMES = sorted(rh.UPLOADERS)
CONDITIONS = {"fluent": "attribute_not_exists(working_dir)", "gromacs": "attribute_not_exists(job_id)",
              "lammps": "attribute_not_exists(job_id)"}
# A second run of the same job that measured another value: the same key, another record.
SECOND = {"fluent": {"fluent_out": rh.FLUENT_OUT.replace("1000.0", "2000.0")},
          "gromacs": {"env": {"NS_PER_DAY": "200.5"}}, "lammps": {"env": {"LOOP_TIME": "50.5"}}}


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def put_args(result: rh.Result) -> list[str]:
    (call,) = [call for call in result.stubs.aws_calls() if "put-item" in call["args"]][-1:]
    return call["args"]


def held(name: str, work) -> str:
    """What the NOTE names as the key the table already holds."""
    if name == "fluent":
        return f"working_dir={work / 'run'}"
    config = "1N-192rpn-benchMEM" if name == "gromacs" else "1N-192rpn-lj-s8"
    return f"job_id=1001 config={config}"


@pytest.mark.parametrize("name", NAMES)
def test_the_put_carries_the_condition_on_the_tables_key(name, tmp_path, tools):
    result = rh.run_uploader(name, tmp_path, tools)
    assert result.returncode == 0, result.stderr
    args = put_args(result)
    assert args[args.index("--condition-expression") + 1] == CONDITIONS[name]
    assert len(result.stubs.rows(rh.UPLOADER_TABLES[name])) == 1


@pytest.mark.parametrize("name", NAMES)
def test_a_second_upload_of_a_key_is_refused_and_the_row_kept(name, tmp_path, tools):
    first = rh.run_uploader(name, tmp_path, tools)
    assert first.returncode == 0, first.stderr
    stored = rh.uploader_item(name, tmp_path)
    second = rh.run_uploader(name, tmp_path, tools, stubs=first.stubs, **SECOND[name])
    assert second.returncode == 0, second.stderr
    table, json_file = rh.UPLOADER_TABLES[name], rh.uploader_json(name, tmp_path)
    shown = json_file.name if name == "fluent" else str(json_file)
    assert (f"NOTE: {table} already holds {held(name, tmp_path)}; nothing was written (a row is written once).\n"
            f"      The JSON is kept at {shown}.\n") in second.stderr
    assert "ConditionalCheckFailedException" not in second.stderr
    assert "DynamoDB record stored" not in second.stdout
    assert list(first.stubs.rows(table).values()) == [stored]
    assert rh.uploader_item(name, tmp_path) != stored


@pytest.mark.parametrize("name", NAMES)
def test_another_key_stores_a_second_row(name, tmp_path, tools):
    first = rh.run_uploader(name, tmp_path / "one", tools)
    other = {"env": {"SLURM_JOB_ID": "1002"}} if name != "fluent" else {}
    second = rh.run_uploader(name, tmp_path / "two", tools, stubs=first.stubs, **other)
    assert (first.returncode, second.returncode) == (0, 0), second.stderr
    assert "already holds" not in second.stderr
    assert len(first.stubs.rows(rh.UPLOADER_TABLES[name])) == 2


@pytest.mark.parametrize("name", NAMES)
def test_a_denied_put_keeps_its_message_and_status(name, tmp_path, tools):
    result = rh.run_uploader(name, tmp_path, tools, aws_mode="deny")
    assert "(AccessDeniedException)" in result.stderr
    assert "already holds" not in result.stderr
    if name == "fluent":
        assert result.returncode == 254
    else:
        assert result.returncode == 0
        assert "WARNING: DynamoDB put-item failed; record JSON preserved at" in result.stderr
    assert result.stubs.tables() == {}


@pytest.mark.parametrize("name", NAMES)
def test_no_error_file_is_left(name, tmp_path, tools):
    stored = rh.run_uploader(name, tmp_path / "table", tools)
    rh.run_uploader(name, tmp_path / "table", tools, stubs=stored.stubs)
    rh.run_uploader(name, tmp_path / "deny", tools, aws_mode="deny")
    assert sorted(p.name for p in tmp_path.rglob("*.put-error")) == []
