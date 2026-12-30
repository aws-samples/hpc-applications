"""The recorder guide names every field the recorders and the launchers record.

The recorders record the run's Region, its cluster software, its placement and its transparent huge pages setting, and
take the run's pinning, node uptimes, fabric, EFA bytes and job concurrency when they are given; some read further
fields from an application's own output. The launchers under apps/ pass their own --metric and --char fields. The
guide's tables and notes name each of them, with its flag or variable, and its "Non-fatal" and "Successful solves only"
items say when a recorder refuses a run.

These tests read apps/BENCHMARK-RECORDERS.md and the launchers (apps/**/*.sbatch) only.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_guide_fields.py -q
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GUIDE = REPO / "apps" / "BENCHMARK-RECORDERS.md"
LAUNCHER_FIELD = re.compile(r'--(?:metric|char)[ =]+"?([A-Za-z_][A-Za-z_0-9]*)=')
APPLICATION_ROWS = ["Fluent", "OpenFOAM", "GROMACS", "WRF", "CFX", "STAR-CCM+", "ANSYS Mechanical",
                    "LS-DYNA / OptiStruct / OpenRadioss", "LAMMPS", "NAMD"]


def flat(text: str) -> str:
    """The text with every run of white space, line breaks included, as one space."""
    return re.sub(r"\s+", " ", text)


def section(start: str, end: str) -> str:
    """The guide's lines from the heading start up to the heading end, each without its "> " quote mark, as one line."""
    text = GUIDE.read_text()
    body = text[text.index("\n" + start + "\n"):text.index("\n" + end + "\n")]
    return flat(" ".join(line[2:] if line.startswith("> ") else line for line in body.splitlines()))


def row(prefix: str) -> str:
    rows = [line for line in GUIDE.read_text().splitlines() if line.startswith(prefix)]
    assert len(rows) == 1, (prefix, rows)
    return rows[0]


def launcher_fields() -> set[str]:
    names = set()
    for launcher in sorted((REPO / "apps").rglob("*.sbatch")):
        names.update(LAUNCHER_FIELD.findall(launcher.read_text(errors="replace")))
    return names


def test_every_field_a_launcher_passes_is_in_the_guide():
    names = launcher_fields()
    assert len(names) >= 30, sorted(names)
    text = GUIDE.read_text()
    missing = sorted(name for name in names
                     if not re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", text))
    assert missing == []


def test_the_shared_flags_are_rows_of_the_common_table():
    lines = GUIDE.read_text().splitlines()
    pairs = [("| `--instance-type TYPE` |",
              "| `--run-region REGION` | AWS Region the run was made in (or `RUN_REGION`;"),
             ("| `--os NAME` |", "| `--thp-enabled MODE` | Transparent huge pages during the run: `always`, `madvise`"),
             ("| `--mpi NAME` |", "| `--mpi-version VER` | Version of that MPI (or `MPI_VERSION`;")]
    for before, new in pairs:
        index = next(i for i, line in enumerate(lines) if line.startswith(before))
        assert lines[index + 1].startswith(new), (before, lines[index + 1])
    assert "recorded as `region`. Only a Region name counts; `--region` is the table's." in row("| `--run-region")
    assert "(or `THP_ENABLED`; default:" in row("| `--thp-enabled") and "recorded as `thp_enabled`" in row("| `--thp")
    assert "recorded as an `mpi-version:` entry of `libraries`" in row("| `--mpi-version")


def test_the_run_conditions_table():
    text = flat(GUIDE.read_text())
    assert "**Run conditions** — not read on the node: pass them when you know them" in text
    for flag, variable, field in [("--pinning TEXT", "PINNING", "pinning"),
                                  ("--node-uptimes S[,S...]", "NODE_UPTIMES_SECONDS", "node_uptimes_seconds"),
                                  ("--fabric NAME", "FABRIC", "fabric"),
                                  ("--efa-bytes-sent N", "EFA_BYTES_SENT", "efa_bytes_sent")]:
        line = row(f"| `{flag}` |")
        assert f"(or `{variable}`" in line and f"recorded as `{field}`" in line, line
    line = row("| `--concurrency-at-start N`, `--concurrency-at-end N` |")
    assert "(or `CONCURRENCY_AT_START`, `CONCURRENCY_AT_END`)" in line
    assert "recorded as `concurrency_at_start` and `concurrency_at_end`" in line
    assert "`min_node_uptime_seconds`" in row("| `--node-uptimes")


def test_the_environment_only_table():
    text = flat(GUIDE.read_text())
    assert "**Set in the environment only** (no flag)." in text
    assert "to replay a run on another host, set them, or that host's are recorded." in text
    for variables, fields in [("`CLUSTER_PLATFORM`, `PC_VERSION`", ["cluster_platform", "pc_version"]),
                              ("`EFA_INSTALLER_VERSION`", ["efa_installer_version"]), ("`KERNEL`", ["kernel"]),
                              ("`CUDA_VERSION`", ["cuda_version"]), ("`PLACEMENT_GROUP`", ["placement_group"]),
                              ("`INSTANCE_IDS`", ["network_nodes_layer1", "network_nodes_layer3",
                                                  "network_instances_found"])]:
        line = row(f"| {variables} |")
        for field in fields:
            assert f"`{field}`" in line, (variables, field)
    assert "not called with `--no-put` or `--dry-run`" in row("| `INSTANCE_IDS` |")
    assert row("| `RECORDER_SYSROOT` |")


def test_the_application_rows_name_the_new_fields():
    openfoam, gromacs, wrf = row("| **OpenFOAM** |"), row("| **GROMACS** |"), row("| **WRF** |")
    for flag in ("decomposition", "renumber", "potential", "simplefoam"):
        assert f"`--{flag}-seconds`" in openfoam and f"`{flag}_seconds`" in openfoam, flag
    for field in ("gpu_count", "gpu_target", "cuda_version", "mps_concurrent_sims", "mps_sims_ok", "gpu_sharing",
                  "gpu_model"):
        assert field in gromacs, field
    assert "the analysis type `MPS-throughput` and the sum of its simulations' ns/day" in gromacs
    for field in ("avg_timestep_seconds", "median_timestep_seconds", "steady_timestep_seconds"):
        assert f"--metric {field}=<s>" in wrf, field
    assert "(WRF/README.md#key-metrics)" in wrf


def test_the_notes_name_each_application_s_fields():
    text = section("### App-specific result & size fields", "## Where the data goes")
    notes = {"For CFX,": ["`--solver-output FILE`", "`max_iterations`", "`reached_max_iterations`",
                          "`mesh_elements_million`", "`mpi_libfabric`", "`--mpi-libfabric NAME`"],
             "For STAR-CCM+,": ["`mesh_cells`", "`--metric gpu_count=<N>`", "`--char accelerator=gpu`"],
             "For ANSYS Mechanical,": ["`--char scratch_mode=nvme|shared`", "as `fsx`",
                                       "`--metric mapdl_elapsed_seconds=<s>`", "`--char task_placement="],
             "For LS-DYNA,": ["`problem_time_seconds`", "`cycles`", "`final_total_energy_ratio`", "`--glstat FILE`",
                              "`--d3hsp FILE`", "`num_elements`", "`termination_time_seconds`"],
             "For OptiStruct,": ["`--mpi-ranks-per-node N`", "`--threads-per-rank N`", "`mpi_ranks_per_node`"],
             "For OpenRadioss,": ["`--metric starter_seconds=<s>`", "`--metric total_seconds=<s>`",
                                  "`--metric radioss_elapsed_seconds=<s>`", "`--sim-time T`", "`SIM_TIME`",
                                  "`sim_time`", "`final_time_seconds`", "`TOTAL NUMBER OF CYCLES`"]}
    starts = sorted((text.index(opening), opening) for opening in notes)
    for (start, opening), end in zip(starts, [s for s, _ in starts[1:]] + [len(text)]):
        note = text[start:end]
        for name in notes[opening]:
            assert name in note, (opening, name)


def test_the_fluent_note_names_the_timed_iterations():
    text = section("### App-specific result & size fields", "## Where the data goes")
    assert "or, with `--char timed_iterations=<N>`, as the time per iteration x that count." in text


def test_non_fatal_names_a_held_row_and_a_refused_run():
    text = flat(GUIDE.read_text())
    assert ("missing AWS credentials, a parse miss, a row the table already holds or a run the recorder refuses (see "
            "\"Successful solves only\") only prints a `NOTE:` or the recorder's `ERROR:`; recording never changes the "
            "job's exit status.") in text


def test_successful_solves_only_names_the_recorders_refusals():
    text = flat(GUIDE.read_text())
    assert ("The recorders themselves also refuse a run: they print an `ERROR:`, write no JSON and exit 1, in every "
            "mode (`--dry-run` included)") in text
    assert "holds a line that starts with `FATAL ERROR` or `ERROR:`" in text
    assert "holds `RUN KILLED` (the engine stopped the run early)" in text
    assert "differs from its `SampleElapsedTime` by more than 5%" in text
    assert "the value of `LM_PROJECT`, `PODLIC` or `PODKEY` (the Power-on-Demand key) or a base64 form of it." in text


def test_auto_detecting_names_the_region_and_the_cluster_software():
    text = flat(GUIDE.read_text())
    assert ("and the Region, the cluster software (AWS ParallelCluster or AWS PCS and its version, the EFA "
            "installer, the kernel, CUDA), the placement group and the transparent huge pages setting, so you pass "
            "as little as possible.") in text


def test_the_application_table_keeps_its_ten_rows_in_order():
    text = GUIDE.read_text()
    body = text[text.index("\n### App-specific result & size fields\n"):text.index("\n## Where the data goes\n")]
    names = [line.split("**")[1] for line in body.splitlines() if line.startswith("| **")]
    assert names == APPLICATION_ROWS


def test_the_names_the_guide_already_documented_stay():
    text = GUIDE.read_text()
    for name in ("cfd_solver_wall_seconds", "memory_mode", "warmup_iterations", "efa_settings"):
        assert name in text, name


def test_the_fluent_note_keeps_its_product():
    assert "total solve time is computed as their product" in flat(GUIDE.read_text())
