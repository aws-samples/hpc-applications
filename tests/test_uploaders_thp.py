"""The optional uploaders record the transparent huge pages setting during the run, as the recorders do.

THP_ENABLED, when the job gives it, is recorded as thp_enabled when it is always, madvise or never; any other value is
left out with "WARN: thp_enabled: '<value>' is not always, madvise or never; left out.", and the node is then not
read for it. Otherwise the uploader reads the bracketed word of /sys/kernel/mm/transparent_hugepage/enabled on its
node (under RECORDER_SYSROOT, which these tests set) and keeps it only when it is one of the three. The field follows
kernel in the GROMACS and LAMMPS records, and kernel_version in the Fluent record.

These tests run the three uploaders with a synthetic job's environment and node files against the stub table of
tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_thp.py -q
"""

from __future__ import annotations

import re

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

NAMES = sorted(rh.UPLOADERS)
README = {"gromacs": "apps/Gromacs/dynamodb/README.md", "lammps": "apps/LAMMPS/dynamodb/README.md"}
THP_FILE = "sys/kernel/mm/transparent_hugepage/enabled"
FORMS = {"always": "[always] madvise never\n", "madvise": "always [madvise] never\n",
         "never": "always madvise [never]\n"}


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def upload(name: str, work, tools, thp_file: str | None = None, env: dict | None = None) -> tuple[rh.Result, dict]:
    """Run one uploader with the node's THP file (none when it is None); it must end with status 0 and store the JSON
    it wrote. Returns the result and that record."""
    if thp_file is not None:
        path = work / "sysroot" / THP_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(thp_file)
    result = rh.run_uploader(name, work, tools, env=env)
    assert result.returncode == 0, result.stderr
    item = rh.uploader_item(name, work)
    assert list(result.stubs.rows(rh.UPLOADER_TABLES[name]).values()) == [item]
    return result, item


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("setting", list(FORMS))
def test_the_nodes_setting_is_recorded(name, setting, tmp_path, tools):
    result, item = upload(name, tmp_path, tools, thp_file=FORMS[setting])
    assert item["thp_enabled"] == setting
    assert "thp_enabled" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
def test_the_field_follows_the_kernel(name, tmp_path, tools):
    _, item = upload(name, tmp_path, tools, thp_file=FORMS["madvise"])
    keys = list(item)
    assert keys[keys.index("kernel_version" if name == "fluent" else "kernel") + 1] == "thp_enabled", keys


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("given", ["always", "madvise", "never"])
def test_a_given_setting_wins_over_the_node(name, given, tmp_path, tools):
    other = FORMS["always"] if given == "never" else FORMS["never"]
    result, item = upload(name, tmp_path, tools, thp_file=other, env={"THP_ENABLED": given})
    assert item["thp_enabled"] == given
    assert "WARN: thp_enabled" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("given", ["Always", "[madvise]", "on", "madvise never"])
def test_a_given_value_of_another_form_is_left_out_with_a_warn_and_the_node_is_not_read(name, given, tmp_path,
                                                                                       tools):
    result, item = upload(name, tmp_path, tools, thp_file=FORMS["always"], env={"THP_ENABLED": given})
    assert "thp_enabled" not in item
    assert f"WARN: thp_enabled: '{given}' is not always, madvise or never; left out.\n" in result.stderr, \
        result.stderr


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("thp_file", [None, "always madvise never\n", "[sometimes] never\n", ""],
                         ids=["no-file", "no-bracketed-word", "another-word", "empty-file"])
def test_a_node_with_no_setting_of_the_three_gives_no_field_and_no_warn(name, thp_file, tmp_path, tools):
    """A guard: it holds on the previous scripts too."""
    result, item = upload(name, tmp_path, tools, thp_file=thp_file)
    assert "thp_enabled" not in item
    assert "thp_enabled" not in result.stderr, result.stderr


@pytest.mark.parametrize("name", ["gromacs", "lammps"])
def test_each_readme_lists_thp_enabled_after_kernel(name):
    names = re.findall(r"^\| `([a-z0-9_]+)` \|", (rh.REPO / README[name]).read_text(), re.M)
    assert names[names.index("kernel") + 1] == "thp_enabled", names
