"""Each recorder records the transparent huge pages setting during the run.

A record said nothing of the node's transparent huge pages (THP) setting, although it can change a run's time. Each
application's dynamodb/record-benchmark.sh now stores thp_enabled: --thp-enabled MODE (or THP_ENABLED; the flag wins)
as given, else the bracketed word of /sys/kernel/mm/transparent_hugepage/enabled on the node that runs it. Only
always, madvise or never counts: a given value of another form is left out with a WARN, and the node is then not read
for it; a file of another form, or none, gives nothing and no message. A --char or --metric thp_enabled given by the
caller wins, and the item holds the name once. The node's file is read under RECORDER_SYSROOT, which every test here
points at a directory of its own.

These tests run all twelve recorders with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_thp.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

MADVISE = "always [madvise] never"
NOT_MODES = ("Always", "[madvise]", "on", "madvise never")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def sysroot(work, enabled: str | None) -> str:
    """A directory standing for the node's root, with sys/kernel/mm/transparent_hugepage/enabled when given."""
    root = work / "sysroot"
    root.mkdir()
    if enabled is not None:
        path = root / "sys" / "kernel" / "mm" / "transparent_hugepage" / "enabled"
        path.parent.mkdir(parents=True)
        path.write_text(enabled + "\n")
    return str(root)


def record(app, work, tools, *args, enabled: str | None = MADVISE, env: dict | None = None):
    """Record the synthetic run with --no-put, the given arguments and a node whose THP file holds `enabled`."""
    result = rh.run_recorder(app, work, tools, "--no-put", *args,
                             env={"RECORDER_SYSROOT": sysroot(work, enabled), **(env or {})})
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


@pytest.mark.parametrize("enabled, expected", [
    ("always [madvise] never", "madvise"),
    ("[always] madvise never", "always"),
    ("always madvise [never]", "never")])
@pytest.mark.parametrize("app", rh.APPS)
def test_the_nodes_file_gives_the_setting(app, enabled, expected, tmp_path, tools):
    item, result = record(app, tmp_path, tools, enabled=enabled)
    assert item["thp_enabled"] == expected, item
    assert "thp" not in result.stderr, result.stderr
    (saved_file,) = result.saved()
    assert rh.raw_item(saved_file)["thp_enabled"] == {"S": expected}, saved_file.read_text()


@pytest.mark.parametrize("args, env, expected", [
    (("--thp-enabled", "always"), None, "always"),
    ((), {"THP_ENABLED": "never"}, "never")])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_given_value_wins_over_the_nodes_file(app, args, env, expected, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, *args, env=env)
    assert item["thp_enabled"] == expected, item


@pytest.mark.parametrize("app", rh.APPS)
def test_the_flag_wins_over_the_environment(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, "--thp-enabled", "always", env={"THP_ENABLED": "never"})
    assert item["thp_enabled"] == "always", item


@pytest.mark.parametrize("value", NOT_MODES)
@pytest.mark.parametrize("app", rh.APPS)
def test_a_given_value_of_another_form_is_left_out_and_the_node_is_not_read(app, value, tmp_path, tools):
    item, result = record(app, tmp_path, tools, "--thp-enabled", value)
    assert "thp_enabled" not in item, item
    assert f"WARN: thp_enabled: '{value}' is not always, madvise or never; left out." in result.stderr, result.stderr


@pytest.mark.parametrize("enabled", [None, "always madvise never", "[sometimes] never"])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_node_with_no_setting_gives_no_field_and_no_message(app, enabled, tmp_path, tools):
    """Guard: no file, a file with no bracketed word, or a bracketed word that is not a mode gives nothing."""
    item, result = record(app, tmp_path, tools, enabled=enabled)
    assert "thp_enabled" not in item, item
    assert "thp" not in result.stderr, result.stderr


@pytest.mark.parametrize("option, pair, expected", [
    ("--char", "thp_enabled=x", "x"),
    ("--metric", "thp_enabled=7", 7)])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_name_given_by_the_caller_wins_and_gives_one_key(app, option, pair, expected, tmp_path, tools):
    """Guard: the caller's thp_enabled is stored as given, once, whatever the node's file says."""
    item, result = record(app, tmp_path, tools, option, pair)
    assert item["thp_enabled"] == expected, item
    (saved_file,) = result.saved()
    assert saved_file.read_text().count('"thp_enabled"') == 1, saved_file.read_text()


@pytest.mark.parametrize("app", rh.APPS)
def test_help_names_the_option(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --thp-enabled MODE ")]
    assert lines[start - 1].startswith("    --os NAME "), lines[start - 1]
    text = " ".join(line.strip() for line in lines[start:start + 5])
    assert ("Transparent huge pages during the run: always, madvise or never (or THP_ENABLED; default: the "
            "bracketed word of /sys/kernel/mm/transparent_hugepage/enabled on the node that runs this script).") \
        in text, text
