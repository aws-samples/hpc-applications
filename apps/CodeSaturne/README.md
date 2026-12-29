# code_saturne

This directory contains scripts for building and benchmarking [code_saturne](https://www.code-saturne.org/) 9.2.0, the open-source CFD solver developed by EDF, on AWS HPC instances:

- [`x86/`](x86/): build and benchmark for x86_64 AMD EPYC 4th and 5th generation (`hpc7a.96xlarge`, `hpc8a.96xlarge`)
- [`Arm/`](Arm/): build and benchmark for AWS Graviton (`c9g.48xlarge`, Graviton5)
- [`cs_step_time.py`](cs_step_time.py): reads the average time step of each run from code_saturne's `timer_stats.csv`

## Best practices in brief

Each item either links to the results in [Performance](#performance) that back it, or is a setting that every run on this page used.

- **Run one MPI rank per core, 192 per node, with `OMP_NUM_THREADS=1`**, and bind each rank to its core. Every result here ran that way.
- **At 4 nodes, turn on PT-Scotch partitioning and the multigrid bottom-level merge** (`DEV_SETTINGS=1`, the scripts' default). At 4 nodes they take 8.2-8.6 % less time per step on `hpc8a` and `hpc7a`, and 5.5 % less on `c9g`. Every PT-Scotch run there was faster than every run with the case defaults (see [Performance](#performance)). At 2 nodes the two settings are within the run-to-run spread.
- **On one node, use the case defaults** (`DEV_SETTINGS=0`). There PT-Scotch and the merge take 2.0-4.5 % more time per step on `hpc8a` and `hpc7a` (on `hpc7a` within the spread), and 4.2 % more on `c9g`.
- **Leave checkpoints off for benchmarking** (`restart_rescue -2`, set by the script). Every run here ran without them. A production run sets its own checkpoint interval.
- **Record where the nodes are.** The script saves `aws ec2 describe-instance-topology` for every node. Without a placement group, the nodes of a job can sit at different distances in the EC2 network; the [Performance](#performance) table gives, for every multi-node setting, how many of the 3 network layers its node pairs shared.
- **PT-Scotch's setup is a one-off cost.** PT-Scotch partitions the mesh once, in the setup before step 1. At 4 nodes that setup takes 2.6-2.8 times as long as with the case defaults on `hpc8a` and `hpc7a`, and 3.3 times as long on `c9g`. A production run of many time steps amortizes this one-off cost, so it is not counted in the time per step, the relative performance or the parallel efficiency on this page. The setup column of the tables in [Performance](#performance) gives it separately.

## Tested platform

The `hpc7a.96xlarge` and `hpc8a.96xlarge` results were measured on an [AWS PCS](https://aws.amazon.com/pcs/) cluster in `eu-north-1` (Stockholm), one Availability Zone, no placement group, On-Demand instances, with FSx for Lustre at `/fsx`. Its nodes ran a custom image:

| Component | Version |
|---|---|
| OS | Ubuntu 26.04.1 LTS, kernel 7.0.0-1021-aws |
| Compiler | GCC 16.0.1 (`gcc-16`, `g++-16`, `gfortran-16`, the newest packaged) |
| EFA installer | 1.52.0 (`--mpi=openmpi5`): libfabric 2.7.0amzn4.0, Open MPI 5.0.11 |
| Slurm | 26.05 (PCS) |
| Other | cmake 4.2.3, OpenBLAS 0.3.32 (`libopenblas-dev`), flex, bison, Python 3 |

The image was built with EC2 Image Builder from Canonical's Ubuntu 26.04 server AMI. Its steps, in order:

1. Install `linux-aws` and the FSx for Lustre client (`lustre-client-modules-aws` from the [FSx Lustre client repository](https://docs.aws.amazon.com/fsx/latest/LustreGuide/install-lustre-client.html)), boot the newest kernel that has a Lustre module, and check that `modprobe lustre` works.
2. Install EFA with `./efa_installer.sh -y --mpi=openmpi5` (Open MPI 5 only, so that no Open MPI 4 component is loaded by mistake).
3. Install the PCS agent and the PCS Slurm 26.05 build ([PCS custom AMIs](https://docs.aws.amazon.com/pcs/latest/userguide/working-with_ami_custom.html)).
4. Install the build tools: `build-essential`, the newest `gcc-N g++-N gfortran-N`, `flex bison libopenblas-dev cmake pkg-config autoconf automake libtool m4 make python3 python3-dev zlib1g-dev libxml2-dev git hwloc numactl`, and the AWS CLI v2.
5. Disable and mask `apt-daily`, `apt-daily-upgrade`, `unattended-upgrades` and `motd-news`, and hold snap refreshes, so that no package job starts on a node during a run.

The `c9g.48xlarge` results were measured on an AWS PCS cluster in `us-east-2` (Ohio), On-Demand, one Availability Zone, with the arm64 build of the same image (same kernel, GCC 16.0.1, EFA installer 1.52.0, libfabric 2.7.0amzn4.0, Open MPI 5.0.11). Its 2- and 4-node jobs ran in one cluster placement group: `c9g` has no EC2 instance topology (`describe-instance-topology` does not list it), so the placement group is how these runs record where their nodes are. Its 1-node jobs ran without one.

The published results were measured on this Ubuntu 26.04 image only. As a check, and not as part of these results, the scripts also ran on AWS ParallelCluster nodes with Amazon Linux 2023 and its GCC 14 packages: the x86 scripts on 1 and 2 `hpc7a.96xlarge` nodes, and the Arm scripts on one `m9g.48xlarge` node in place of `c9g.48xlarge`. They were not run on the AL2023 image that this repository's [PCS templates](../../PCS/README.md) build. The build looks for the Debian-style compiler names `gcc-N`, `g++-N` and `gfortran-N`; on an image with other names, set `CC`, `CXX` and `FC` in the job's environment (on AL2023 with the GCC 14 packages, `CC=gcc14-gcc CXX=gcc14-g++ FC=gcc14-gfortran`). The build needs GCC 14 or later for `-march=znver4` with full Zen 4 tuning and C++17. The scripts load `openmpi5 libfabric-aws` with `module load`, launch with `srun --mpi=pmix` or Open MPI's own `/opt/amazon/openmpi5/bin/mpirun` (on AL2023 a bare `mpirun` is Intel MPI's), and stop if `mpirun --version` is not Open MPI or `cs_solver` does not link `/opt/amazon/openmpi5`. The `hpc7a` queue of those templates also holds smaller `hpc7a` sizes, so pass `--constraint=hpc7a.96xlarge` (and `--constraint=hpc8a.96xlarge` on `hpc8a`) to every job, as the examples below do.

## Build

```bash
mkdir -p /fsx/code_saturne/logs
sbatch -p hpc7a --constraint=hpc7a.96xlarge x86/build_code_saturne_9.2.sbatch
```

- code_saturne 9.2.0 from its GitHub tag archive, with PT-Scotch 7.0.18 (built without threads, `THREADS=OFF`), METIS 5.1.0 and HYPRE 3.2.1 (OpenMP off), system OpenBLAS, and Open MPI 5 from the EFA installer. Every source is downloaded from upstream and checked against a pinned sha256.
- HDF5, MED and CGNS are left out: the benchmark case reads and writes code_saturne's own `.csm` mesh format.
- One binary for both instance types: `-O3 -march=znver4` (Zen 5 runs every Zen 4 instruction). code_saturne adds its own flags after these (with `--enable-profile`, `-g -funroll-loops -O2`), and the last `-O` wins.
- code_saturne 9.2 is C++ only, so the optimisation flags go in `CXXFLAGS`. GCC 16 defaults to C++20, where autoconf's C++11 probe fails and configure then adds `-std=gnu++11`, which code_saturne does not compile with; the script presets the probe to `-std=gnu++17`.
- Install location: `/fsx/code_saturne/x86_64-znver4/9.2.0`, with `env.sh` for the benchmark script. On one `hpc7a.96xlarge` the build takes a few minutes, downloads included.

Overrides (job environment): `PREFIX`, `MARCH`, `CC`, `CXX`, `FC` (default: `gcc-N`, `g++-N`, `gfortran-N` with N = `GCC_VERSION`), `GCC_VERSION` (default: the newest `gcc-N` in `/usr/bin`), `MPI_HOME`, `BUILD_DIR`.

## Build on Graviton

```bash
mkdir -p /fsx/code_saturne/logs
sbatch -p c9g --constraint=c9g.48xlarge Arm/build_code_saturne_9.2_arm.sbatch
```

- The same sources, versions and settings as the x86 build. The architecture flag comes from the CPU part of the build node (`/proc/cpuinfo`): Graviton5 (`c9g`, part 0xd84) gets `-mcpu=neoverse-v3`, Graviton4 `neoverse-v2`, Graviton3 `neoverse-v1`; set `MCPU` to override. `-mcpu=native` is not used, so the install runs on any node with the same CPU part.
- Install location: `/fsx/code_saturne/aarch64-neoverse-v3/9.2.0`, with `env.sh`. On one `c9g.48xlarge` the build takes a few minutes.
- Overrides (job environment): `PREFIX`, `MCPU`, `CC`, `CXX`, `FC`, `GCC_VERSION`, `MPI_HOME`, `BUILD_DIR`, as on x86.

## Benchmark case

The case is the tube-bundle benchmark of EDF's [saturne-open-cases](https://github.com/code-saturne/saturne-open-cases) repository, `BUNDLE/BENCH_F128_02`: a cross-flow through a 2 x 2 pattern of tube bundles, the fine 2D mesh pattern extruded over 128 layers. The script downloads the repository at a pinned commit (`84fee641`, 2026-11-24, sha256-checked) and makes the mesh with the case's own `BENCH_F128_PREPROCESS` step (`code_saturne run --id extrude_128`). The mesh has **51,620,640 cells**, 0.8 % more than the 51,220,480 that the case's README gives; the script stops if a run reads another count. Nothing from code_saturne or the case is copied into this repository: both are GPL-2.0-or-later ([code_saturne licence](https://github.com/code-saturne/code_saturne/blob/master/COPYING); the case files carry the same EDF headers), and the scripts change the case's `setup.xml` with `sed` at run time.

### Run

```bash
cd apps/CodeSaturne
mkdir -p /fsx/code_saturne/logs
sbatch -p hpc8a --constraint=hpc8a.96xlarge --nodes=4 x86/code_saturne-benchmark.sbatch
sbatch -p hpc7a --constraint=hpc7a.96xlarge --nodes=4 x86/code_saturne-benchmark.sbatch
DEV_SETTINGS=0 sbatch -p hpc8a --constraint=hpc8a.96xlarge --nodes=1 x86/code_saturne-benchmark.sbatch
```

On Graviton, the Arm script is the x86 one with the Arm install path (same case, mesh, settings, checks and `results.csv`); on `c9g` it launches with `/opt/amazon/openmpi5/bin/mpirun --bind-to core --map-by core`, and its case cache is `/fsx/code_saturne/aarch64/cases/<commit>`:

```bash
sbatch -p c9g --constraint=c9g.48xlarge --nodes=4 Arm/code_saturne-benchmark.sbatch
DEV_SETTINGS=0 sbatch -p c9g --constraint=c9g.48xlarge --nodes=1 Arm/code_saturne-benchmark.sbatch
```

Submit from `apps/CodeSaturne`, so that the job finds `cs_step_time.py` (or set `PARSER`). The scripts run 192 MPI ranks per node, one per core, and stop before the solver with any other `--ntasks-per-node`. Pass settings in the job's environment as above; with an `--export` list Slurm loads your login environment on the first node, and the script then waits while systemd-logind closes that session, as the other benchmark scripts in this repository do.

What a job does:

1. The first job downloads the case into `/fsx/code_saturne/x86_64/cases/<commit>`, compiles its user sources (`BENCH_F128_02/SRC`, which `code_saturne compile` turns into `cs_solver`) and makes the mesh, under a lock; later jobs reuse them. The directory holds a compiled `cs_solver`, so x86 and Arm each have their own.
2. It writes `meta.env` (versions, launch line) and, for every node (one task per node), `node/<host>/node.env` (instance ID, type, Region and Availability Zone from the instance metadata, IMDSv2, with the type from DMI if the metadata gives none) and `topology.json` (from `aws ec2 describe-instance-topology`, which needs `ec2:DescribeInstanceTopology` on the node role; without it the job goes on and says so in `topology.err`).
3. It changes the case's `setup.xml`: 42 time steps instead of the case's 30, so that steps 2-41 are all recorded; no checkpoint files (`restart_rescue -2`); no post-processing output at the end.
4. It runs the case `NRUNS` times (2) back to back, each in `/fsx/code_saturne/runs/<job id>/BENCH_F128_02/RESU/run<N>/`. **Keep that directory name**: the case reads its tube count from a run directory ending in `BENCH_F128_02/RESU/<id>/`, and anywhere else it runs a single tube bundle on a smaller mesh.
5. It stops a run that exits with an error, reads another cell count, or, with `DEV_SETTINGS=1`, shows no PT-Scotch partitioning (`SCOTCH_dgraphPart`) or no multigrid merge ("Bottom rank merge parameters", max ranks 1) in its logs.
6. `cs_step_time.py` writes `results.csv` in the run directory: per run, the average time step over time steps 2-41 and the setup time.

### Settings

| Variable | Default | Description |
|---|---|---|
| `DEV_SETTINGS` | `1` | `1`: PT-Scotch partitioning and multigrid bottom-level merge (see below). `0`: the case's defaults (Morton space-filling-curve partitioning) |
| `NRUNS` | `2` | Runs of the case per job, back to back |
| `ITERATIONS` | `42` | Time steps per run (42 or more) |
| `LAUNCHER` | `auto` | `srun` on `hpc7a` (AMD EPYC 9R14), `mpirun` elsewhere (`hpc8a`, `c9g`); or set `srun` / `mpirun` |
| `CS_ENV` | `/fsx/code_saturne/x86_64-znver4/9.2.0/env.sh` (Arm: `/fsx/code_saturne/aarch64-neoverse-v3/9.2.0/env.sh`) | Written by the build |
| `CASE_COMMIT`, `CASE_SHA256` | `84fee641...`, its archive's sha256 | The saturne-open-cases commit |
| `CASES_DIR` | `/fsx/code_saturne/<uname -m>/cases` | Case and mesh cache |
| `RUN_ROOT` | `/fsx/code_saturne/runs` | Run directories |
| `EXPECT_CELLS` | `51620640` | Cell count the runs must read |
| `RECORD_TOPOLOGY` | `1` | Save `describe-instance-topology` for every node |
| `PARSER` | `$SLURM_SUBMIT_DIR/cs_step_time.py` | The step-time reader |

### The PT-Scotch and multigrid settings

`DEV_SETTINGS=1` sets three environment variables, suggested by the code_saturne developers for runs on many ranks:

```bash
CS_BENCH_PARTITION_TYPE=scotch              # partition the mesh with PT-Scotch instead of a Morton curve
CS_BENCH_MG_MERGE_BOTTOM_MAX_RANKS=1        # solve the coarsest multigrid level on one rank
CS_BENCH_MG_MERGE_BOTTOM_MAX_ROW_FACTOR=1
```

code_saturne itself does not read them: the case's own user sources do (`getenv` in `BENCH_F128_02/SRC/cs_user_performance_tuning.cpp` and `cs_user_parameters.cpp`, compiled into `cs_solver`), and they call code_saturne's partitioning and multigrid functions with these values. They exist in the case's main branch, not in its v9.0 branch, which is why the case commit is pinned. In your own case, set the same options in your user sources (`cs_partition_set_algorithm` and `cs_multigrid_set_merge_bottom_options`).

PT-Scotch makes a new partition in every run, so the time per step and the solver iterations vary more from run to run than with the Morton default, which gives the same partition every time.

### Metric

The average wall time per time step over time steps 2-41, from the `total` column of `timer_stats.csv` (rank 0). Step 1 is left out: at 2 or more nodes it also holds the first EFA connections and was up to several times longer than the steps after it. The setup before step 1 (mesh read, partitioning) is not part of this average: it is a one-off cost that a production run of many time steps amortizes, so the time per step, the relative performance and the parallel efficiency leave it out. It is reported as its own column. In code_saturne 9.2, row 0 of `timer_stats.csv` is empty and row 1 is the setup, so time step i is on row i+1 (in 9.0 and 9.1 it is on row i): `cs_step_time.py` handles both and checks the step count against `run_solver.log`.

## Performance

AWS ran the case with the scripts in this directory in December 2026: code_saturne 9.2.0, the 51,620,640-cell mesh, 192 MPI ranks per node, 1, 2 and 4 nodes, with the case defaults and with the PT-Scotch and multigrid settings. Each setting ran one first job and then 3 more, each job running the case twice back to back. Every run passed the job's checks (exit code, cell count, and for the PT-Scotch settings the partitioner and merge lines). Launchers as the scripts chose them for these runs: `srun --mpi=pmix --cpu-bind=verbose,cores --distribution=block:block` on `hpc7a`, Open MPI's `mpirun --bind-to core --map-by core` on `hpc8a` and `c9g`. The scripts now give `srun` the same placement as an explicit list, `--cpu-bind=verbose,map_cpu:0,1,...,191` (rank i of each node on CPU i, as `lscpu -e` numbers the CPUs), which does not depend on how the cluster's `slurm.conf` describes the node.

Samples: with the case defaults, the first run of each job (both runs of a job use the same Morton partition); with PT-Scotch, every run (each run makes its own partition). Mean and min-max are over those samples. Parallel efficiency = T(1 node) / (N x T(N nodes)) for the same instance type and settings. Shared layers: of the 3 network topology layers that `describe-instance-topology` reports, the fewest that any two nodes of a job shared, over the setting's jobs (3 = same lowest-level network node; 2/3 = some jobs 2, some 3; - = 1 node). `c9g` has no instance topology, so its table gives the placement group instead.

Performance is relative to a reference of the same CPU vendor: the reference's average time step (see [Metric](#metric)) divided by each configuration's, with the mean over each configuration's samples, so higher is faster. For `hpc8a` and `hpc7a` the reference is one `hpc7a.96xlarge` node with the case defaults = 1.00, and for `c9g` one `c9g.48xlarge` node with the case defaults = 1.00. The min-max range uses the fastest and slowest sample. The percentages in the charts are each instance type's parallel efficiency against its own single node with the same settings, and the dotted lines are ideal scaling from that node. Setup vs case defaults: the mean setup before step 1 (mesh read and partitioning) divided by the mean setup with the case defaults, for the same instance type and node count.

### AMD: `hpc8a.96xlarge` and `hpc7a.96xlarge`

Reference: 1 x `hpc7a.96xlarge` with the case defaults = 1.00. `eu-north-1`, no placement group.

![code_saturne BENCH_F128_02 on hpc8a and hpc7a, 1 to 4 nodes](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/CodeSaturne/code_saturne-bench_f128_02-AMD-Hpc8aVsHpc7a-Scaling.png?raw=true)

| Instance | Settings | Nodes | Samples (jobs) | Relative performance: mean (min-max) | Parallel efficiency | Setup vs case defaults | Shared layers |
|---|---|---:|---:|---:|---:|---:|---|
| `hpc8a.96xlarge` | case defaults | 1 | 4 (4) | 1.44 (1.44-1.44) | 1.00 | 1.00 | - |
| `hpc8a.96xlarge` | case defaults | 2 | 4 (4) | 2.78 (2.74-2.81) | 0.96 | 1.00 | 2/3 |
| `hpc8a.96xlarge` | case defaults | 4 | 4 (4) | 5.09 (5.03-5.18) | 0.88 | 1.00 | 2 |
| `hpc8a.96xlarge` | PT-Scotch + MG merge | 1 | 8 (4) | 1.38 (1.33-1.41) | 1.00 | 0.79 | - |
| `hpc8a.96xlarge` | PT-Scotch + MG merge | 2 | 8 (4) | 2.80 (2.78-2.85) | 1.01 | 1.61 | 2/3 |
| `hpc8a.96xlarge` | PT-Scotch + MG merge | 4 | 8 (4) | 5.54 (5.36-5.71) | 1.00 | 2.56 | 2 |
| `hpc7a.96xlarge` | case defaults | 1 | 4 (4) | 1.00 (0.99-1.00) | 1.00 | 1.00 | - |
| `hpc7a.96xlarge` | case defaults | 2 | 4 (4) | 1.92 (1.90-1.93) | 0.96 | 1.00 | 2 |
| `hpc7a.96xlarge` | case defaults | 4 | 4 (4) | 3.32 (3.24-3.38) | 0.83 | 1.00 | 2 |
| `hpc7a.96xlarge` | PT-Scotch + MG merge | 1 | 8 (4) | 0.98 (0.97-1.00) | 1.00 | 1.36 | - |
| `hpc7a.96xlarge` | PT-Scotch + MG merge | 2 | 8 (4) | 1.93 (1.89-1.98) | 0.99 | 1.56 | 2 |
| `hpc7a.96xlarge` | PT-Scotch + MG merge | 4 | 8 (4) | 3.63 (3.50-3.74) | 0.93 | 2.78 | 2 |

PT-Scotch and multigrid merge against the case defaults, time per step (negative = faster):

- `hpc8a.96xlarge`: 1 node +4.5 % (whole range above), 2 nodes -0.9 % (ranges overlap), 4 nodes -8.2 % (whole range below).
- `hpc7a.96xlarge`: 1 node +2.0 % (ranges overlap), 2 nodes -0.8 % (ranges overlap), 4 nodes -8.6 % (whole range below).

`hpc8a.96xlarge` against `hpc7a.96xlarge`, time per step:

- case defaults: -30.7 % at 1 node, -30.9 % at 2 nodes, -34.8 % at 4 nodes.
- PT-Scotch + MG merge: -29.0 % at 1 node, -31.1 % at 2 nodes, -34.5 % at 4 nodes.

### Graviton: `c9g.48xlarge`

Reference: 1 x `c9g.48xlarge` with the case defaults = 1.00. `us-east-2`.

![code_saturne BENCH_F128_02 on c9g, 1 to 4 nodes](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/CodeSaturne/code_saturne-bench_f128_02-Graviton-c9g-Scaling.png?raw=true)

| Instance | Settings | Nodes | Samples (jobs) | Relative performance: mean (min-max) | Parallel efficiency | Setup vs case defaults | Placement group |
|---|---|---:|---:|---:|---:|---:|---|
| `c9g.48xlarge` | case defaults | 1 | 4 (4) | 1.00 (1.00-1.00) | 1.00 | 1.00 | none |
| `c9g.48xlarge` | case defaults | 2 | 4 (4) | 1.97 (1.96-1.98) | 0.99 | 1.00 | cluster |
| `c9g.48xlarge` | case defaults | 4 | 4 (4) | 3.75 (3.74-3.77) | 0.94 | 1.00 | cluster |
| `c9g.48xlarge` | PT-Scotch + MG merge | 1 | 8 (4) | 0.96 (0.93-0.99) | 1.00 | 1.27 | none |
| `c9g.48xlarge` | PT-Scotch + MG merge | 2 | 8 (4) | 1.99 (1.92-2.05) | 1.04 | 2.00 | cluster |
| `c9g.48xlarge` | PT-Scotch + MG merge | 4 | 8 (4) | 3.97 (3.81-4.02) | 1.03 | 3.34 | cluster |

PT-Scotch and multigrid merge against the case defaults, time per step (negative = faster): 1 node +4.2 % (whole range above), 2 nodes -1.0 % (ranges overlap), 4 nodes -5.5 % (whole range below).

### Setup time

The setup before step 1 (mesh read and partitioning) happens once per run. PT-Scotch partitions the mesh once, in this setup. At 4 nodes the setup takes 2.6-2.8 times as long as with the case defaults on `hpc8a` and `hpc7a`, and 3.3 times as long on `c9g`. A production run of many time steps amortizes this one-off cost, so it is not counted in the time per step, the relative performance or the parallel efficiency on this page; the "Setup vs case defaults" column gives it separately. The setup varies much more than the time step, between jobs of one setting and between the two runs of a job.

### Chart values

The plotted relative values and run counts of both charts are in [`generate_charts.py`](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/CodeSaturne/generate_charts.py); regenerate the charts with `python3 generate_charts.py` in `Doc/img/CodeSaturne/`.

## Not measured

- The AL2023 image of this repository's PCS templates, and Intel MPI.
- More than 4 nodes.
- A cluster placement group for `hpc7a` / `hpc8a`, and `c9g` at 2 and 4 nodes without one.
- `c9g` in `eu-north-1`, or `hpc7a` / `hpc8a` in `us-east-2`.
- code_saturne 9.0 and 9.1 on this mesh.
- Launchers other than the scripts' defaults (`srun` against `mpirun` on either instance type), `-march=znver5`, and a clang build.
- The cost of a checkpoint on this case.
- An MPI profile of the time step.
- A benchmark recorder (`dynamodb/record-benchmark.sh`): code_saturne has none yet, see [BENCHMARK-RECORDERS.md](../BENCHMARK-RECORDERS.md).
