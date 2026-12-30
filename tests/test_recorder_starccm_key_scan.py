"""The STAR-CCM+ recorder refuses a record that holds the Power-on-Demand licence key.

The launchers give STAR-CCM+ the PoD key in LM_PROJECT, set from PODKEY, which they take from their -l option, PODLIC
or Parameter Store, and a record may be attached to a public issue. apps/StarCCM/dynamodb/record-benchmark.sh now
checks the record it assembled, before it prints or writes it: for each of LM_PROJECT, PODLIC and PODKEY whose value
has 8 characters or more, the record must not hold the value, its JSON-escaped form, its base64 at any of the three
byte alignments (the part that does not depend on the bytes around it) or the base64 of LM_PROJECT=<value> without
its padding. Else the recorder prints an ERROR that names the variable, never the value, and exits 1, with no JSON,
in every mode; with such a value and no base64 command it stops the same way. xtrace is off while the check runs.
--help says so.

These tests run the STAR-CCM+ recorder with --no-put (the record is saved as a JSON file, and AWS is not called) or
--dry-run, with the stubs of tests/recorder_harness.py and a synthetic key.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_starccm_key_scan.py -q
"""

from __future__ import annotations

import base64

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

KEY = "Zq7xW2vR9tLp4mNs"
REFUSED = "(the PoD key) or a base64 form of it; nothing recorded."


def b64(data: str) -> str:
    return base64.b64encode(data.encode()).decode()


def forms(key: str) -> list[str]:
    """The key, its base64 at the three byte alignments (the part that does not depend on the bytes around it) and
    the base64 of LM_PROJECT=<key> without its padding."""
    parts = [key]
    for offset in range(3):
        encoded = base64.b64encode(b"\0" * offset + key.encode()).decode()
        parts.append(encoded[4 if offset else 0:4 * ((offset + len(key.encode())) // 3)])
    return parts + [b64(f"LM_PROJECT={key}").rstrip("=")]


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


@pytest.fixture(scope="session")
def tools_without_base64(tmp_path_factory):
    directory = rh.host_tools(tmp_path_factory.mktemp("host-tools-no-base64"))
    (directory / "base64").unlink(missing_ok=True)
    return directory


def record(work, tools, *args, env: dict | None = None):
    return rh.run_recorder("StarCCM", work, tools, "--no-put", *args, env=env)


def assert_refused(result, variable: str = "LM_PROJECT", key: str = KEY):
    assert result.returncode == 1, (result.returncode, result.stderr)
    assert f"ERROR: the record holds the value of {variable} {REFUSED}" in result.stderr, result.stderr
    assert key not in result.stderr and key not in result.stdout, (result.stdout, result.stderr)
    assert result.saved() == [], result.saved()


def test_the_key_in_a_char_value_is_refused(tmp_path, tools):
    assert_refused(record(tmp_path, tools, "--char", f"note=run with {KEY}", env={"LM_PROJECT": KEY}))


def test_the_key_is_refused_with_dry_run_too(tmp_path, tools):
    result = rh.run_recorder("StarCCM", tmp_path, tools, "--dry-run", "--char", f"note={KEY}",
                             env={"LM_PROJECT": KEY})
    assert_refused(result)
    assert "{" not in result.stdout, result.stdout


def test_the_key_in_the_case_name_is_refused(tmp_path, tools):
    assert_refused(record(tmp_path, tools, "--case", KEY, env={"LM_PROJECT": KEY}))


@pytest.mark.parametrize("prefix", ["", "x", "xy"], ids=["alignment-0", "alignment-1", "alignment-2"])
def test_the_key_s_base64_at_each_alignment_is_refused(tmp_path, tools, prefix):
    assert_refused(record(tmp_path, tools, "--char", f"blob={b64(prefix + KEY + '!!')}", env={"LM_PROJECT": KEY}))


@pytest.mark.parametrize("padded", [True, False], ids=["padded", "unpadded"])
def test_the_base64_of_lm_project_and_the_key_is_refused(tmp_path, tools, padded):
    key = KEY + "a"
    encoded = b64(f"LM_PROJECT={key}")
    assert encoded.endswith("=")
    value = encoded if padded else encoded.rstrip("=")
    assert_refused(record(tmp_path, tools, "--char", f"env={value}", env={"LM_PROJECT": key}), key=key)


@pytest.mark.parametrize("variable", ["PODLIC", "PODKEY"])
def test_the_key_in_podlic_or_podkey_is_refused(tmp_path, tools, variable):
    assert_refused(record(tmp_path, tools, "--char", f"note={KEY}", env={variable: KEY}), variable=variable)


def test_a_key_with_a_quote_is_found_in_its_json_escaped_form(tmp_path, tools):
    key = 'Zq7x"W2vR9tLp4mN'
    assert_refused(record(tmp_path, tools, "--char", f"note={key}", env={"LM_PROJECT": key}), key=key)


def test_with_no_base64_command_a_key_value_stops_the_recorder(tmp_path, tools_without_base64):
    result = record(tmp_path, tools_without_base64, env={"LM_PROJECT": KEY})
    assert result.returncode == 1, result.stderr
    assert ("ERROR: LM_PROJECT holds a value and there is no base64 command to check the record for its base64 "
            "forms; nothing recorded.") in result.stderr, result.stderr
    assert KEY not in result.stderr and result.saved() == [], (result.stderr, result.saved())


def test_help_documents_the_key_check(tmp_path, tools):
    result = rh.run_recorder("StarCCM", tmp_path, tools, "--help", full=False)
    assert result.returncode == 0, result.stderr
    text = " ".join(result.stdout.split())
    assert ("The record is checked for the Power-on-Demand key before it is printed or written: when LM_PROJECT, "
            "PODLIC or PODKEY holds a value of 8 characters or more") in text, result.stdout
    assert "With such a value and no base64 command, it stops the same way." in text, result.stdout


def test_with_no_key_variable_set_the_run_is_recorded(tmp_path, tools):
    result = record(tmp_path, tools, "--char", f"note={KEY}")
    assert result.returncode == 0, result.stderr
    assert result.saved_item()["note"] == KEY


def test_a_value_of_7_characters_that_the_record_holds_is_not_a_key(tmp_path, tools):
    result = record(tmp_path, tools, "--char", "project=proj001", env={"LM_PROJECT": "proj001"})
    assert result.returncode == 0, result.stderr
    assert result.saved_item()["project"] == "proj001"


def test_a_key_the_record_does_not_hold_is_not_printed_under_xtrace(tmp_path, tools):
    result = record(tmp_path, tools, env={"LM_PROJECT": KEY, "SHELLOPTS": "xtrace"})
    assert result.returncode == 0, result.stderr
    assert len(result.saved()) == 1, result.saved()
    assert "+ " in result.stderr, result.stderr[:500]
    for form in forms(KEY):
        assert form not in result.stderr, form
