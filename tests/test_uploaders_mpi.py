"""Each optional uploader records the MPI the job used, never another one.
The GROMACS uploader records MPI_VERSION, which its launcher reads from the mpirun on the PATH, only when it is a
version of the Open MPI that MPI_STACK names (openmpi-4: 4.x, openmpi-5: 5.x), and keeps a version as given for a stack
it does not know. A thread-MPI run (MPI_STACK=tmpi) records none, with a NOTE: it runs no MPI library. MPI_VERSION
unknown, or no MPI_VERSION, records none. The LAMMPS uploader takes MPI_VERSION when the job gives it, else the version
of the mpirun on the PATH, only when that is the Open MPI that MPI_STACK names. The Fluent uploader takes MPI_VERSION
when the job gives it, else the Intel MPI that Fluent's log names (INTELMPI_ROOT), and no longer reads the mpirun on
the PATH: Fluent starts an MPI of its own. A version given in another form is left out with a WARN, and a field with
no version is left out of the record. The two READMEs' mpi_version rows say what the field holds.

These tests run the three uploaders with a synthetic job's environment, a stub mpirun where a test puts one on the
PATH, and the stub table of tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_uploaders_mpi.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")
# What a stub mpirun prints for --version (or -V): Open MPI's three lines, Intel MPI's first.

OPEN_MPI_4 = "mpirun (Open MPI) 4.1.7\n\nReport bugs to https://www.open-mpi.org/community/help/\n"
OPEN_MPI_5 = "mpirun (Open MPI) 5.0.9\n\nReport bugs to https://www.open-mpi.org/community/help/\n"
INTEL_MPI = "Intel(R) MPI Library for Linux* OS, Version 2021.13 Build 20240701 (id: 0a1b2c3d)\n"
# A line of Fluent's log that names the Intel MPI the run used.
FLUENT_LOG = "INTELMPI_ROOT=/opt/intel/oneapi/mpi/2021.13\n"
FLUENT_NOTE = ("NOTE: mpi not recorded: Fluent's log names no Intel MPI, and the mpirun on the PATH need not be the"
               " MPI the run used; give MPI_VERSION.\n")
README_ROWS = {
    "Gromacs": ("| `mpi_version` | S | Version of the Open MPI that `mpi_stack` names (`mpirun --version`); left out"
                " for `tmpi`, and when the `mpirun` on the PATH is not that Open MPI |"),
    "LAMMPS": ("| `mpi_version` | S | `MPI_VERSION` when the job gives it, else the version of the Open MPI that"
               " `mpi_stack` names (`mpirun --version`); left out when the `mpirun` on the PATH is not that Open"
               " MPI |"),
}


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def upload(name: str, work, tools, env: dict | None = None, mpirun: str | None = None,
           fluent_log: str | None = None) -> tuple[rh.Result, dict]:
    """Run one uploader; mpirun, when given, is what a stub mpirun on the PATH prints (each call logged to
    <work>/stub-state/mpirun.log), and fluent_log a log in Fluent's run directory. The run must end with status 0 and
    store the JSON it wrote; returns the result and that record."""
    stubs = rh.Stubs(work)
    if mpirun is not None:
        lines = "".join(f"echo '{line}'\n" for line in mpirun.splitlines())
        stubs.tool("mpirun", 'echo "$*" >> "$STUB_AWS_STATE/mpirun.log"\n' + lines)
    if fluent_log is not None:
        (work / "run").mkdir(parents=True, exist_ok=True)
        (work / "run" / "fluent-synthetic.log").write_text(fluent_log)
    result = rh.run_uploader(name, work, tools, env=env, stubs=stubs)
    assert result.returncode == 0, result.stderr
    item = rh.uploader_item(name, work)
    assert list(result.stubs.rows(rh.UPLOADER_TABLES[name]).values()) == [item]
    return result, item


def mpirun_called(work) -> bool:
    return (work / "stub-state" / "mpirun.log").exists()


def test_gromacs_thread_mpi_records_no_mpi_version(tmp_path, tools):
    result, item = upload("gromacs", tmp_path, tools, env={"MPI_STACK": "tmpi"})
    assert "mpi_version" not in item
    assert "NOTE: mpi_version not recorded: thread-MPI (MPI_STACK=tmpi) runs no MPI library.\n" in result.stderr


@pytest.mark.parametrize("stack,version", [("openmpi-5", "4.1.7"), ("openmpi-4", "5.0.9")])
def test_gromacs_a_version_of_another_open_mpi_is_left_out(stack, version, tmp_path, tools):
    result, item = upload("gromacs", tmp_path, tools, env={"MPI_STACK": stack, "MPI_VERSION": version})
    assert "mpi_version" not in item
    assert (f"NOTE: mpi_version not recorded: {version} is not the Open MPI that MPI_STACK names ({stack}): the"
            " mpirun on the PATH is not the MPI the run used.\n") in result.stderr


@pytest.mark.parametrize("value", ["unknown", None], ids=["unknown", "unset"])
def test_gromacs_no_version_is_left_out_silently(value, tmp_path, tools):
    result, item = upload("gromacs", tmp_path, tools, env={"MPI_VERSION": value})
    assert "mpi_version" not in item
    assert "mpi_version" not in result.stderr


@pytest.mark.parametrize("value", ["Open MPI 4.1.7", "v4.1.7", "4.1.7\n5.0.9"], ids=["text", "prefix", "two-lines"])
def test_gromacs_a_version_in_another_form_is_left_out_with_a_warn(value, tmp_path, tools):
    result, item = upload("gromacs", tmp_path, tools, env={"MPI_VERSION": value})
    assert "mpi_version" not in item
    assert f"WARN: mpi_version: '{value}' is not a version; left out.\n" in result.stderr


@pytest.mark.parametrize("stack,version", [("openmpi-4", "4.1.7"), ("openmpi-5", "5.0.9"), ("mpich", "4.2.1")])
def test_gromacs_records_the_version_of_its_stack(stack, version, tmp_path, tools):
    result, item = upload("gromacs", tmp_path, tools, env={"MPI_STACK": stack, "MPI_VERSION": version})
    assert item["mpi_version"] == version
    assert "mpi_version" not in result.stderr


def test_lammps_the_version_the_job_gives_wins(tmp_path, tools):
    result, item = upload("lammps", tmp_path, tools, env={"MPI_STACK": "openmpi-5", "MPI_VERSION": "5.0.9"},
                          mpirun=OPEN_MPI_4)
    assert item["mpi_version"] == "5.0.9"
    assert not mpirun_called(tmp_path)


@pytest.mark.parametrize("stack,mpirun", [("openmpi-4", INTEL_MPI), ("openmpi-5", OPEN_MPI_4), ("openmpi-4", None)],
                         ids=["intel-mpi", "open-mpi-4-under-openmpi-5", "no-mpirun"])
def test_lammps_an_mpirun_that_is_not_the_stacks_open_mpi_is_left_out(stack, mpirun, tmp_path, tools):
    result, item = upload("lammps", tmp_path, tools, env={"MPI_STACK": stack}, mpirun=mpirun)
    assert "mpi_version" not in item
    assert (f"NOTE: mpi_version not recorded: no mpirun on the PATH is the Open MPI that MPI_STACK names ({stack});"
            " give MPI_VERSION.\n") in result.stderr


@pytest.mark.parametrize("value", ["Open MPI 5.0.9", "v5.0.9"], ids=["text", "prefix"])
def test_lammps_a_version_given_in_another_form_is_left_out_with_a_warn(value, tmp_path, tools):
    result, item = upload("lammps", tmp_path, tools, env={"MPI_VERSION": value}, mpirun=OPEN_MPI_4)
    assert "mpi_version" not in item
    assert f"WARN: mpi_version: '{value}' is not a version; left out.\n" in result.stderr
    assert not mpirun_called(tmp_path)


@pytest.mark.parametrize("stack,mpirun,version", [("openmpi-4", OPEN_MPI_4, "4.1.7"),
                                                  ("openmpi-5", OPEN_MPI_5, "5.0.9")], ids=["openmpi-4", "openmpi-5"])
def test_lammps_records_the_stacks_open_mpi_on_the_path(stack, mpirun, version, tmp_path, tools):
    result, item = upload("lammps", tmp_path, tools, env={"MPI_STACK": stack}, mpirun=mpirun)
    assert item["mpi_version"] == version
    assert "mpi_version" not in result.stderr


def test_fluent_the_version_the_job_gives_wins_over_the_log(tmp_path, tools):
    result, item = upload("fluent", tmp_path, tools, env={"MPI_VERSION": "openmpi 4.1.7"}, fluent_log=FLUENT_LOG)
    assert item["mpi"] == "openmpi 4.1.7"
    assert "mpi not recorded" not in result.stderr


@pytest.mark.parametrize("mpirun", [OPEN_MPI_4, None], ids=["open-mpi-on-the-path", "no-mpirun"])
def test_fluent_no_longer_reads_the_mpirun_on_the_path(mpirun, tmp_path, tools):
    result, item = upload("fluent", tmp_path, tools, mpirun=mpirun)
    assert "mpi" not in item
    assert FLUENT_NOTE in result.stderr
    assert not mpirun_called(tmp_path)


@pytest.mark.parametrize("value", ["openmpi=4.1.7", "4.1.7\nopenmpi"], ids=["equals-sign", "two-lines"])
def test_fluent_a_version_given_in_another_form_is_left_out_with_a_warn(value, tmp_path, tools):
    result, item = upload("fluent", tmp_path, tools, env={"MPI_VERSION": value})
    assert "mpi" not in item
    assert f"WARN: mpi: '{value}' is not an MPI version; left out.\n" in result.stderr


def test_fluent_records_the_intel_mpi_its_log_names(tmp_path, tools):
    result, item = upload("fluent", tmp_path, tools, fluent_log=FLUENT_LOG)
    assert item["mpi"] == "2021.13"
    assert "mpi not recorded" not in result.stderr


@pytest.mark.parametrize("app", sorted(README_ROWS))
def test_the_readme_says_what_mpi_version_holds(app):
    readme = (rh.REPO / "apps" / app / "dynamodb" / "README.md").read_text()
    assert [line for line in readme.splitlines() if line.startswith("| `mpi_version` |")] == [README_ROWS[app]]
