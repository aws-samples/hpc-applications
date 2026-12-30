# Contributing Benchmark Results — DynamoDB Recorders

Each application ships a small, self-contained recorder at:

```
apps/<App>/dynamodb/record-benchmark.sh
```

It captures **one** benchmark run and stores it, in a canonical schema, into the
shared **AI-Powered HPC** benchmark dataset (Amazon DynamoDB). That dataset is
used to train a model that predicts HPC application performance on AWS and
recommends optimal cluster configurations. Contributing your own results
enriches the dataset and improves those predictions.

Recorders are available for: **Fluent, OpenFOAM, ANSYS Mechanical, CFX, LS-DYNA,
OptiStruct, STAR-CCM+, WRF, GROMACS, OpenRadioss, LAMMPS, NAMD**.

> **Exception: Quantum ESPRESSO.** `apps/QuantumEspresso` does not ship a
> recorder yet, and its launch scripts therefore do not call one. QE runs
> contribute nothing to the dataset until that is added. See
> [`apps/QuantumEspresso/README.md`](QuantumEspresso/README.md).
>
> **Exception: code_saturne.** `apps/CodeSaturne` does not ship a recorder yet
> either, and its benchmark scripts do not call one. They write each run's
> average time step to `results.csv` in the run directory. See
> [`apps/CodeSaturne/README.md`](CodeSaturne/README.md).

> **Exception: PyFR.** `apps/PyFR` does not ship a recorder yet, and its
> launch scripts therefore do not call one. PyFR runs contribute nothing to
> the dataset until that is added. See [`apps/PyFR/README.md`](PyFR/README.md).

---

## Design principles

- **Self-contained.** One file, no dependencies on anything else in this repo.
  Copy (or `curl`) just the script for your application and run it.
- **Safe by default.**
  - It **always** writes the record as a local JSON file you can inspect/keep.
  - It only calls `aws dynamodb put-item` when AWS write access is available (or
    you pass `--put`). With no credentials it just saves the JSON and tells you
    where it is — nothing fails.
  - `--dry-run` prints the record to stdout and touches neither disk nor AWS.
- **Auto-detecting.** On a SLURM/EC2 node it fills in instance type, OS, core
  count, node count, MPI, libfabric and EFA versions for you, and the Region,
  the cluster software (AWS ParallelCluster or AWS PCS and its version, the EFA
  installer, the kernel, CUDA), the placement group and the transparent huge
  pages setting, so you pass as little as possible.
- **Attributed.** Every row is tagged with your source as external provenance.

## Requirements

- `bash` and `curl` (`curl` is only used for EC2 metadata auto-detection).
- AWS CLI v2 — **only** if you intend to write straight to DynamoDB (`--put`).

---

## Quick start

On a SLURM compute node, right after your solve (instance/OS/cores/nodes/MPI are
auto-detected):

```bash
apps/Fluent/dynamodb/record-benchmark.sh \
    --case f1_racecar_140m --num-cells-million 140 \
    --time-per-iteration 0.42 --num-iterations 25 \
    --source AcmeCorp
```

Off-cluster, or replaying a saved result — pass everything explicitly and
preview it first with `--dry-run`:

```bash
apps/Gromacs/dynamodb/record-benchmark.sh \
    --case benchPEP-h --atoms-million 12 --ns-per-day 42.5 --time-to-solution 600 \
    --instance-type hpc7a.96xlarge --os "Amazon Linux 2" \
    --num-cores 192 --num-nodes 1 --mpi openmpi-4 --version 2024.1 \
    --source AcmeCorp --dry-run
```

Always check the authoritative option list for your app:

```bash
apps/<App>/dynamodb/record-benchmark.sh --help
```

---

## Parameters

### Common to every application

**Identity / destination**
| Flag | Meaning |
|------|---------|
| `--source LABEL` | Your org/handle (default `Community`). Becomes the table suffix `External_<LABEL>_<App>` and the row's provenance. Letters/digits only. |
| `--table NAME` | Override the destination table name entirely. |
| `--region REGION` | AWS region of the table (default `us-east-1`). |
| `--id ID` | Record id (the table key). Auto-generated if omitted. A row is written once: to replay a run that has a row, give its record id here (the table then refuses the put) or use `--no-put`. |

**Core run configuration** — auto-detected on SLURM/EC2 when omitted:
| Flag | Meaning |
|------|---------|
| `--instance-type TYPE` | EC2 instance type (e.g. `hpc7a.96xlarge`). |
| `--run-region REGION` | AWS Region the run was made in (or `RUN_REGION`; default: the instance metadata's `placement/region`), recorded as `region`. Only a Region name counts; `--region` is the table's. |
| `--os NAME` | Operating system (e.g. `"Amazon Linux 2"`). |
| `--thp-enabled MODE` | Transparent huge pages during the run: `always`, `madvise` or `never` (or `THP_ENABLED`; default: the bracketed word of `/sys/kernel/mm/transparent_hugepage/enabled` on the node that runs the recorder), recorded as `thp_enabled`. |
| `--num-cores N` | Total cores / MPI ranks used. |
| `--num-nodes N` | Number of instances / nodes. |
| `--cores-per-node N` | Cores per node (derived from the two above if omitted). |
| `--mpi NAME` | MPI implementation (e.g. `openmpi-4`, `intelmpi`). |
| `--mpi-version VER` | Version of that MPI (or `MPI_VERSION`; e.g. `2021.18`), recorded as an `mpi-version:` entry of `libraries`. Without it, read from the `mpirun` on the `PATH` when that `mpirun` is the MPI `--mpi` names, or `--mpi` is not given. |
| `--version VER` | Application version (e.g. `2024R2`, `v2512`, `2024.1`). |

**Run conditions** — not read on the node: pass them when you know them (a value
of another form is left out, with a `WARN:`):
| Flag | Meaning |
|------|---------|
| `--pinning TEXT` | How the ranks were pinned (or `PINNING`; e.g. `flexible-cores`, `compact`, `mpi-default`, `cpubind-bandwidth`), recorded as `pinning`. |
| `--node-uptimes S[,S...]` | Each node's uptime in seconds when the timed phase started (or `NODE_UPTIMES_SECONDS`), one value per node in the launcher's node order, recorded as `node_uptimes_seconds`, with the smallest as `min_node_uptime_seconds`. |
| `--fabric NAME` | The fabric the MPI used between the nodes (or `FABRIC`; e.g. `efa`, `tcp`, `shm` on one node), recorded as `fabric`. |
| `--efa-bytes-sent N` | Bytes the EFA devices sent during the run, summed over the nodes (or `EFA_BYTES_SENT`), recorded as `efa_bytes_sent`. |
| `--concurrency-at-start N`, `--concurrency-at-end N` | The jobs running on the cluster when the timed phase started and when it ended, this one included (or `CONCURRENCY_AT_START`, `CONCURRENCY_AT_END`), recorded as `concurrency_at_start` and `concurrency_at_end`. |

**Result + dataset description** — recommended; this is what makes a row useful
for training:
| Flag | Meaning |
|------|---------|
| `--case NAME` | Benchmark case / dataset id (e.g. `f1_racecar_140m`, `CONUS-2.5km`). |
| `--time-to-solution SEC` | Total solver wall-clock seconds — the model's primary target. |
| *(app-specific size/rate metrics)* | See the per-app table below. |

**Extensible** — capture anything not covered by a dedicated flag:
| Flag | Meaning |
|------|---------|
| `--metric NAME=VALUE` | Any extra **numeric** performance metric (repeatable). |
| `--char NAME=VALUE` | Any extra dataset characteristic (repeatable). Stored as text, but as a number (a plain decimal, such as `12` or `0.5`; NAMD's also `1.5e-3`) or as true or false (`true`, `false`, `on`, `off`, `yes` or `no`, in any case) under the names the recorder's `--help` lists for each on its `--char` line; under those names another value is left out, with a `WARN:`. |

**Behavior**
| Flag | Meaning |
|------|---------|
| `--put` | Force the DynamoDB write (error out if it fails). With no AWS CLI on the `PATH` it writes no row: it keeps the JSON, prints a `NOTE:` that says how to share it, and exits 0. |
| `--no-put` | Never call AWS; only write the JSON file. |
| `--dry-run` | Print the record; touch no file and no AWS. |
| `--run-dir DIR` | Directory scanned for the solver log, to recover the metrics no flag or variable gave (default: current dir). |
| `--out DIR` | Directory for the saved JSON (default: current dir). |
| `-h`, `--help` | Full option list (authoritative for that app). |

**Set in the environment only** (no flag). All but `INSTANCE_IDS` and
`RECORDER_SYSROOT` are read on the node when not set: to replay a run on another
host, set them, or that host's are recorded. A value of another form is left
out, with a `WARN:`.
| Variable | Meaning |
|----------|---------|
| `CLUSTER_PLATFORM`, `PC_VERSION` | `ParallelCluster` or `PCS`, and its version (ParallelCluster's, or the AWS PCS agent's), recorded as `cluster_platform` and `pc_version`; read from the node's files when neither is set. |
| `EFA_INSTALLER_VERSION` | The EFA installer's version, recorded as `efa_installer_version` (the `efa:` entry of `libraries` is the EFA provider's). |
| `KERNEL` | The kernel release (`uname -r`), recorded as `kernel`. |
| `CUDA_VERSION` | The CUDA toolkit's version (`nvcc --version`), recorded as `cuda_version`. |
| `PLACEMENT_GROUP` | The placement group the instances ran in (default: the instance metadata's `placement/group-name`), recorded as `placement_group`. |
| `INSTANCE_IDS` | The run's instance ids (space-, comma- or newline-separated), for EC2's `DescribeInstanceTopology`: `network_nodes_layer1` to `network_nodes_layer3` (and `network_nodes_layer4` where the topology has four layers) count the distinct network nodes in each layer, layer 1 the top, and `network_instances_found` the instances it described. Needs the AWS CLI and `ec2:DescribeInstanceTopology`; not called with `--no-put` or `--dry-run`. |
| `RECORDER_SYSROOT` | For tests: a directory put before the paths of the node's files. |

### Required fields

The model rejects a row that is missing any of:
`instance_type`, `operating_system`, `num_cores`, `num_instances`, `libraries`.

On a cluster these are auto-detected. The instance type comes from the EC2
instance metadata: each request gives up after 2 seconds, and an answer that is
not an instance type name counts as none, so where the metadata gives none, pass
`--instance-type`. Off-cluster, pass `--instance-type`, `--os`, `--num-cores`,
`--num-nodes`, and at least one of `--mpi` / `--version` (so the `libraries`
list can be composed).

### App-specific result & size fields

| App | Discipline | Key result metric(s) | Size metric | Notable extra characteristics |
|-----|-----------|----------------------|-------------|-------------------------------|
| **Fluent** | CFD | `--time-to-solution` **or** `--time-per-iteration` + `--num-iterations`; `--solver-rating`, `--solver-speed` (classic `fluentbench.pl`); `--miups` (the 2026 R1 harness; the recorder derives the time per iteration from it and the mesh's cell count, the transcript's `Cell count = N`, recorded as `mesh_cells`, or else from `--num-cells-million`) | `--num-cells-million` | `--case`, `--turbulence-model`, `--solver-type`, `--analysis-type`, `--cell-type`; `x86/Fluent-Benchmark.2026R1.sbatch` also passes `--char warmup_iterations=<N>` (the `WARMUP_ITERATIONS` setting, which the 2026 R1 harness runs twice) and `--char timed_iterations=<N>` (the iterations the harness timed: for a transient case, every iteration of its timed time steps) |
| **OpenFOAM** | CFD | `--time-to-solution`; `--metric num_iterations=<N>` (the SIMPLE iterations run, the case's `endTime`); `--decomposition-seconds`, `--renumber-seconds`, `--potential-seconds` and `--simplefoam-seconds` (decomposePar's, renumberMesh's, potentialFoam's and simpleFoam's wall-clock seconds, recorded as `decomposition_seconds`, `renumber_seconds`, `potential_seconds` and `simplefoam_seconds`) | `--mesh-cells-million` | `--solver` (e.g. `simpleFoam`), `--turbulence-model`, `--solver-type`, `--analysis-type` |
| **GROMACS** | MD | `--time-to-solution`, `--ns-per-day` | `--atoms-million` | `--analysis-type` (NVE/NVT/NPT); the CPU launchers add the run length, whether PME tuning was left on and the threads per rank (`--metric nsteps=<N> --char pme_tuning=on\|off --metric threads_per_rank=<n>`); `GPU/gromacs-benchmark.sbatch` adds `--metric gpu_count=<N> --char gpu_target=<target>` (the GPU family the build targets, e.g. `l40s` or `h100`) and, when `nvcc` gives one, `--char cuda_version=<version>`; `GPU/gromacs-mps-benchmark.sbatch` records the case as `<tpr>-mps`, the analysis type `MPS-throughput` and the sum of its simulations' ns/day, with `--metric mps_concurrent_sims=<N> --metric mps_sims_ok=<n> --char gpu_sharing=MPS --char gpu_model=<GPU>` |
| **WRF** | Weather | `--time-to-solution`; the WRF scripts also pass `--metric avg_timestep_seconds=<s> --metric median_timestep_seconds=<s> --metric steady_timestep_seconds=<s>` (the mean, median and steady time per timestep, as [`WRF/README.md`](WRF/README.md#key-metrics) defines them) | `--num-cells-million` (domain 1's `e_we × e_sn × e_vert` / 10^6) | `--analysis-type` (forecast/idealized); the WRF scripts also pass `--char simulated_minutes=<min>`, `--char num_timesteps=<N>` and `--char io_form=<n>` |
| **CFX** | CFD | `--time-to-solution` (the wall clock around `cfx5solve`); the sbatch example adds `--metric cfd_solver_wall_seconds=<s>` (the iterations' time) and `--metric num_iterations=<n>` (outer loop iterations) | `--mesh-cells-million` (millions of elements, from the solver's output file) | see `--help` |
| **STAR-CCM+** | CFD | `--time-to-solution` (the launchers pass the wall clock around `starccm+`); with `--benchmark-xml FILE`, the XML report of a `-benchmark` run, the time is the report's timed iterations' time (`AverageElapsedTime` x `NumberOfSampleIterations`), a time given is recorded as `starccm_wall_seconds`, and `seconds_per_iteration`, `timed_iterations`, `pre_iterations`, `preclear` and `benchmark_sample_seconds` are recorded from the report | see `--help` | see `--help` |
| **ANSYS Mechanical** | FEA / structural | `--time-to-solution` (MAPDL's `Elapsed Time (sec)`; the sbatch also records `wall_clock_seconds`) | `--mdofs` (or `MDOFS`) | `--solver-type` (or `SOLVER_TYPE`): `sparse-direct-nonsymmetric`, `sparse-direct-symmetric`, `sparse-direct-complex`, `jcg-iterative`, `pcg-iterative`; `--analysis-type`; `--char memory_mode=InCore\|OutOfCore` (the sbatch records it from MAPDL's `Memory Option:` line, and `unknown` for an output without that line) |
| **LS-DYNA / OptiStruct / OpenRadioss** | FEA / structural | `--time-to-solution` (OpenRadioss: the engine's closing `ELAPSED TIME` line, read from the run directory, when there is one; a time given is then recorded as `engine_seconds`) | see `--help` | see `--help` |
| **LAMMPS** | MD | `--time-to-solution` (the launchers pass LAMMPS's `Loop time`), `--timesteps-per-sec` | `--atoms-million` | `--case` (the `MODEL`), `--char scale=<SCALE>`, `--char timesteps=<N>` (the timesteps LAMMPS ran), `--metric atom_steps_per_sec=<X>` |
| **NAMD** | MD | `--days-per-ns` (the last `Benchmark time:` line's; the recorder records the time, `time_to_solution_seconds`, as 86,400 x days/ns, seconds per simulated ns, and ns/day = 1 / days/ns unless `--ns-per-day` is given), `--time-to-solution` (the launcher passes NAMD's `WallClock:` time, recorded as `wallclock_seconds`) | `--atoms-million` (or the `Info: <N> ATOMS` line of `namd.out`) | `--case` (the `MODEL`); the recorder reads `nsteps`, `timestep_fs`, `namd_version` and `namd_platform` from `namd.out`, and `x86/namd-benchmark.sbatch` passes the processes per node, the worker threads per process, whether NAMD's AVX-512 tile-list kernels ran and the build's target and instruction set (`--metric procs_per_node=<P> --metric pes_per_proc=<PPN> --char avx512_tiles=on\|off --char target_cpu=<TARGET_CPU> --char isa=avx512\|avx2`) |

> For CFX, the recorder also reads the solver's output file (`--solver-output FILE`,
> default: the last `<case>_NNN.out` in the run directory) for `max_iterations`,
> `reached_max_iterations` (true or false: whether the run counted that many outer
> loop iterations) and `mesh_elements_million` (the mesh's elements, in millions),
> and records the libfabric the MPI used, `bundled` or `system`, as
> `mpi_libfabric` (`--mpi-libfabric NAME`; for Intel MPI, read from
> `I_MPI_OFI_LIBRARY_INTERNAL`).
> For STAR-CCM+, the `-benchmark` report also gives the mesh's cell count,
> recorded as `mesh_cells` (and as `mesh_cells_million` when no size is given),
> and the GPU scripts (`scripts/18.06/gpu/submit_batch.sbatch` and
> `scripts/21.02/gpu/submit_batch.sbatch`) pass `--metric gpu_count=<N>` and
> `--char accelerator=gpu`.
> For ANSYS Mechanical, the sbatch also passes `--char scratch_mode=nvme|shared`
> (the scratch MAPDL used; the recorder records `shared` as `fsx` when the run
> directory is on a Lustre file system) and `--metric mapdl_elapsed_seconds=<s>`
> (MAPDL's own time, also passed as the time), and, when its nodes ran different
> core counts, `--char task_placement=<host>:<cores>:...` (the nodes' names and
> core counts) in place of `--cores-per-node`; the recorder records the solver
> family only when it is one of the five the row lists, else it is left out,
> with a `WARN:`.
> For LS-DYNA, the recorder also reads `problem_time_seconds` and `cycles` (the
> run's closing `Problem time` and `Problem cycle` lines in the run directory's
> `d3hsp`, `mes0000` or `messag`), `final_total_energy_ratio` (the last total
> energy over the initial energy in `glstat`, or `--glstat FILE`) and, from
> `d3hsp` (or `--d3hsp FILE`), `num_elements`, `num_elements_million` when no
> size is given, and `termination_time_seconds`.
> For OptiStruct, `--mpi-ranks-per-node N` and `--threads-per-rank N` record the
> run's layout as `mpi_ranks_per_node` and `threads_per_rank`; with OpenMP
> threads, `--num-cores` is the MPI processes times the threads per process.
> For OpenRadioss, the launchers also pass `--metric starter_seconds=<s>`,
> `--metric total_seconds=<s>` and `--metric radioss_elapsed_seconds=<s>` (the
> starter's time, the starter's and the engine's together, and the engine's own
> `ELAPSED TIME`), and the recorder records `--sim-time T` (or `SIM_TIME`, the
> end time the launchers set) as `sim_time`, and reads `final_time_seconds` (the
> listing's `FINAL TIME`) and `cycles` (`TOTAL NUMBER OF CYCLES`) from the
> engine's output.
> For Fluent, if you omit `--time-to-solution` but pass `--time-per-iteration`
> and `--num-iterations`, total solve time is computed as their product, or,
> with `--char timed_iterations=<N>`, as the time per iteration x that count.
> For anything without a dedicated flag, use `--metric name=value` (numbers) and
> `--char name=value` (text, or numbers and true or false under the names `--help` lists).
> For NAMD, on more than one node `x86/namd-benchmark.sbatch` also passes the
> EFA settings it gave NAMD's processes (`--char "efa_settings=<settings>"`, the
> settings as the job log's `EFA:` line names them, or `libfabric's defaults`).
> For LAMMPS, when the run directory's log (`log.lammps`) closes with LAMMPS's
> `Total wall time: H:MM:SS` line, the recorder records that as the time
> (`time_to_solution_seconds`), and the time given (the launchers pass LAMMPS's
> `Loop time`), or else the log's `Loop time`, as `loop_seconds`; without that
> line a time given stays the time.

---

## Where the data goes

- **Table:** `External_<Source>_<App>` in the dataset owner's account
  (region `us-east-1` by default). `<App>` is the capitalized engine name, e.g.
  `External_AcmeCorp_Fluent`, `External_AcmeCorp_Openfoam`,
  `External_AcmeCorp_Gromacs`, `External_AcmeCorp_Wrf`.
- The ingestion side reads each record by the canonical attribute names the
  recorder writes, so keep the names as they are.
- Each row carries: the required fields, your result metrics, dataset
  characteristics, a generated `record_id`, a `recorded_at` UTC timestamp, and
  provenance (`provenance_origin=external`, `provenance_source_id=<Source>`).

## Contribution workflow

1. Run the recorder right after your benchmark.
2. It **always** saves a local JSON file named `<record_id>.json`.
3. Then one of:
   - **You have write access** (or pass `--put` with valid credentials): the row
     is written straight to DynamoDB.
   - **You don't** (the usual case for external contributors): the write is
     skipped gracefully. Open a
     [Benchmark results issue](https://github.com/aws-samples/hpc-applications/issues/new?template=benchmark-results.yml)
     for each run, and attach the saved JSON or paste it into the form; the
     dataset owner loads it for you. The issue is public, and so are the JSON
     and its file's name: share only public benchmark cases (or rename a
     confidential one first, in `benchmark_case`, in `record_id`, in any other
     field that names it, such as ANSYS Mechanical's `model_name`, in the file's
     name and in the issue's title), and no licence server, licence key or
     customer name. If you attach or paste something you should not have,
     editing the issue does not remove it: GitHub keeps the earlier text in the
     issue's edit history, which anyone can open. Edit it out, then delete it
     from that history: choose **edited** at the top of the issue's text,
     select each edit that shows it, then **Options** and **Delete revision
     from history** (an issue's author can). If it was in the issue's first
     text, or a revision cannot be deleted, ask the maintainers in a comment to
     have it removed, without repeating what it was. A file you attached is
     stored apart from the issue, at its own link, where anyone who has the
     link can open it without signing in. Editing it out, deleting a revision
     or deleting the issue does not necessarily delete the file. So also ask
     GitHub Support, through its [support portal](https://support.github.com),
     to delete the attachment, or ask the maintainers in a comment to have it
     removed, without repeating what it was.

Either way nothing fails and you keep the JSON.

---

## Automatic recording (built into this repo's benchmark launch scripts)

**You normally don't need to do anything.** Every benchmark launch script under
`apps/` calls its app's `record-benchmark.sh` automatically, right after the
solve, except those of Abaqus (`Abaqus.sbatch`), Quantum ESPRESSO
(`qe-benchmark.sbatch`, noted above), code_saturne (`code_saturne-benchmark.sbatch`,
noted above), STREAM (`stream.sbatch`) and SIMULIA
PowerFLOW (`PowerFlow.sbatch`), which ship no recorder, and STAR-CCM+'s
`submit_server.sbatch` scripts, which start a server for an interactive client
rather than a benchmark run. Just run the benchmark as
usual — and set `SOURCE=<YourOrg>` if you want your rows tagged. The built-in
call is:

- **Nothing to pass.** The launch script exports what it already knows (instance
  type, cores, nodes, MPI, the app version, the benchmark case and the measured
  solve time) to the recorder via the environment, and the recorder recovers
  anything still missing by parsing the solver log in the run directory
  (`--run-dir`, defaulting to the job's working directory). Several launch
  scripts also pass what makes runs comparable, read from the run's settings,
  input files and the solver's output (run length, problem size, the solver's
  own phase time), as recorder arguments (`--metric`, `--char` or a size flag;
  see each application's row above). You pass nothing; a recorder you name in
  `DYNAMODB_RECORDER` (or `CONTRIB_RECORDER`) gets the same arguments, so it
  must accept them.
- **Non-fatal, and it never changes your job's result.** A missing recorder,
  missing AWS credentials, a parse miss, a row the table already holds or a run
  the recorder refuses (see "Successful solves only") only prints a `NOTE:` or
  the recorder's `ERROR:`; recording never changes the job's exit status. That
  status is the solver's (for Fluent's
  benchmark scripts, that of `fluentbench.pl` or the 2026 R1 harness, which run
  Fluent), or, for ANSYS Mechanical, LS-DYNA and NAMD, their script's verdict on
  the solver's output (see
  [`AnsysMechanical/Readme.md`](AnsysMechanical/Readme.md#exit-codes-do-not-use-them-to-decide-success),
  [`LS-Dyna/Readme.md`](LS-Dyna/Readme.md#running-ls-dyna) and
  [`NAMD/README.md`](NAMD/README.md#metrics)). The one
  exception is GROMACS's `GPU/gromacs-mps-benchmark.sbatch`: it runs several
  simulations at once and ends with status 0 once its recording step has run,
  whatever the simulations' exit status.
- **Successful solves only.** Launch scripts that don't use `set -e` capture the
  solver's exit code and skip recording (and skip a zero/garbage time) when the
  solve failed, so the dataset isn't polluted with failed runs; GROMACS's
  `GPU/gromacs-mps-benchmark.sbatch`, which runs several simulations at once,
  records the sum of their ns/day when at least one of them gave a
  `Performance:` line, whatever their exit status. The benchmark
  scripts of CFX, GROMACS (the x86, Arm and GPU single-simulation launchers),
  LAMMPS, NAMD, OpenFOAM, WRF and ANSYS Mechanical, and LS-DYNA's
  `LS-Dyna.sbatch`, also record a run only when the solver's output shows it
  complete (NAMD's `x86/namd-benchmark.sbatch`: `namd.out` ends with NAMD's
  `WallClock:` line, and its last `Benchmark time:` line gives a positive
  days/ns). Fluent's
  benchmark scripts (`x86/Fluent-Benchmark.2026R1.sbatch`, the classic
  `fluentbench.pl` scripts and `gpu/Fluent-Benchmark-GPU.sbatch`) go by the
  output alone: they record a run when the output of its case and core count
  gives the case's rating, whatever the exit status. Fluent's journal scripts
  record a run only when Fluent exits with status 0. Each application's README
  says what its script checks, or for Fluent,
  [`Fluent-Benchmark-2026R1.md`](Fluent/Fluent-Benchmark-2026R1.md) and its
  [`Readme.md`](Fluent/Readme.md).
  The recorders themselves also refuse a run: they print an `ERROR:`, write no
  JSON and exit 1, in every mode (`--dry-run` included), when NAMD's `namd.out`
  (or the file the results were read from) holds a line that starts with
  `FATAL ERROR` or `ERROR:`; when OpenRadioss's `engine.log` or a `*0001*.out`
  listing in the run directory holds `RUN KILLED` (the engine stopped the run
  early); and, for STAR-CCM+, when the `-benchmark` report's timed iterations'
  time differs from its `SampleElapsedTime` by more than 5%, or when the record
  would hold the value of `LM_PROJECT`, `PODLIC` or `PODKEY` (the
  Power-on-Demand key) or a base64 form of it.
- **Local-first.** As always it writes a local JSON record every run and only
  performs the DynamoDB `put-item` when write access is available.

### Controlling the built-in call

| Environment variable | Effect |
|----------------------|--------|
| `SOURCE=<YourOrg>` | Tag your contributions — rows go to `External_<YourOrg>_<App>`. |
| `DYNAMODB_RECORDER=/path/to/record-benchmark.sh` | Override the recorder location if the launch script can't find it automatically. **GROMACS and LAMMPS use `CONTRIB_RECORDER` instead**, because their launch scripts already reserve `DYNAMODB_RECORDER` for a separate internal uploader. |
| `DYNAMODB_REGION=<region>` | Destination table region (default `us-east-1`). |

The launch script finds the recorder automatically relative to
`SLURM_SUBMIT_DIR` (a plain `git clone` + `sbatch` just works); set the override
only if you keep the recorder elsewhere, e.g. on shared storage.

---

## Adding the recorder to your own `.sbatch`

If you maintain a custom job script, add a recording step at the **end**, after
the solver finishes and you've parsed the metric(s) you care about:

```bash
#!/bin/bash
#SBATCH --job-name=fluent-f1
#SBATCH --nodes=2
#SBATCH --ntasks-per-node=96
#SBATCH --exclusive
#SBATCH --time=04:00:00

module load libfabric-aws openmpi

# Point at the recorder for your app (use an absolute path on shared storage,
# e.g. /fsx/hpc-applications/apps/Fluent/dynamodb/record-benchmark.sh)
RECORDER=/fsx/hpc-applications/apps/Fluent/dynamodb/record-benchmark.sh
CASE=f1_racecar_140m

# 1) Run the solver, and keep its exit status (after a pipe, $? is tee's)
fluentbench.pl "${CASE}" -t"${SLURM_NTASKS}" -cnf=hostfile -mpi=openmpi -norm \
    | tee "solve.${SLURM_JOB_ID}.out"
solver_rc=${PIPESTATUS[0]}

# 2) Parse the metric(s) from the solver output
per_iter=$(awk '/Solver wall time per iteration/{v=$(NF-1)} END{print v}' "${CASE}"-*.out)

# 3) Record only a SUCCESSFUL solve (guard against storing empty/garbage rows)
if [ -n "${per_iter}" ]; then
    # If your MPI stack exported LD_PRELOAD (some Fluent builds do), drop it —
    # a stray preload can crash the Python-based AWS CLI:
    unset LD_PRELOAD

    # Run once (not once per rank). instance_type/os/num_cores/num_nodes/MPI
    # are auto-detected from SLURM + EC2.
    srun --ntasks=1 --nodes=1 "${RECORDER}" \
        --case "${CASE}" --num-cells-million 140 \
        --time-per-iteration "${per_iter}" --num-iterations 25 \
        --source AcmeCorp \
        || echo "NOTE: recording failed (non-fatal); the solve was unaffected." >&2
else
    echo "Solve produced no timing; not recording." >&2
fi

# 4) End with the solver's status, so that recording never changes the result
exit "${solver_rc}"
```

The same pattern (run → parse → record → end with the solver's status) applies
to every app; only the parsing and the app-specific flags change. Practical tips:

- **Record once**, not once per MPI rank — invoke it as a single task
  (`srun -n1 -N1 ...`), or outside `mpirun`.
- **Guard it** so you only record runs that actually produced a result.
- **Keep the solver's exit status.** After a pipe (`| tee`), `$?` is the last
  command's, so read `${PIPESTATUS[0]}`; make the recorder's failure non-fatal
  (`|| echo ...`), and end the job with the solver's status.
- **Preview with `--dry-run`** first; remove it once the output looks right, and
  add `--put` if you have write access to the dataset.

## Environment-variable equivalents

Every core field also reads from an environment variable, which is handy for
templating jobs: `SOURCE`, `DYNAMODB_REGION`, `INSTANCE_TYPE`,
`OPERATING_SYSTEM`, `NUM_CORES`, `NUM_INSTANCES`, `CORES_PER_NODE`,
`MPI_IMPLEMENTATION`, `BENCHMARK_CASE`, `TIME_TO_SOLUTION`, and
`<APP>_VERSION` (e.g. `FLUENT_VERSION`, `OPENFOAM_VERSION`, `GROMACS_VERSION`,
`WRF_VERSION`). Command-line flags take precedence over environment variables.

## Notes

- No `--source`? Rows default to `External_Community_<App>`.
- Each row is written once: the recorder's put is conditional on its
  `record_id` (`attribute_not_exists(record_id)`), so it never overwrites a row.
  When the table already holds that `record_id`, nothing is written: by default
  the recorder prints a `NOTE:` that says so, keeps the JSON and exits 0; with
  `--put` it prints an `ERROR:` and exits 1. A generated `record_id` holds the
  second it was made, so a run recorded again without `--id` is stored as a
  second row: to replay a run that already has a row, use `--no-put`, or give
  its recorded `--id`, which the table then refuses.
- A few apps (e.g. GROMACS) also carry a separate internal
  `record_to_dynamodb.sh` in the same folder — that is the dataset owner's own
  path into the app's primary table, **not** the contribution path. Use
  `record-benchmark.sh` to contribute.
