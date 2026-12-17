"""Each recorder records the version of the MPI the run names: as given, or read from the mpirun on the PATH only when
that mpirun is the MPI --mpi names (or --mpi is not given).

A recorder read the MPI version from the mpirun on the PATH whatever MPI the run named, so a run that named its own MPI
(an application's Intel MPI, or GROMACS's Thread-MPI) was recorded with the version of another MPI. Each application's
dynamodb/record-benchmark.sh now takes --mpi-version VER (or MPI_VERSION; the flag wins). A given version must read as
a version (a digit first, then up to 31 letters, digits and . _ + -): otherwise it is left out, with a WARN. With none
given, the version comes from `mpirun --version` when no MPI is named or the MPI named is that mpirun's (intel or impi
for Intel MPI; openmpi, open-mpi, open mpi or ompi for Open MPI, in any case); otherwise no version is recorded, and a
NOTE says so. With no mpirun on the PATH nothing is read and nothing is said, as before.

These tests run all twelve recorders with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py and a stub mpirun that prints an Open MPI or an Intel MPI version line. Every
value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorders_mpi.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

# What the stub mpirun prints for `mpirun --version`: synthetic version numbers.
OPEN_MPI = 'echo "mpirun (Open MPI) 9.1.2"\n'
INTEL_MPI = 'echo "Intel(R) MPI Library for Linux* OS, Version 2099.1 Build 20990101 (id: 0000000)"\n'
STUBS = {"open": OPEN_MPI, "intel": INTEL_MPI}

# The synthetic run description of the harness without its --mpi openmpi.
RUN_ARGS = tuple(a for i, a in enumerate(rh.RUN_ARGS)
                 if not (a == "--mpi" or (i > 0 and rh.RUN_ARGS[i - 1] == "--mpi")))

NOT_RECORDED = "NOTE: mpi-version not recorded: the mpirun on the PATH is not the MPI the run names ({named}); " \
               "give --mpi-version."


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def record(app, work, tools, *args, mpirun: str | None = "open", env: dict | None = None):
    """Record the synthetic run with --no-put, a stub mpirun (or none) and the given arguments."""
    stubs = rh.Stubs(work)
    if mpirun is not None:
        stubs.tool("mpirun", STUBS[mpirun])
    result = rh.run_recorder(app, work, tools, *RUN_ARGS, "--no-put", *args, full=False, stubs=stubs, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


def mpi_entries(item: dict) -> tuple[str, list[str]]:
    """The item's mpi_implementation and its libraries' mpi: and mpi-version: entries."""
    libraries = item.get("libraries", [])
    return item.get("mpi_implementation", ""), [x for x in libraries if x.startswith(("mpi:", "mpi-version:"))]


@pytest.mark.parametrize("app", rh.APPS)
def test_a_given_version_is_recorded_as_given(app, tmp_path, tools):
    item, result = record(app, tmp_path, tools, "--mpi", "intelmpi", "--mpi-version", "2099.1.0")
    assert mpi_entries(item) == ("intelmpi", ["mpi:intelmpi", "mpi-version:2099.1.0"]), item
    assert "mpi-version" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_the_environment_gives_the_version(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, "--mpi", "intelmpi", env={"MPI_VERSION": "2099.1.0"})
    assert mpi_entries(item) == ("intelmpi", ["mpi:intelmpi", "mpi-version:2099.1.0"]), item


@pytest.mark.parametrize("app", rh.APPS)
def test_the_flag_wins_over_the_environment(app, tmp_path, tools):
    item, _ = record(app, tmp_path, tools, "--mpi", "intelmpi", "--mpi-version", "2099.1.0",
                     env={"MPI_VERSION": "1.0.0"})
    assert mpi_entries(item) == ("intelmpi", ["mpi:intelmpi", "mpi-version:2099.1.0"]), item


@pytest.mark.parametrize("named", ["tmpi", "intelmpi"])
@pytest.mark.parametrize("app", rh.APPS)
def test_another_mpi_named_gets_no_version_from_the_path(app, named, tmp_path, tools):
    """The mpirun on the PATH is Open MPI's, and the run names another MPI: no version, and the NOTE."""
    item, result = record(app, tmp_path, tools, "--mpi", named)
    assert mpi_entries(item) == (named, [f"mpi:{named}"]), item
    assert NOT_RECORDED.format(named=named) in result.stderr, result.stderr


@pytest.mark.parametrize("value", ["4.1.7;x", "v4"])
@pytest.mark.parametrize("app", rh.APPS)
def test_a_value_that_is_not_a_version_is_left_out_with_a_warn(app, value, tmp_path, tools):
    """A bad version given is left out, and the mpirun on the PATH does not stand in for it."""
    item, result = record(app, tmp_path, tools, "--mpi", "openmpi", "--mpi-version", value)
    assert mpi_entries(item) == ("openmpi", ["mpi:openmpi"]), item
    assert f"WARN: mpi-version: '{value}' is not a version; left out." in result.stderr, result.stderr


@pytest.mark.parametrize("mpirun, implementation, version", [("open", "openmpi", "9.1.2"),
                                                             ("intel", "intelmpi", "2099.1")])
@pytest.mark.parametrize("app", rh.APPS)
def test_with_no_mpi_named_the_path_gives_both(app, mpirun, implementation, version, tmp_path, tools):
    """Guard: with no --mpi, the mpirun on the PATH gives the implementation and its version, as before."""
    item, result = record(app, tmp_path, tools, mpirun=mpirun)
    assert mpi_entries(item) == (implementation, [f"mpi:{implementation}", f"mpi-version:{version}"]), item
    assert "mpi-version" not in result.stderr, result.stderr


@pytest.mark.parametrize("mpirun, named, version", [("open", "openmpi", "9.1.2"), ("open", "OpenMPI-4", "9.1.2"),
                                                    ("intel", "intelmpi", "2099.1"), ("intel", "impi", "2099.1")])
@pytest.mark.parametrize("app", rh.APPS)
def test_the_mpi_named_is_the_one_on_the_path(app, mpirun, named, version, tmp_path, tools):
    """Guard: the run names the MPI of the mpirun on the PATH (in any case), so its version is recorded."""
    item, result = record(app, tmp_path, tools, "--mpi", named, mpirun=mpirun)
    assert mpi_entries(item) == (named, [f"mpi:{named}", f"mpi-version:{version}"]), item
    assert "mpi-version" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_with_no_mpirun_on_the_path_nothing_is_read_or_said(app, tmp_path, tools):
    """Guard: no mpirun on the PATH: no version, and no NOTE, as before."""
    item, result = record(app, tmp_path, tools, "--mpi", "openmpi", mpirun=None)
    assert mpi_entries(item) == ("openmpi", ["mpi:openmpi"]), item
    assert "mpi-version" not in result.stderr, result.stderr


@pytest.mark.parametrize("app", rh.APPS)
def test_help_names_the_option(app, tmp_path, tools):
    result = rh.run(rh.recorder(app), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --mpi-version VER ")]
    assert lines[start - 1].startswith("    --mpi NAME "), lines[start - 1]
    text = " ".join(line.strip() for line in lines[start:start + 4])
    assert "Version of that MPI (or MPI_VERSION;" in text, text
    assert "read from the mpirun on the PATH when that mpirun is the MPI --mpi names" in text, text
