"""Each recorder records how the run's ranks were pinned to the cores, when the caller says so.

A record said nothing of how a run's ranks were pinned, although the pinning can change a run's time. Each
application's dynamodb/record-benchmark.sh now takes --pinning TEXT (or PINNING; the flag wins) and stores it as
pinning. Only a pinning name counts (at most 64 letters, digits and ._:,=+-, tested in the C locale): a value of
another form is left out, with a WARN. Nothing is read on the node, so with none given the record holds no pinning,
and nothing is said. A --char or --metric pinning given by the caller wins, and the item holds the name once.

These tests run all twelve recorders with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_pinning.py -q
"""

from __future__ import annotations

import subprocess

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NOT_PINNING_NAMES = ("cpubind bandwidth", "a;b", "x" * 65)


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(app, work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder(app, work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


@pytest.mark.parametrize("app", rh.APPS)
def test_a_given_pinning_is_recorded(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools, "--pinning", "flexible-cores")
    assert item["pinning"] == "flexible-cores", item
    assert "pinning" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_the_environment_gives_the_pinning(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, env={"PINNING": "compact"})
    assert item["pinning"] == "compact", item


@pytest.mark.parametrize("app", rh.APPS)
def test_the_flag_wins_over_the_environment(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, "--pinning", "flexible-cores", env={"PINNING": "compact"})
    assert item["pinning"] == "flexible-cores", item


@pytest.mark.parametrize("value", ["map_cpu:0,2,4=a+b-c_d.e", "x" * 64])
@pytest.mark.parametrize("app", rh.APPS)
def test_every_character_the_form_allows_is_kept_up_to_64(app, value, tmp_path, tools):
    item, result = record(app, tmp_path, tools, "--pinning", value)
    assert item["pinning"] == value, item
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("given", ["flag", "environment"])
@pytest.mark.parametrize("value", NOT_PINNING_NAMES)
@pytest.mark.parametrize("app", rh.APPS)
def test_a_value_that_is_not_a_pinning_name_is_left_out_with_a_warn(app, value, given, tmp_path, tools):
    if given == "flag":
        item, result = record(app, tmp_path, tools, "--pinning", value)
    else:
        item, result = record(app, tmp_path, tools, env={"PINNING": value})
    assert "pinning" not in item, item
    assert f"WARN: pinning: '{value}' is not a pinning name; left out." in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_pinning_name_with_an_i_reads_in_a_turkish_locale(app, tmp_path, tools):
    """In a Turkish locale [a-z] leaves out i, so a pinning name is tested in the C locale."""
    if "tr_TR.utf8" not in subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split():
        pytest.skip("the tr_TR.UTF-8 locale is not installed")
    item, result = record(app, tmp_path, tools, "--pinning", "mpi-default-I", env={"LC_ALL": "tr_TR.UTF-8"})
    assert item["pinning"] == "mpi-default-I", item
    assert "WARN" not in result.stderr, result.stderr


@pytest.mark.parametrize("option, pair, expected", [("--char", "pinning=caller-pin", "caller-pin"),
                                                    ("--metric", "pinning=3", 3)])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_char_or_metric_pinning_given_by_the_caller_wins(app, option, pair, expected, tmp_path, tools):
    item, result = record(app, tmp_path, tools, option, pair, "--pinning", "flexible-cores")
    assert item["pinning"] == expected, item
    (saved_file,) = result.saved()
    assert saved_file.read_text().count('"pinning"') == 1, saved_file.read_text()


@pytest.mark.parametrize("app", rh.APPS)
def test_with_none_given_there_is_no_field_and_no_message(app, tmp_path, tools):
    """Guard: nothing is read on the node, so with no pinning given the record holds none, and nothing is said."""
    item, result = record(app, tmp_path, tools)
    assert "pinning" not in item, item
    assert "pinning" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_a_char_pinning_alone_gives_one_key(app, tmp_path, tools):
    """Guard: a --char pinning=x is stored as given, once."""
    item, result = record(app, tmp_path, tools, "--char", "pinning=x")
    assert item["pinning"] == "x", item
    (saved_file,) = result.saved()
    assert saved_file.read_text().count('"pinning"') == 1, saved_file.read_text()


@pytest.mark.parametrize("app", rh.APPS)
def test_help_names_the_option(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --pinning TEXT ")]
    assert lines[start - 1].startswith("    --cores-per-node N "), lines[start - 1]
    text = " ".join(line.strip() for line in lines[start:start + 4])
    assert "How the ranks were pinned (or PINNING;" in text, text
    assert "Not read on the node." in text, text
