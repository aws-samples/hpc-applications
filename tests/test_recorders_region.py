"""Each recorder records the AWS Region the run was made in: as given with --run-region (or RUN_REGION), else from the
instance metadata's placement/region.

A record said which Region its table was in (--region) but not where the run was made, so two runs of one
configuration in two Regions could not be told apart. Each application's dynamodb/record-benchmark.sh now stores
`region`: the value of --run-region REGION or RUN_REGION (the flag wins), or the instance metadata's answer at
placement/region, asked with the same IMDSv2 requests and limits as the instance type. Only a Region name counts
(^[a-z]{2}(-[a-z]+)+-[0-9]+$, tested in the C locale): a given value of another form is left out with a WARN, and the
instance metadata is then not asked, so a replay never takes the replaying host's Region; a metadata answer of
another form (a zone, a proxy's page, an HTTP error) or no answer gives no region and no message. A --char region=...
that is not empty wins over both. --region stays the Region of the table the row is put in.

These tests run all twelve recorders with the stubs of tests/recorder_harness.py: a stub curl that answers the
instance metadata from a dict, and a stub aws that keeps a table. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_region.py -q
"""

from __future__ import annotations

import json
import re
import subprocess

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

METADATA = {"placement/region": "eu-north-1"}
REGION_PATH = "http://169.254.169.254/latest/meta-data/placement/region"
NOT_REGIONS = ("EU-North-1", "eu-north", "us-east-1a", "eu-north-1;x")
ROW_ID = "synthetic-row-1"


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(app, work, tools, *args, imds: dict | None = None, env: dict | None = None):
    """Record the synthetic run with --no-put; the saved JSON as plain values, and the result."""
    result = rh.run_recorder(app, work, tools, "--no-put", *args, imds=imds, env=env)
    assert result.returncode == 0, result.stderr
    (saved,) = result.saved()
    text = saved.read_text()
    assert text.count('"region"') <= 1, text
    return rh.plain(json.loads(text)), result


def asked_for_the_region(result: rh.Result) -> bool:
    return any(REGION_PATH in call for call in result.stubs.curl_calls())


@pytest.mark.parametrize("app", rh.APPS)
def test_the_metadata_region_is_recorded(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools, imds=METADATA)
    assert item["region"] == "eu-north-1", item
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("given", ["flag", "variable"])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_given_region_beats_the_metadata_which_is_not_asked(app, given, tmp_path, tools):
    args, env = (("--run-region", "us-gov-west-1"), None) if given == "flag" else ((), {"RUN_REGION": "us-gov-west-1"})
    item, result = record(app, tmp_path, tools, *args, imds=METADATA, env=env)
    assert item["region"] == "us-gov-west-1", item
    assert not asked_for_the_region(result), result.stubs.curl_calls()


@pytest.mark.parametrize("app", rh.APPS)
def test_the_flag_wins_over_the_variable(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, "--run-region", "ap-southeast-2", imds=METADATA,
                     env={"RUN_REGION": "us-gov-west-1"})
    assert item["region"] == "ap-southeast-2", item


@pytest.mark.parametrize("value", NOT_REGIONS)
@pytest.mark.parametrize("app", rh.APPS)
def test_a_given_value_that_is_not_a_region_name_is_left_out_with_a_warn(app, value, tmp_path, tools):
    """The bad value is left out, and the metadata's Region does not stand in for it."""
    item, result = record(app, tmp_path, tools, "--run-region", value, imds=METADATA)
    assert "region" not in item, item
    assert f"WARN: region: '{value}' is not a Region name; left out." in result.stderr, result.stderr
    assert not asked_for_the_region(result), result.stubs.curl_calls()


@pytest.mark.parametrize("app", rh.APPS)
def test_a_variable_that_is_not_a_region_name_is_left_out_with_a_warn(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools, imds=METADATA, env={"RUN_REGION": "eu-north"})
    assert "region" not in item, item
    assert "WARN: region: 'eu-north' is not a Region name; left out." in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_region_name_with_an_i_reads_in_a_turkish_locale(app, tmp_path, tools):
    """In a Turkish locale [a-z] leaves out i, so a Region name is tested in the C locale."""
    if "tr_TR.utf8" not in subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split():
        pytest.skip("the tr_TR.UTF-8 locale is not installed")
    turkish = {"LC_ALL": "tr_TR.UTF-8"}
    item, result = record(app, tmp_path / "metadata", tools, imds={"placement/region": "il-central-1"}, env=turkish)
    assert item["region"] == "il-central-1", item
    item, result = record(app, tmp_path / "flag", tools, "--run-region", "il-central-1", env=turkish)
    assert item["region"] == "il-central-1", item
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_the_region_option_stays_the_tables_region(app, tmp_path, tools):
    """--region is where the row is put; the row's region is where the run was made."""
    result = rh.run_recorder(app, tmp_path, tools, "--id", ROW_ID, "--region", "eu-west-1", imds=METADATA)
    assert result.returncode == 0, result.stderr
    (call,) = result.stubs.aws_calls()
    args = call["args"]
    assert args[args.index("--region") + 1] == "eu-west-1", args
    assert result.stubs.rows()[ROW_ID]["region"] == "eu-north-1"


@pytest.mark.parametrize("answer", ["zone", "page", "error"])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_zone_a_page_or_an_error_from_the_metadata_gives_no_region(app, answer, tmp_path, tools):
    """Guard: only a Region name counts; anything else is no answer, with no message."""
    imds = {"zone": {"placement/region": "eu-north-1b"},
            "page": {"placement/region": "<html><body>Request denied by proxy.example.com</body></html>"},
            "error": {}}[answer]
    item, result = record(app, tmp_path, tools, imds=imds)
    assert "region" not in item, item
    assert "WARN" not in result.stderr and "proxy.example.com" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_off_ec2_there_is_no_region(app, tmp_path, tools):
    """Guard: no instance metadata (the stub curl cannot connect): no region and no message."""
    item, result = record(app, tmp_path, tools)
    assert "region" not in item, item
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_char_region_wins(app, tmp_path, tools):
    """Guard: --char region=x gives one region, x."""
    item, _ = record(app, tmp_path, tools, "--char", "region=x", imds=METADATA)
    assert item["region"] == "x", item


@pytest.mark.parametrize("app", rh.APPS)
def test_an_empty_char_region_adds_nothing_and_the_metadata_region_stands(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, "--char", "region=", imds=METADATA)
    assert item["region"] == "eu-north-1", item


@pytest.mark.parametrize("app", rh.APPS)
def test_the_region_request_is_imdsv2_with_a_time_limit_and_fails_on_an_http_error(app, tmp_path, tools):
    _, result = record(app, tmp_path, tools, imds=METADATA)
    calls = result.stubs.curl_calls()
    (index,) = [i for i, call in enumerate(calls) if REGION_PATH in call]
    assert index > 0 and any(a.endswith("/latest/api/token") for a in calls[index - 1]), calls
    for call in calls[index - 1:index + 1]:
        assert any(a == "--fail" or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", a) for a in call), call
        for option in ("--connect-timeout", "--max-time"):
            assert option in call and 1 <= float(call[call.index(option) + 1]) <= 5, call
    assert "X-aws-ec2-metadata-token: stub-token" in calls[index], calls[index]


@pytest.mark.parametrize("app", rh.APPS)
def test_help_names_the_option(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --run-region REGION ")]
    assert lines[start - 1].startswith("    --region REGION "), lines[start - 1]
    text = " ".join(line.strip() for line in lines[start:start + 3])
    assert "AWS Region the run was made in (or RUN_REGION;" in text, text
    assert "--region is the table's." in text, text
