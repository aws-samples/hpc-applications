# NAMD

This directory holds scripts that build [NAMD](https://www.ks.uiuc.edu/Research/namd/) from source and run its
standard benchmarks on AWS HPC instances. NAMD is a parallel molecular dynamics code from the University of Illinois
Urbana-Champaign, designed for large biomolecular systems. It runs on the [Charm++](https://charm.cs.illinois.edu/)
parallel runtime rather than on MPI directly.

The scripts in [`x86/`](x86/) build and run NAMD 3.0 on x86_64 instances. The build has a target for each of these
instance families: hpc8a, hpc7a, m8a, c8i, r8i, hpc6id and hpc6a. [`dynamodb/`](dynamodb/) holds the recorder that
adds a run to the shared benchmark dataset (see "Contribute your results").

## Best practices in brief

From AWS runs of November 2026 on six instance types, 1,000 steps of each benchmark, with each CPU vendor's results
against one node of the same vendor (see [Performance](#performance)):

- **Processes per node.** Give each process 8 cores, the launcher's default (24 processes per node on the 192-core
  types, 12 on `hpc6a.48xlarge`, 8 on `hpc6id.32xlarge`), or 4 on more than one node (next item). On one node, one
  process per node (`PROCS_PER_NODE=1`) ran ApoA1 and F1-ATPase slower on every type measured that way, and STMV slower
  or faster depending on the type:
  - AMD: on one `hpc8a.96xlarge`, one process ran ApoA1 at 0.34×, F1-ATPase at 0.76× and STMV at 0.90× the rate of 24
    processes of 8 cores (2 runs each). On one `hpc7a.96xlarge` and one `hpc6a.48xlarge`, it ran STMV at 1.06× and
    1.08× the rate of 8 cores per process (2 runs each).
  - Intel: on one `c8i.96xlarge` or `r8i.96xlarge`, one process ran each system measured that way at 0.15× to 0.17× the
    rate of 24 processes of 8 cores (1 run each of ApoA1 and F1-ATPase on `c8i.96xlarge`, and 2 of STMV on each type).
    On one `hpc6id.32xlarge`, it ran STMV at 1.10× the rate of 8 processes of 8 cores (2 runs).
  - On two nodes, one process per node was slower still (see [AMD: processes per
    node](#amd-processes-per-node-on-hpc8a96xlarge) and [Intel: processes per
    node](#intel-processes-per-node-on-c8i96xlarge)).
- **Cores per process on more than one node.** Measure both 8 and 4 for your system and node count. 8 cores per process
  ran 20STMV faster at every node count of every type measured (4 cores ran it at 0.85× to 0.91× that rate). Otherwise:
  - AMD: on `hpc8a.96xlarge` and `hpc7a.96xlarge`, 4 cores per process ran DHFR and ApoA1 faster on 2 nodes, F1-ATPase
    on 2 to 8 and STMV on 4 and 8 (on 4 `hpc7a.96xlarge` nodes, by less than the spread of the 8-core runs); 8 cores ran
    STMV faster on 2 nodes. On `hpc6a.48xlarge`, 8 cores ran every system but DHFR faster on 2 nodes, and STMV on 2 to
    8; on 16 nodes the two tied.
  - Intel: on `c8i.96xlarge`, 4 cores per process ran DHFR and ApoA1 faster on 2 nodes, F1-ATPase on 2 and 4, and STMV
    on 4; on 2 nodes, 8 cores ran STMV faster by less than the spread of their runs. On `r8i.96xlarge`, 4 cores ran STMV
    faster on 2 nodes. On `hpc6id.32xlarge`, 8 cores ran every system but DHFR faster on 2 nodes (ApoA1 by less than the
    spread of the 8-core runs), and 4 cores ran F1-ATPase and STMV faster on 4 or more.
- **Node count.** Small systems gain little from a second node; large ones keep scaling:
  - AMD: on `hpc8a.96xlarge` and `hpc7a.96xlarge`, 2 nodes ran DHFR at 1.08× to 1.31× and ApoA1 at 1.06× to 1.18× the
    rate of one node of the same type (1 run each on 2 nodes, 3 for DHFR on `hpc8a.96xlarge`). F1-ATPase kept 82% to
    89% parallel efficiency on 2 nodes and 61% to 75% on 4, STMV 67% to 72% on 8, and 20STMV 91% to 93% on 8. On
    `hpc6a.48xlarge`, with 96 cores per node, ApoA1 kept 96% on 2 nodes, F1-ATPase 74% on 8 and STMV 75% on 16.
  - Intel: on `c8i.96xlarge`, 2 nodes ran DHFR at 1.18× the rate of one node (1 run), and ApoA1 at 0.89× (3 runs, from
    0.80× to 1.01×). F1-ATPase kept 77% parallel efficiency on 2 nodes, STMV 70% on 4 and 20STMV 97% on 4. On
    `hpc6id.32xlarge`, with 64 cores per node, STMV kept 72% on 8 nodes and 57% on 16.
- **Instance type.**
  - AMD: on one node, `hpc8a.96xlarge` ran the five systems at 1.36× to 1.71× the rate of one `hpc7a.96xlarge`, and it
    was the fastest AMD type at every node count measured. `hpc6a.48xlarge`, with 96 cores and an AVX2 build, ran them
    at 0.22× to 0.57×.
  - Intel: on one node, `r8i.96xlarge` ran the five systems at 0.98× to 1.01× the rate of one `c8i.96xlarge`, and
    `hpc6id.32xlarge`, with 64 cores, at 0.22× to 0.50×.
- **Build.** Build NAMD on each instance family with its own target (`TARGET_CPU`, see "Build"); `hpc6a.48xlarge` takes
  the AVX2 target, `TARGET_CPU=hpc6a`. The AVX-512 targets compile NAMD's tile-list kernels, which NAMD uses unless told
  `+notiles`. On one node, STMV ran faster with them than with `+notiles` on the same type:
  - AMD: 1.90 times as fast on `hpc8a.96xlarge`.
  - Intel: 1.89 times as fast on `c8i.96xlarge`.
- **One thread per core.** Run NAMD's threads one per physical core: the `c8i.96xlarge` and `r8i.96xlarge` runs had
  simultaneous multithreading turned off (ParallelCluster's `DisableSimultaneousMultithreading: true`), and
  `hpc8a.96xlarge`, `hpc7a.96xlarge`, `hpc6a.48xlarge`, `hpc6id.32xlarge` and `m8a.48xlarge` have one thread per core.
  The launcher takes the CPUs the job has on a node as cores, so with simultaneous multithreading on, a full node's
  layout puts two of the job's threads on each core.
- **EFA settings.** On more than one node, keep the two EFA settings that the launcher sets at 8 or fewer cores per
  process (see "More than one node"): every result here on more than one node at 8 or 4 cores per process ran with them.
  They were measured for NAMD with this build, and are not a recommendation for other applications on EFA.
- **20STMV's memory.** Each process of this build holds the whole 21-million-atom system: NAMD's `Benchmark time:` lines
  gave 14,900 to 16,200 MB of memory per process at 4 cores per process on 2 or more nodes, and 18,100 to 22,600 MB on
  one node at 8. Give each node memory for all its processes (see "Benchmark models").
- **Repeat each measurement.** Some points varied from run to run: F1-ATPase on 4 and 8 nodes of `hpc8a.96xlarge` and
  `hpc7a.96xlarge` by up to 37% between the fastest and the slowest run of a point (see the † marks under
  [Performance](#performance)).

## How the scripts run NAMD

Charm++ has several network layers (`netlrts`, `mpi`, `ucx`, `ofi`, `verbs`, `multicore`). The build uses its `mpi`
layer on top of the system Open MPI, which carries the traffic between nodes over EFA through its libfabric provider.
It builds the SMP variant of that layer (`mpi-linux-x86_64-smp`): each NAMD process runs `PPN` worker threads (PEs)
and one communication thread. The launcher starts `PROCS_PER_NODE` processes per node, by default one for every 8
cores, so each node runs `PROCS_PER_NODE` × (`PPN` + 1) threads. A run on one node uses the same binary. On more than
one node the layout matters, and with at most 8 cores per process the launcher also sets two libfabric settings for EFA
(see "More than one node").

## Build

> **The NAMD source requires accepting a licence.** NAMD's source tarball is distributed from the
> [NAMD download page](https://www.ks.uiuc.edu/Research/namd/) behind a licence agreement, so the build script cannot
> fetch it. Download `NAMD_<version>_Source.tar.gz` once, accepting the licence, and place it at `${BASE_DIR}/src/`
> (default `/fsx/namd/src/`), or set `NAMD_SRC` to its path. This repository does not redistribute NAMD.

```bash
# After staging /fsx/namd/src/NAMD_3.0.2_Source.tar.gz: the hpc8a build, on an hpc8a node
sbatch x86/build_namd_x86.sbatch

# The c8i build, on a c8i node
TARGET_CPU=c8i sbatch -p c8i -C c8i.96xlarge x86/build_namd_x86.sbatch
```

Settings such as `TARGET_CPU` go in the job's environment, which sbatch passes to the job (see "Passing settings").

The build script:

1. installs the compilers, `make` and TCL's headers with `dnf` (through `sudo`);
2. builds FFTW as a static, single-precision library inside the install, so `namd3` needs no FFTW library on the
   compute nodes. Before it extracts the FFTW tarball, downloaded or staged, it checks the tarball's SHA-256 against
   `FFTW_SHA256` and stops on a mismatch;
3. builds the Charm++ that ships with the NAMD source (`mpi-linux-x86_64 smp --with-production`), with `-O3` and
   the target's `-march` and `-mtune`, against the Open MPI module;
4. configures NAMD for that Charm++, the system TCL and the static FFTW, and compiles it with the options of the
   target's NAMD arch file and the target's `-march` and `-mtune` (through `./config --cxx-opts` and `--cc-opts`);
5. builds NAMD's `psfgen`, with the molfile plugins of NAMD's source, which the launcher builds the 20STMV system
   with (a `psfgen` that does not build leaves `namd3` installed, with a `NOTE:`, since only `MODEL=20STMV` needs it);
6. installs `namd3` and `psfgen` under `${BASE_DIR}/x86_64/<version>-<target>/bin/`, with an env script,
   `namd-<version>-x86-env.sh`, that loads the Open MPI and `libfabric-aws` modules, puts them on the `PATH`, and
   names the target (`NAMD_TARGET_CPU`) and its instruction set (`NAMD_ISA`).

By default the build loads the Open MPI module without a version (`OPENMPI_MODULE` is `openmpi`), so it links the
cluster's Open MPI 4 release, and prints `Open MPI module: openmpi/<version>`. The env script loads the same module
name, and its header comment names the module the build loaded. An env script written by an earlier version of this
script loads `openmpi/4.1.7`: on a cluster with another Open MPI 4 release, rebuild, or change that line to
`module load openmpi libfabric-aws 2>/dev/null || true`.

| `TARGET_CPU` | For | `-march` / `-mtune` | NAMD arch file | Instruction set |
|---|---|---|---|---|
| `hpc8a` (default), `hpc7a`, `m8a` | hpc8a, hpc7a and m8a instances | `x86-64-v4` / `znver4` | `Linux-AVX512-g++` | AVX-512 |
| `c8i`, `r8i` | c8i and r8i instances | `x86-64-v4` / `sapphirerapids` | `Linux-AVX512-g++` | AVX-512 |
| `hpc6id` | hpc6id instances | `x86-64-v4` / `icelake-server` | `Linux-AVX512-g++` | AVX-512 |
| `hpc6a` | hpc6a instances | `x86-64-v3` / `znver3` | `Linux-x86_64-g++` | AVX2 |

The `Linux-AVX512-g++` arch file compiles NAMD with `-O3 -fexpensive-optimizations -ffast-math -mavx512f -mavx512dq
-DNAMD_AVXTILES`: AVX-512, and NAMD's mixed-precision AVX-512 tile-list kernels. The `Linux-x86_64-g++` arch file has
the first three options only: hpc6a's CPU has no AVX-512. GCC 11, the default compiler of Amazon Linux 2023, has no
`znver5` or `graniterapids` tuning, so the hpc8a and m8a targets tune for `znver4`, and the c8i and r8i targets for
`sapphirerapids`. A build runs on every size of its instance family, and the script can build any target on any
x86_64 node. It never overwrites an install: remove `${BASE_DIR}/x86_64/<version>-<target>/` to build again. The job asks Slurm for
two hours (`#SBATCH --time=02:00:00`); pass `sbatch --time` to change it.

| Variable | Default | Description |
|---|---|---|
| `NAMD_VERSION` | `3.0.2` | NAMD release (with the Charm++ it bundles) |
| `TARGET_CPU` | `hpc8a` | The build target, from the table above |
| `BASE_DIR` | `/fsx/namd` | Install root |
| `COMPILE_CORES` | `48` | Parallel build jobs |
| `NAMD_SRC` | `${BASE_DIR}/src/NAMD_${NAMD_VERSION}_Source.tar.gz` | The staged source tarball |
| `NAMD_SRC_URL` | none | A private mirror to fetch the source from when it is not staged |
| `OPENMPI_MODULE` | `openmpi` | The Open MPI module Charm++ is built against and the env script loads; with no version, the cluster's Open MPI 4 release |
| `FFTW_VERSION` | `3.3.10` | FFTW release, fetched from fftw.org unless `${BASE_DIR}/src/fftw-<version>.tar.gz` exists |
| `FFTW_SHA256` | FFTW's published SHA-256 for 3.3.10 | The FFTW tarball's expected SHA-256. For another version with none set, the build prints the tarball's SHA-256 and goes on |

## Run

```bash
# ApoA1 on one node
sbatch --nodes=1 x86/namd-benchmark.sbatch

# STMV on four hpc8a.96xlarge nodes, over EFA, with 48 processes per node (see "More than one node")
MODEL=STMV PROCS_PER_NODE=48 sbatch --nodes=4 x86/namd-benchmark.sbatch

# ApoA1 on one hpc7a.96xlarge
sbatch -p hpc7a -C hpc7a.96xlarge x86/namd-benchmark.sbatch
```

The job asks Slurm for two hours (`#SBATCH --time=02:00:00`), so a run that stops progressing gives its nodes back;
pass `sbatch --time` for a longer run. The launcher:

1. picks the build of the node's instance family, `${BASE_DIR}/x86_64/<version>-<family>/` (the highest version),
   from the instance type in the instance metadata, and sources its env script. With no build for that family, it
   takes the only build under `${BASE_DIR}/x86_64/`, with a `NOTE:` on stderr that names it; with several, it stops and
   asks for `NAMD_ENV`. An AVX-512 build on a node whose CPU has no AVX-512 stops the job before anything runs;
2. on more than one node, checks EFA with `fi_info -p efa`. When each process has at most 8 cores, it sets
   `FI_EFA_MR_CACHE_ENABLE=0` and `FI_EFA_INTER_MAX_MEDIUM_MESSAGE_SIZE=0`. A value the job's environment gives
   either one is kept, at any layout (see "More than one node"). It prints the values it passes on a line that starts
   with `EFA:`, or, when it passes neither, that libfabric's defaults apply;
3. fetches the deck into a cache on first use (its files, not the downloaded archive; for 20STMV, builds it, see
   "Benchmark models"), and copies it into a run
   directory of its own, `${BASE_DIR}/Run/<job>-<MODEL>-<cluster>-<nodes>x<instance type>-<PPN>ppn-<UTC time>/` (with
   `<PROCS_PER_NODE>x<PPN>ppn` for more than one process per node). The run's config names its output files without
   the deck's `/usr/tmp/` directory, so NAMD writes them (`.coor`, `.vel`, `.xsc`) in the run directory;
4. drops the page cache and enables transparent huge pages on every node, where `sudo` allows it;
5. waits, at most 30 seconds, while systemd-logind closes a session of the user on the node (see "Passing
   settings"), with a line that starts with `==> waited` when it does;
6. starts `namd3` with `mpirun`: `PROCS_PER_NODE` processes per node (`-np`, `--map-by ppr:<PROCS_PER_NODE>:node`),
   each with `+ppn PPN` worker threads, and `+setcpuaffinity` with the cores of each thread (see "Processes per node"
   and, below a full node of hpc8a.96xlarge or hpc7a.96xlarge, the flexible-cores list). It prints the whole command
   line first, on a line that starts with `==> mpirun`. On more than one node, Open MPI sends its traffic over EFA
   (`--mca pml cm --mca mtl ofi`, `FI_PROVIDER=efa`), and passes the EFA settings of step 2 that it sets or keeps
   to every process (`-x`);
7. reports the result of a complete run (see "Metrics") and records it with the contribution recorder (see
   "Contribute your results").

| Variable | Default | Description |
|---|---|---|
| `NAMD_ENV` | the build of the node's instance family | The build's env script |
| `MODEL` | `ApoA1` | `ApoA1`, `ATPase` (F1-ATPase), `STMV`, `DHFR` or `20STMV` |
| `TIMESTEPS` | `1000` | The run's `numsteps` (and a `run` line's steps), 1 to 10,000,000 |
| `PPN` | the process's cores − 1 | Worker threads (PEs) per process, 1 to 192. With one process per node on hpc8a.96xlarge and hpc7a.96xlarge: 23, 47, 71, 95, 119, 143, 167, 191 or 192 (see below). With more than one, the process's cores − 1. Set with `PROCS_PER_NODE` unset, it keeps one process per node |
| `PROCS_PER_NODE` | one for every 8 cores (24 on a 192-core node); `1` when the node's cores are not a multiple of 8 or `PPN` is set | NAMD processes per node: a number that divides the node's cores and leaves each process at least two (see "Processes per node"). `1` runs one process per node. On more than one node, see "More than one node" |
| `FI_EFA_MR_CACHE_ENABLE`, `FI_EFA_INTER_MAX_MEDIUM_MESSAGE_SIZE` | `0` and `0` on more than one node with at most 8 cores per process; libfabric's defaults otherwise | libfabric's EFA settings, which the launcher passes to every process when it sets them (see "More than one node"). On more than one node it keeps a value you give either one in the job's environment, at any layout: `0` (for the cache also `false`, `no` or `off`) brings the other to `0` too unless you give it a value, and any other value leaves the other at libfabric's default. On one node the launcher sets neither |
| `NAMD_EXTRA_ARGS` | none | `namd3` options added before the config, each a `+` and a name, for example `+notiles`. The launcher sets `+ppn`, `+setcpuaffinity`, `+pemap` and `+commap` itself |
| `BASE_DIR` | `/fsx/namd` | Root of the deck cache and the run directories (an absolute path) |
| `SOURCE` | `Community` | Your organization's label on the recorded runs (see "Contribute your results") |
| `DYNAMODB_RECORDER` | found from the submit directory | The contribution recorder to call (see "Contribute your results") |

## Passing settings

Pass the settings above in the job's environment, as the examples do (`MODEL=STMV sbatch ...`): sbatch passes its
environment to the job. With an `--export` list instead (`sbatch --export=ALL,MODEL=STMV ...`), Slurm loads your login
environment on the job's first node with `su - <user>`, which opens and closes a systemd-logind session there. On
nodes where systemd-logind removes a user's IPC objects once the user's last session has ended (`RemoveIPC=yes`, its
default), your files in `/dev/shm` on that node are removed about 10 seconds later
([logind.conf](https://www.freedesktop.org/software/systemd/man/latest/logind.conf.html), `RemoveIPC=` and
`UserStopDelaySec=`), including the shared memory that MPI creates for the processes on the node. So before it starts
MPI, the launcher waits while systemd-logind closes such a session (`loginctl show-user <uid> -p State` reads
`closing`), at most 30 seconds; with no such session it does not wait.

## Processes per node

Each NAMD process in SMP mode has one communication thread, which handles all of its messages to other processes.
NAMD's user guide ("Improving Parallel Scaling" and "CPU Affinity") notes that this thread can limit an SMP build that
spans several nodes, and shows `+pemap` and `+commap` for several processes per node. `PROCS_PER_NODE` (P) sets their
number. By default each process has 8 cores, when the node's cores are a multiple of 8 and `PPN` is unset: 24 processes
per node on 192 cores, 12 on 96 and 8 on 64. Otherwise the launcher starts one process per node, as `PROCS_PER_NODE=1`
does. One process per node ran most of the systems measured that way slower than processes of 8 cores, on one node too
(see [Best practices in brief](#best-practices-in-brief) and [Performance](#performance)).

- P divides the node's cores, C, into groups of G = C / P consecutive cores, one group per process, with at least two
  cores each.
- C is the number of CPUs the job has on the node (Slurm's `SLURM_CPUS_ON_NODE`), which the launcher takes as cores.
  With simultaneous multithreading on, those CPUs are hardware threads, and a full node's layout puts a thread on each
  of them, so two of the job's threads share each core. The launcher then prints a `NOTE:` (when `/proc/cpuinfo` shows
  a socket more hardware threads than cores) and runs as asked: the layouts here, and the results under
  [Performance](#performance), are for one thread per core.
- On a full node, which more than one process per node always is, each process takes its group: its communication
  thread the group's first core, and its `PPN` = G − 1 worker threads the other cores. In NAMD's list syntax that is
  `+commap 0-<C-1>:<G> +pemap 1-<C-1>:<G>.<G-1>`; with P = 1 and `PPN` = C − 1, the communication thread takes core 0
  and the worker threads the others. Every node of the run uses the same cores.
- With more than one process per node, `PPN` is G − 1: leave it unset. With one process, a `PPN` equal to the node's
  cores leaves no core for the communication thread: Charm++ then places the threads, and a `NOTE:` says so.
- On hpc8a.96xlarge and hpc7a.96xlarge, each process's group must be whole CCDs of 8 cores, or half of one: P = 1, 2,
  3, 4, 6, 8, 12, 24 or 48. At 48, two processes of 4 cores share each CCD and its L3 cache. Any other P stops the job
  before anything runs.
- Submit without `--ntasks-per-node`, as the examples do, or with `--ntasks-per-node` equal to the processes per node
  (P, by default C / 8): Open MPI starts at most Slurm's tasks per node on each node, so with fewer tasks per node than
  P the run does not start.

| Instance | Cores | P that the launcher takes |
|---|--:|---|
| hpc8a.96xlarge, hpc7a.96xlarge | 192 | 1, 2, 3, 4, 6, 8, 12, 24, 48 |
| m8a.48xlarge, c8i.96xlarge, r8i.96xlarge | 192 | any divisor of 192 up to 96 |
| hpc6a.48xlarge | 96 | any divisor of 96 up to 48 |
| hpc6id.32xlarge | 64 | any divisor of 64 up to 32 |

For example, STMV on two hpc8a.96xlarge nodes with 24 processes per node, each with 7 worker threads:

```bash
MODEL=STMV PROCS_PER_NODE=24 sbatch --nodes=2 x86/namd-benchmark.sbatch
```

## More than one node

On more than one node, two things set NAMD's speed beyond the node count: the number of processes per node, by default
one for every 8 cores, and two libfabric settings for EFA, which the launcher sets with at most 8 cores per process.

**The processes per node.** Each process's communication thread carries all of that process's messages to other
processes, so on more than one node the process count sets how many threads share that work. Give each process 8 or 4
cores: 24 or 48 processes per node on hpc8a.96xlarge, hpc7a.96xlarge, m8a.48xlarge, c8i.96xlarge and r8i.96xlarge, 12 or
24 on hpc6a.48xlarge, and 8 or 16 on hpc6id.32xlarge. Which of the two runs faster depends on the system, the node count
and the instance type, so measure both for yours: [Performance](#performance) gives both for every system and type
measured, the faster in bold. In those runs, 8 cores per process ran 20STMV faster at every node count. 4 cores ran DHFR
and ApoA1 faster on 2 nodes, F1-ATPase at every node count measured, and STMV on 4 or more, of hpc8a.96xlarge,
hpc7a.96xlarge and c8i.96xlarge (STMV on 4 hpc7a.96xlarge nodes by less than the spread of the 8-core runs). On
hpc6a.48xlarge and hpc6id.32xlarge, 8 cores ran every system but DHFR faster on 2 nodes (ApoA1 on hpc6id.32xlarge by
less than the spread of the 8-core runs). On two hpc8a.96xlarge nodes, `PROCS_PER_NODE=24` ran STMV fastest of the
seven layouts of the tables below, on both of their bases: 48 processes per node, at 2.06× in the second table (against
one node at 48), ran at 0.94× and 0.97× the rate of 24 on the same nodes (the third table's "Against 24" columns).

**The EFA settings.** By default, libfabric's EFA provider registers the memory of each message larger than one
packet with the EFA device as it sends it, through a cache that finds an earlier registration only when the new
message lies inside it. The memory of NAMD's messages keeps coming back at new addresses and sizes, so for thousands of
steps a share of those messages, more than a quarter at first, need a registration of their own, each a command that
the device processes in turn. Those registrations set the time per step, and NAMD's `Benchmark time:` lines, which the
launcher reports, fall in those steps. With

```bash
export FI_EFA_MR_CACHE_ENABLE=0 FI_EFA_INTER_MAX_MEDIUM_MESSAGE_SIZE=0
```

passed to every process (`mpirun -x`), the provider instead copies every message larger than one packet into buffers
it registered at start-up, and registers no message's memory. The copies are work for each process's communication
thread. On more than one node the launcher therefore sets the two settings when each process has at most 8 cores,
where they made both the launcher's result and the later steps faster, and leaves libfabric's defaults with larger
processes, where they made the later steps slower (tables below). The job's log says which on a line that starts with
`EFA:`. A value you give either setting in the job's environment is kept, at any layout. Turning one off asks for
the two together: with `FI_EFA_MR_CACHE_ENABLE=0` (or `false`, `no` or `off`), or with
`FI_EFA_INTER_MAX_MEDIUM_MESSAGE_SIZE=0`, the launcher passes `0` for the other one too, unless you give it a value as
well. Any other value leaves the other setting at libfabric's default, so `FI_EFA_MR_CACHE_ENABLE=1` alone runs with
libfabric's defaults at any layout. Keep the two together if you set both: with the cache off and the medium protocol
on, the provider registers the memory of every medium-sized message with no cache. On one node the launcher sets
neither: the processes of one node reach each other through shared memory, and the EFA device carries none of their
messages.

The tables give STMV's speed on more than one node against one node of the same type at the same layout (higher is
faster; 2.00× is twice as fast), from 10,000-step runs, on two bases: the launcher's result, the run's last
`Benchmark time:` line, which NAMD prints in the first 1,000 steps whatever the run's length; and the mean time per
step of steps 5,001 to 10,000. Each value is a ratio of means, the mean time per step of its reference runs over that
of its own runs. The reference is one node of the same type at the same layout or, in the third table's "Against 24"
columns, 24 processes per node on the same nodes. The values rest on 1 to 3 runs on more than one node (1 for most rows
of the second table and for the third table's 2, 4 and 8 nodes), and 2 to 8 on one node. They are means, not the
medians of [Performance](#performance).

| hpc8a.96xlarge, 24 processes per node of 7 worker threads (8 cores each) | With the two settings: the launcher's result | With them: steps 5,001 to 10,000 | Without them: the launcher's result | Without them: steps 5,001 to 10,000 |
|---|--:|--:|--:|--:|
| 2 nodes | 1.93× | 1.92× | 0.77× | 1.54× |
| 4 nodes | 2.70× | 2.63× | 0.72× | 1.61× |
| 8 nodes | 4.06× | 3.79× | 0.80× | 1.83× |

| hpc8a.96xlarge, 2 nodes: processes per node (cores each) | With the two settings: the launcher's result | With them: steps 5,001 to 10,000 | Without them: the launcher's result | Without them: steps 5,001 to 10,000 | The launcher |
|---|--:|--:|--:|--:|---|
| 48 (4) | 2.06× | 1.99× | not measured | not measured | sets them |
| 24 (8) | 1.93× | 1.92× | 0.77× | 1.54× | sets them |
| 12 (16) | 1.11× | 1.11× | not measured | not measured | leaves the defaults |
| 8 (24) | 0.88× | 0.90× | 0.50× | 1.08× | leaves the defaults |
| 4 (48) | 0.45× | 0.45× | 0.44× | 0.78× | leaves the defaults |
| 2 (96) | 0.45× | 0.45× | 0.43× | 0.73× | leaves the defaults |
| 1 (192) | 0.23× | 0.23× | 0.26× | 0.39× | leaves the defaults |

| hpc8a.96xlarge, 48 processes per node of 3 worker threads (4 cores each), with the two settings | Against one node at 48 per node: the launcher's result | Against one node: steps 5,001 to 10,000 | Against 24 processes per node, the same allocation: the launcher's result | Against 24: steps 5,001 to 10,000 |
|---|--:|--:|--:|--:|
| 1 node | 1.00× | 1.00× | 0.91× | 0.89× |
| 2 nodes | 2.06× | 1.99× | 0.94× | 0.97× |
| 4 nodes | 3.83× | 3.81× | 1.29× | 1.30× |
| 8 nodes | 6.15× | 6.11× | 1.38× | 1.44× |

| hpc6id.32xlarge, 2 nodes, 8 processes per node of 7 worker threads (8 cores each) | With the two settings | Without them |
|---|--:|--:|
| The launcher's result | 1.87× | 1.28× |
| Steps 5,001 to 10,000 | 1.86× | 1.71× |

- With the two settings, steps 5,001 to 10,000 ran at 92% to 101% of the speed of the launcher's result, on every node
  count and layout measured. At 24 processes per node, three pairs of hpc8a.96xlarge nodes gave 1.81× to 1.94× on two
  nodes by the launcher's result, and 1.78× to 1.92× on steps 5,001 to 10,000; the tables give the pair that also ran
  without the settings.
- Without them, the time per step keeps falling for thousands of steps: on hpc8a.96xlarge, steps 5,001 to 10,000 ran
  1.5 to 2.3 times as fast as the launcher's result.
- With more than 8 cores per process, the settings made steps 5,001 to 10,000 slower: 1.20 times as slow at 8
  processes per node, and 1.6 to 1.7 times at 1, 2 and 4. At 8 processes per node they made the launcher's result 1.76
  times as fast, and at 1, 2 and 4 it was 0.89 to 1.04 times as fast with them. At 12 processes per node the runs used
  the settings only.
- On one node the settings changed the time per step by no more than the runs' own spread. Messages of 1 MiB or more
  are copied too, instead of read by the other node's device (RDMA read): STMV on two nodes, with libfabric's defaults,
  made one RDMA read in a 10,000-step run; a larger system or more nodes might make more.
- These figures are for STMV with the launcher's build, from 10,000-step runs. [Performance](#performance) gives every
  system measured on more than one node, from 1,000-step runs with the two settings at 8 and 4 cores per process. For
  24 processes per node on two hpc8a.96xlarge nodes it gives 2.03× against one node, where three pairs of nodes gave
  1.81× to 1.94× here: both are the launcher's result, of a run's first 1,000 steps, from other runs on other nodes.

## Cores per node on hpc8a.96xlarge and hpc7a.96xlarge

hpc8a.96xlarge and hpc7a.96xlarge have 192 cores in 24 CCDs of 8, each CCD with an L3 cache of its own. With one NAMD
process per node (`PROCS_PER_NODE=1`, or `PPN` set alone), it uses `PPN` + 1 cores, for its worker threads and its
communication thread, and only 24, 48, 72, 96, 120, 144, 168 or 192 cores per node give every CCD the same number of
threads ([Utils/flexible-cores](../../Utils/flexible-cores/)). So on these two types the launcher takes `PPN` = 23, 47,
71, 95, 119, 143, 167, 191 or 192, and stops at any other value before anything runs, with an `ERROR:` that names those
values.

- Below a full node (`PPN` 23 to 167), it pins the threads to the flexible-cores list of `PPN` + 1 cores: the
  communication thread to the list's first core (`+commap`), and the worker threads to the others (`+pemap`). The job
  log names the list on a line that starts with `Flexible cores:`, and every node of the run uses the same cores.
- At `PPN` 191 the process fills the node, as "Processes per node" describes; at 192 Charm++ places the threads.
- With no instance type from the instance metadata, a node that `lscpu` shows as AMD with 192 cores could be either
  type, so it gets the same check and lists, with a `NOTE:` on stderr. Any other node runs with no list, with a `NOTE:`
  that the check was skipped. The launcher reads `lscpu` only where the type changes what the job does: one process
  below a full node, or groups that are neither whole CCDs nor half of one. An m8a.48xlarge, with 192 AMD cores, is
  such a node too, so the m8a.48xlarge row of the table under "Processes per node" holds when the instance metadata
  names the type.
- Other instance types and sizes get no list and no check.

With one process below a full node, more cores are not always faster: on one hpc8a.96xlarge and one hpc7a.96xlarge,
ApoA1 ran fastest at 96 cores and F1-ATPase at 144 (on hpc7a.96xlarge, by less than the spread of the 168-core runs),
and 24 processes of 8 cores on the full node ran both faster than one process at any count (see [AMD: one process
below a full node](#amd-one-process-below-a-full-node)).

## Benchmark models

| `MODEL` | System | Atoms | Steps in the deck | PME grid | Deck |
|---|---|--:|--:|---|---|
| `DHFR` | Dihydrofolate reductase (the JAC benchmark) | 23,558 | 1,000,000 | 64 × 64 × 64 | [`dhfr_gpu.tar.gz`](https://www.ks.uiuc.edu/Research/namd/benchmarks/systems/dhfr_gpu.tar.gz) |
| `ApoA1` | Apolipoprotein A1 | 92,224 | 500 | 108 × 108 × 80 | [`apoa1.tar.gz`](https://www.ks.uiuc.edu/Research/namd/utilities/apoa1.tar.gz) |
| `ATPase` | F1-ATPase | 327,506 | 500 | 192 × 144 × 144 | [`f1atpase.tar.gz`](https://www.ks.uiuc.edu/Research/namd/utilities/f1atpase.tar.gz) |
| `STMV` | Satellite tobacco mosaic virus | 1,066,628 | 500 | 216 × 216 × 216 | [`stmv.tar.gz`](https://www.ks.uiuc.edu/Research/namd/utilities/stmv.tar.gz) |
| `20STMV` | 5 × 2 × 2 copies of STMV's periodic cell | 21,332,560 | 1,200 | 540 × 216 × 216 | Built from `stmv.tar.gz` with [`stmv_sc14.tar.gz`](https://www.ks.uiuc.edu/Research/namd/utilities/stmv_sc14.tar.gz) |

ApoA1, F1-ATPase and STMV come from the [NAMD utilities page](https://www.ks.uiuc.edu/Research/namd/utilities/), each
with PME and a time step of 1 fs. DHFR comes from [NAMD's benchmark
page](https://www.ks.uiuc.edu/Research/namd/benchmarks/), whose deck is set up for NAMD's GPU modes. The launcher runs
its GPU-offload NVE config, `dhfr_gpuoff_nve.namd`, which sets no GPU option (its `doGPUres` is 0): PME, a time step of
2 fs with rigid bonds, and full electrostatics every second step. In the run's config, `doBenchmark` and
`skipFFTWconfig` become 0, so NAMD runs every step asked for, with no `benchmarkTime` limit, and keeps its default FFTW
planning and load balancer, as the other decks do.

NAMD publishes no 20STMV deck, only the scripts that build it from STMV, from its SC14 benchmarks
([`stmv_sc14.tar.gz`](https://www.ks.uiuc.edu/Research/namd/utilities/stmv_sc14.tar.gz), on the utilities page;
see [NAMD's benchmark page](https://www.ks.uiuc.edu/Research/namd/benchmarks/)). On the first `MODEL=20STMV` run,
the launcher fetches the STMV deck (into its own cache, as `MODEL=STMV` does) and the scripts, runs their
`make_5x2x2stmv.pgn` with the build's `psfgen`, which writes the 21-million-atom system as a js structure
(`5x2x2stmv.js`) and a namdbin coordinate file (`5x2x2stmv.coor`), and keeps them, with the scripts and STMV's
parameter file, in `${BASE_DIR}/benchmarks/20STMV/`. `psfgen` runs on one core of the job's first node while the
other nodes wait, so run the first 20STMV job on one node. A build without `psfgen` stops the job before anything
is fetched. The system is built in a directory of its own and moved into place only once `psfgen` has written both
files. The directory gets mode 755 before the move, so that other users of a shared `BASE_DIR` can run 20STMV from it
too. The run directories link these files instead of copying them.

The scripts' config, `20stmv2fs.namd` (NPT, a time step of 2 fs with rigid bonds, a 12 Å cutoff, and PME every
third step), reads a compressed structure, which only NAMD's memory-optimized build (`./config --with-memopt`)
reads. This build is a regular one, so the run's config takes the alternative the file carries, commented out:
NAMD's plugin I/O (`usePluginIO yes`) and the js structure. A regular build keeps the whole structure in every NAMD
process, so the processes per node set the memory 20STMV needs on each node. In the runs under
[Performance](#performance), NAMD's `Benchmark time:` lines, which give one process's memory, gave 14,900 to 16,200 MB
at 4 cores per process on 2 or more nodes, and 18,100 to 22,600 MB on one node at 8. 20STMV ran at 8 cores per process
on one node and at 8 or 4 on more (24 or 48 processes per node on the 192-core types, 12 or 24 on hpc6a.48xlarge, 8 or
16 on hpc6id.32xlarge), and 8 cores per process ran it faster at every node count.

The launcher runs 1,000 steps of each deck by default (`TIMESTEPS`; DHFR's config takes them through its
`num_steps_run`). It fetches each deck on first use and keeps it at `${BASE_DIR}/benchmarks/<MODEL>/`; delete that
directory to fetch it again.

## Performance

The charts and tables below give relative values only: the speed the launcher reports, the days/ns of NAMD's last
`Benchmark time:` line in a run of 1,000 steps (`TIMESTEPS`' default; see "Metrics"), as the median over each
configuration's runs, against one node of the same CPU vendor and system = 1.00× (higher is faster). For the AMD types
that node is one `hpc7a.96xlarge`, and for the Intel types one `c8i.96xlarge`, each with 24 processes per node of 8
cores (7 worker threads and the communication thread). Parallel efficiency is a point's speed over its type's speed on
one node at 8 cores per process, divided by the node count. Each CPU vendor is against a reference of its own: the
tables never compare instance types of different vendors.

The runs used this directory's scripts: NAMD 3.0.2, built by `x86/build_namd_x86.sbatch` with each type's target
(AVX-512 with the tile-list kernels on every type but `hpc6a.48xlarge`, whose AVX2 build has none), with Charm++
`mpi-linux-x86_64-smp` on Open MPI 4.1.7. Every node was full (192 cores, 96 on `hpc6a.48xlarge`, 64 on
`hpc6id.32xlarge`), as 8 or 4 cores per process except in the tables of other layouts. On more than one node, Open MPI
ran over EFA, with the launcher's two EFA settings at 8 and 4 cores per process (see "More than one node"). The runs
were made in November 2026 in eu-north-1, with ParallelCluster 3.16.0, EFA installer 1.49.0 and Amazon Linux 2023;
`c8i.96xlarge` and `r8i.96xlarge` had simultaneous multithreading turned off (ParallelCluster's
`DisableSimultaneousMultithreading: true`). Values are medians of 3 runs, except where a cell gives its run count. †
marks a point whose fastest and slowest runs differ by more than 5% of its median, and — a point that was not measured.
DHFR and ApoA1 ran on 1 and 2 nodes only. Regenerate the charts with `python3 generate_charts.py` in
[`Doc/img/NAMD/`](../../Doc/img/NAMD/).

### AMD: one node

![NAMD on one node of three AMD instance types](../../Doc/img/NAMD/NAMD-AMD-SingleNode.png)

Relative performance on one node, at 8 cores per process (1 node `hpc7a.96xlarge` = 1.00×):

| Benchmark (atoms) | `hpc8a.96xlarge` | `hpc7a.96xlarge` | `hpc6a.48xlarge` |
|---|--:|--:|--:|
| DHFR (23,558) | 1.36× | 1.00× | 0.57× |
| ApoA1 (92,224) | 1.53× | 1.00× | 0.25× |
| F1-ATPase (327,506) | 1.49× | 1.00× | 0.26× |
| STMV (1,066,628) | 1.69× | 1.00× | 0.30× |
| 20STMV (21,332,560) | 1.71× | 1.00× | 0.22× |

With `+notiles`, which turns NAMD's AVX-512 tile-list kernels off, STMV ran on one `hpc8a.96xlarge` at 0.53× the rate
with the kernels on, so the kernels ran it 1.90 times as fast (3 runs each, 24 processes per node).

### AMD: more than one node

![NAMD on more than one node of three AMD instance types](../../Doc/img/NAMD/NAMD-AMD-Scaling.png)

Relative performance (1 node `hpc7a.96xlarge` = 1.00×) and, in brackets, parallel efficiency, at each node count with 8
and with 4 cores per process; in **bold**, the faster of the two.

`hpc8a.96xlarge`:

| Nodes, processes per node (cores each) | DHFR | ApoA1 | F1-ATPase | STMV | 20STMV |
|---|--:|--:|--:|--:|--:|
| 1, 24 (8) | 1.36× | 1.53× | 1.49× | 1.69× | 1.71× |
| 2, 24 (8) | 1.35× (49%) † | 1.44× (47%, 1 run) | 2.34× (78%) | **3.45×** (102%) | **3.32×** (97%) |
| 2, 48 (4) | **1.79×** (66%) | **1.81×** (59%, 1 run) | **2.67×** (89%) | 3.11× (92%) | 2.88× (84%) |
| 4, 24 (8) | — | — | 3.04× (51%, 5 runs) † | 5.35× (79%, 4 runs) † | **6.61×** (97%) |
| 4, 48 (4) | — | — | **4.50×** (75%) † | **6.13×** (90%) | 5.80× (85%) |
| 8, 24 (8) | — | — | 2.74× (23%) † | 7.00× (52%, 5 runs) † | **12.38×** (91%) |
| 8, 48 (4) | — | — | **4.67×** (39%) † | **9.78×** (72%) | 11.22× (82%) |

`hpc7a.96xlarge`:

| Nodes, processes per node (cores each) | DHFR | ApoA1 | F1-ATPase | STMV | 20STMV |
|---|--:|--:|--:|--:|--:|
| 1, 24 (8) | 1.00× | 1.00× | 1.00× | 1.00× | 1.00× |
| 2, 24 (8) | 0.84× (42%, 1 run) | 0.81× (41%, 2 runs) | 1.45× (72%, 4 runs) | **2.01×** (101%) | **1.97×** (99%) |
| 2, 48 (4) | **1.08×** (54%, 1 run) | **1.06×** (53%, 1 run) | **1.65×** (82%) | 1.74× (87%) | 1.71× (86%) |
| 4, 24 (8) | — | — | 1.71× (43%, 5 runs) † | 3.15× (79%) † | **3.87×** (97%) |
| 4, 48 (4) | — | — | **2.44×** (61%) | **3.29×** (82%) | 3.32× (83%) |
| 8, 24 (8) | — | — | 1.49× (19%) † | 4.16× (52%) † | **7.45×** (93%, 5 runs) |
| 8, 48 (4) | — | — | **2.30×** (29%) † | **5.34×** (67%) | 6.44× (80%) |

`hpc6a.48xlarge`, with 96 cores per node:

| Nodes, processes per node (cores each) | DHFR | ApoA1 | F1-ATPase | STMV | 20STMV |
|---|--:|--:|--:|--:|--:|
| 1, 12 (8) | 0.57× | 0.25× | 0.26× | 0.30× | 0.22× |
| 2, 12 (8) | 0.51× (44%, 1 run) | **0.49×** (96%) | **0.51×** (100%) | **0.61×** (100%) | **0.61×** (142%) |
| 2, 24 (4) | **0.55×** (48%, 2 runs) | 0.43× (84%) | 0.44× (86%) | 0.53× (87%) | 0.53× (123%) |
| 4, 12 (8) | — | — | **0.94×** (91%, 4 runs) | **1.23×** (101%) | **1.23×** (143%) |
| 4, 24 (4) | — | — | 0.88× (85%) | 1.08× (89%) † | 1.05× (123%) |
| 8, 12 (8) | — | — | 1.42× (69%, 5 runs) † | **2.12×** (87%) | **2.43×** (141%) |
| 8, 24 (4) | — | — | **1.52×** (74%) | 2.03× (84%) | 2.12× (123%) |
| 16, 12 (8) | — | — | — | 3.67× (75%) | **4.89×** (142%) |
| 16, 24 (4) | — | — | — | 3.66× (75%) | 4.26× (124%) |

On 16 `hpc6a.48xlarge` nodes, STMV ran at 3.67× with 8 cores per process and 3.66× with 4, a difference smaller than
the spread of either point's runs: a tie, so neither is in bold.

On `hpc6a.48xlarge`, 20STMV ran at 141% to 143% parallel efficiency on 2 to 16 nodes at 8 cores per process: one node
ran it slower per node than every larger count. The runs do not show why.

### AMD: processes per node on hpc8a.96xlarge

![NAMD on one and two hpc8a.96xlarge nodes at each number of processes per node](../../Doc/img/NAMD/NAMD-AMD-ProcessesPerNode.png)

The speed of each number of processes per node, on one node and on two, against one `hpc8a.96xlarge` at 24 processes per
node of the same system. On two nodes the launcher sets its two EFA settings at 8 or fewer cores per process and leaves
libfabric's defaults with more, as the second column says. With libfabric's defaults the time per step keeps falling for
thousands of steps, so the 1,000-step result of those layouts understates a longer run (see "More than one node").

One node:

| Processes per node (cores each) | ApoA1 | F1-ATPase | STMV |
|---|--:|--:|--:|
| 1 (192) | 0.34× (2 runs) | 0.76× (2 runs) | 0.90× (2 runs) |
| 2 (96) | 0.38× (2 runs) | 0.57× (2 runs) | 0.86× (1 run) |
| 4 (48) | 0.50× (2 runs) | 0.85× (2 runs) | 1.05× (2 runs) |
| 8 (24) | 0.67× (2 runs) | 0.98× (2 runs) | 1.07× (1 run) |
| 12 (16) | 0.81× (2 runs) | 1.02× | 1.05× (2 runs) |
| 24 (8) | 1.00× | 1.00× | 1.00× |

Two nodes:

| Processes per node (cores each) | EFA settings | ApoA1 | F1-ATPase | STMV |
|---|---|--:|--:|--:|
| 1 (192) | libfabric's defaults | 0.05× (2 runs) | 0.12× † | 0.26× (2 runs) |
| 2 (96) | libfabric's defaults | 0.07× (1 run) | 0.19× † | 0.36× (1 run) |
| 4 (48) | libfabric's defaults | 0.07× (1 run) | 0.21× (2 runs) | 0.46× (1 run) |
| 8 (24) | libfabric's defaults | 0.09× (2 runs) | 0.31× (1 run) | 0.55× (1 run) |
| 12 (16) | libfabric's defaults | 0.09× (1 run) | 0.31× (2 runs) | 0.69× (1 run) |
| 24 (8) | the two settings | 0.94× (1 run) | 1.56× | 2.03× |
| 48 (4) | the two settings | 1.18× (1 run) | 1.78× | 1.83× |

On one node, 4 to 12 processes ran STMV at 1.05× to 1.07× the rate of 24 (1 or 2 runs each), while ApoA1 ran fastest at
24 processes per node. On two nodes, 24 and 48 processes per node ran every system faster than any layout with more than
8 cores per process.

### AMD: one process below a full node

With one process per node, its `PPN` worker threads and its communication thread on one of the flexible-cores counts
(see "Cores per node on hpc8a.96xlarge and hpc7a.96xlarge"), against one `hpc7a.96xlarge` at 24 processes per node of
the same system. The last row is the full node as 24 processes of 8 cores:

| Cores per node (worker threads) | `hpc8a.96xlarge`: ApoA1 | `hpc8a.96xlarge`: F1-ATPase | `hpc8a.96xlarge`: STMV | `hpc7a.96xlarge`: ApoA1 | `hpc7a.96xlarge`: F1-ATPase | `hpc7a.96xlarge`: STMV |
|---|--:|--:|--:|--:|--:|--:|
| 24 (23) | 0.29× (4 runs) | 0.28× | 0.35× (4 runs) | 0.17× (4 runs) | 0.17× | 0.18× |
| 48 (47) | 0.54× | 0.54× | 0.68× | 0.33× | 0.33× | 0.36× |
| 72 (71) | 0.72× | 0.74× | 0.93× | 0.47× (4 runs) | 0.49× (4 runs) | 0.52× |
| 96 (95) | 0.89× | 0.92× | 1.12× | 0.60× | 0.61× (4 runs) | 0.67× (4 runs) |
| 120 (119) | 0.59× | 1.05× | 1.25× | 0.41× (4 runs) | 0.74× (4 runs) | 0.80× (4 runs) |
| 144 (143) | 0.58× | 1.17× | 1.36× | 0.40× (6 runs) † | 0.85× (4 runs) | 0.91× (4 runs) |
| 168 (167) | 0.54× † | 1.07× † | 1.47× | 0.42× | 0.84× † | 1.01× |
| 192 (191) | 0.53× (2 runs) | 1.14× (2 runs) | 1.53× (2 runs) | — | — | 1.06× (2 runs) |
| 192, as 24 processes of 8 cores (7 each) | 1.53× | 1.49× | 1.69× | 1.00× | 1.00× | 1.00× |

**Key takeaways for the AMD types:**

- `hpc8a.96xlarge` ran every system fastest of the three types, at 1.36× to 1.71× the rate of one `hpc7a.96xlarge` on
  one node, and at every node count measured. `hpc6a.48xlarge` ran them at 0.22× to 0.57× on one node.
- On `hpc8a.96xlarge` and `hpc7a.96xlarge`, a second node ran DHFR at 1.08× to 1.31× and ApoA1 at 1.06× to 1.18× the
  rate of one node (54% to 66% and 53% to 59% parallel efficiency; 1 run each on 2 nodes, 3 for DHFR on
  `hpc8a.96xlarge`). F1-ATPase kept 82% to 89% on 2 nodes, 61% to 75% on 4 and 29% to 39% on 8; STMV 67% to 72% on 8
  and 20STMV 91% to 93% on 8.
- On `hpc6a.48xlarge`, ApoA1 kept 96% parallel efficiency on 2 nodes, F1-ATPase 74% on 8 and STMV 75% on 16.
- 4 cores per process ran the systems up to F1-ATPase's size faster on more than one node of `hpc8a.96xlarge` and
  `hpc7a.96xlarge`, and STMV from 4 nodes (on 4 `hpc7a.96xlarge` nodes, by less than the spread of the 8-core runs); 8
  cores ran 20STMV faster everywhere.
- With one process per node, more cores slowed ApoA1 beyond 96 cores on both 192-core types, and F1-ATPase beyond 144 on
  `hpc8a.96xlarge` (on `hpc7a.96xlarge`, 144 and 168 cores differed by less than the spread of the 168-core runs); 24
  processes of 8 cores ran both faster than one process at any count.
- F1-ATPase on 4 and 8 nodes of `hpc8a.96xlarge` and `hpc7a.96xlarge` varied the most from run to run, by up to 37%.

### Intel: one node

![NAMD on one node of three Intel instance types](../../Doc/img/NAMD/NAMD-Intel-SingleNode.png)

Relative performance on one node, at 8 cores per process (1 node `c8i.96xlarge` = 1.00×):

| Benchmark (atoms) | `c8i.96xlarge` | `r8i.96xlarge` | `hpc6id.32xlarge` |
|---|--:|--:|--:|
| DHFR (23,558) | 1.00× † | 1.00× | 0.50× † |
| ApoA1 (92,224) | 1.00× | 1.00× † | 0.26× |
| F1-ATPase (327,506) | 1.00× | 1.01× | 0.27× |
| STMV (1,066,628) | 1.00× | 1.00× | 0.28× |
| 20STMV (21,332,560) | 1.00× | 0.98× | 0.22× |

With `+notiles`, STMV ran on one `c8i.96xlarge` at 0.53× the rate with the kernels on, so the kernels ran it 1.89 times
as fast (3 runs each, 24 processes per node).

### Intel: more than one node

![NAMD on more than one node of three Intel instance types](../../Doc/img/NAMD/NAMD-Intel-Scaling.png)

Relative performance (1 node `c8i.96xlarge` = 1.00×) and, in brackets, parallel efficiency, at each node count with 8
and with 4 cores per process; in **bold**, the faster of the two.

`c8i.96xlarge`:

| Nodes, processes per node (cores each) | DHFR | ApoA1 | F1-ATPase | STMV | 20STMV |
|---|--:|--:|--:|--:|--:|
| 1, 24 (8) | 1.00× † | 1.00× | 1.00× | 1.00× | 1.00× |
| 2, 24 (8) | 0.83× (42%, 1 run) | 0.66× (33%, 2 runs) | 1.06× (53%) † | **1.74×** (87%) † | **1.99×** (100%, 4 runs) |
| 2, 48 (4) | **1.18×** (59%, 1 run) | **0.89×** (44%) † | **1.54×** (77%) | 1.69× (85%) | 1.73× (86%) |
| 4, 24 (8) | — | — | 1.44× (36%, 2 runs) | 2.16× (54%, 4 runs) | **3.88×** (97%, 4 runs) |
| 4, 48 (4) | — | — | **2.32×** (58%, 2 runs) | **2.81×** (70%) † | 3.36× (84%) |

`r8i.96xlarge`:

| Nodes, processes per node (cores each) | DHFR | ApoA1 | F1-ATPase | STMV | 20STMV |
|---|--:|--:|--:|--:|--:|
| 1, 24 (8) | 1.00× | 1.00× † | 1.01× | 1.00× | 0.98× |
| 2, 24 (8) | — | — | — | 1.59× (79%) | **1.95×** (100%) |
| 2, 48 (4) | — | — | — | **1.71×** (85%) | 1.69× (86%) |

`hpc6id.32xlarge`, with 64 cores per node:

| Nodes, processes per node (cores each) | DHFR | ApoA1 | F1-ATPase | STMV | 20STMV |
|---|--:|--:|--:|--:|--:|
| 1, 8 (8) | 0.50× † | 0.26× | 0.27× | 0.28× | 0.22× |
| 2, 8 (8) | 0.35× (35%, 2 runs) † | **0.42×** (79%, 4 runs) † | **0.47×** (86%) | **0.53×** (93%) | **0.43×** (101%) |
| 2, 16 (4) | **0.55×** (55%, 2 runs) | 0.38× (73%) | 0.44× (82%) | 0.47× (83%) | 0.37× (86%) |
| 4, 8 (8) | — | — | 0.65× (60%) | 0.81× (71%) | **1.12×** (130%) |
| 4, 16 (4) | — | — | **0.77×** (71%) | **0.88×** (77%) | 0.96× (112%) |
| 8, 8 (8) | — | — | 0.92× (42%, 2 runs) | 1.48× (65%) † | **2.18×** (127%) † |
| 8, 16 (4) | — | — | **1.28×** (59%, 2 runs) | **1.64×** (72%) | 1.90× (110%) |
| 16, 8 (8) | — | — | — | 1.95× (43%, 2 runs) | **4.19×** (122%) |
| 16, 16 (4) | — | — | — | **2.61×** (57%, 2 runs) | 3.65× (106%) |

On `hpc6id.32xlarge`, 20STMV ran at 122% to 130% parallel efficiency on 4 to 16 nodes at 8 cores per process. The runs
do not show why.

### Intel: processes per node on c8i.96xlarge

![NAMD on one and two c8i.96xlarge nodes at each number of processes per node](../../Doc/img/NAMD/NAMD-Intel-ProcessesPerNode.png)

The speed of each number of processes per node, on one node and on two, against one `c8i.96xlarge` at 24 processes per
node of the same system, with the EFA settings as the launcher chooses them (see the AMD section above).

One node:

| Processes per node (cores each) | ApoA1 | F1-ATPase | STMV |
|---|--:|--:|--:|
| 1 (192) | 0.15× (1 run) | 0.17× (1 run) | 0.17× (2 runs) † |
| 6 (32) | 0.12× (1 run) | 0.21× (1 run) | 0.68× (2 runs) |
| 24 (8) | 1.00× | 1.00× | 1.00× |

Two nodes:

| Processes per node (cores each) | EFA settings | ApoA1 | F1-ATPase | STMV |
|---|---|--:|--:|--:|
| 1 (192) | libfabric's defaults | 0.02× (2 runs) † | 0.02× (2 runs) | 0.02× (2 runs) † |
| 2 (96) | libfabric's defaults | 0.02× (1 run) | 0.03× (1 run) | 0.04× (2 runs) † |
| 6 (32) | libfabric's defaults | 0.05× (1 run) | 0.09× (1 run) | 0.15× (1 run) |
| 12 (16) | libfabric's defaults | 0.09× (1 run) | 0.39× (1 run) | 0.70× (1 run) |
| 24 (8) | the two settings | 0.66× (2 runs) | 1.06× † | 1.74× † |
| 48 (4) | the two settings | 0.89× † | 1.54× | 1.69× |

**Key takeaways for the Intel types:**

- `r8i.96xlarge` ran every system at 0.98× to 1.01× the rate of one `c8i.96xlarge` on one node, and `hpc6id.32xlarge` at
  0.22× to 0.50×.
- One process per node ran each system measured that way at 0.15× to 0.17× the rate of 24 processes of 8 cores (1 or 2
  runs each) on one `c8i.96xlarge` or `r8i.96xlarge`: give each process 8 cores on these types, on one node too.
- On `c8i.96xlarge`, a second node ran DHFR at 1.18× the rate of one node (1 run), and ApoA1 at 0.89× (3 runs, from
  0.80× to 1.01×).
  F1-ATPase kept 77% parallel efficiency on 2 nodes and 58% on 4, STMV 87% on 2 and 70% on 4, and 20STMV 97% on 4.
- On `hpc6id.32xlarge`, STMV kept 72% parallel efficiency on 8 nodes and 57% on 16, and F1-ATPase 71% on 4.

## Metrics

NAMD prints its speed while it runs, on lines of this form:

```
Info: Benchmark time: <CPUs> CPUs <s> s/step <d> days/ns <MB> MB memory
```

NAMD prints a timing line every 5 × `stepspercycle` steps, 100 for these decks (DHFR's config leaves `stepspercycle`
at NAMD's default, 20): `Initial time:` for the first three, then `Benchmark time:` up to step 900, each one the wall
time per step over the 100 steps before it. A run of 1,000 steps, the launcher's default, prints six `Benchmark time:`
lines, for steps 400 to 900; the utilities decks' own 500 steps print two. 20STMV's config has a `stepspercycle` of
24, so NAMD prints its timing lines every 120 steps: five `Benchmark time:` lines in 1,000 steps, for steps 480 to
960, and six in the config's own 1,200. NAMD's user guide ("Improving Parallel Scaling") points to these lines to
measure parallel performance. The launcher takes the days/ns of the last one and reports ns/day = 1 / (days/ns), with
NAMD's closing `WallClock:` time. On more than one node, these lines come close to the speed of the run's later steps
only with the EFA settings of "More than one node", which the launcher sets with at most 8 cores per process: with
libfabric's defaults the time per step keeps falling for thousands of steps, and these lines fall in those steps.

When NAMD fails, the job ends with NAMD's exit status, after an `ERROR:` that names the run's `namd.out`. When NAMD
exits 0, the launcher reports a result only from a complete run: `namd.out` must have NAMD's closing `WallClock:` line,
and its last `Benchmark time:` line must give a positive days/ns. Otherwise it prints `NOTE: not recorded: <why>` and
an `ERROR:` that say what is missing, no results block and no `NAMDRESULT` line, and the job ends with status 1.

The results block ends with one line that scripts can parse:

```
NAMDRESULT model=<MODEL> nodes=<nodes> ppn=<PPN> instance=<instance type> days_per_ns=<d> ns_per_day=<r> wallclock=<s> procs_per_node=<P>
```

## Checking a run

In the run directory's `namd.out`:

- `Charm++> Running in SMP mode: <n> processes, <PPN> worker threads (PEs) + 1 comm threads per process`: nodes ×
  `PROCS_PER_NODE` processes, with the `PPN` asked for;
- `Charm++> cpu affinity enabled.`: Charm++ binds the threads to cores;
- `Charm++> cpuaffinity PE-core map (OS indices): <the +pemap value>`: the worker threads' cores, as the launcher
  passed them (no such line when Charm++ places the threads). The log does not name the communication threads' cores.
  While NAMD runs, a thread's cores are the `Cpus_allowed_list` line of `/proc/<pid>/task/<tid>/status` on its node,
  for namd3's process id `<pid>` and the thread's id `<tid>`: one core for a pinned thread. Each process's
  communication thread is its main thread, whose thread id is the process id;
- `Info: MIXED PRECISION AVX-512 TILES OPTIMIZATIONS: ENABLED`: the AVX-512 tile-list kernels are on. NAMD's `+notiles`
  option turns them off.

On more than one node, the job's log shows the `fi_info` listing of provider `efa`, and a line that starts with
`EFA:`: `EFA: FI_EFA_MR_CACHE_ENABLE=0 FI_EFA_INTER_MAX_MEDIUM_MESSAGE_SIZE=0` with at most 8 cores per process, and
`EFA: libfabric's defaults (...)` with larger processes. When your job gives either setting a value, the line names
the values passed, and a setting left alone as `... at libfabric's default`.

## Contribute your results

The benchmark script calls [`dynamodb/record-benchmark.sh`](dynamodb/record-benchmark.sh) after every complete run:
one whose `namd.out` ends with NAMD's `WallClock:` line and whose last `Benchmark time:` line gives a positive days/ns.
For any other run the job log says `NOTE: not recorded: <why>`, and the recorder is not called. The recorder saves the
run as a small JSON record (`<record_id>.json`, in the run directory) and adds it to the shared AI-Powered HPC
benchmark dataset when you have write access to it. That dataset trains a model that predicts HPC performance on AWS,
so every result you share helps. Set `SOURCE=<YourOrg>` to tag your runs, and see
[BENCHMARK-RECORDERS.md](../BENCHMARK-RECORDERS.md) for the options and how to send the record in. To point the
launcher at another copy of the recorder, set `DYNAMODB_RECORDER`. A recorder problem never changes the job's exit
status: a `NOTE:` says so.

Each record carries the case, the days/ns and ns/day, NAMD's `WallClock:` time, the atom count, the number of steps
and the time step, NAMD's version and platform, the nodes, and the cores the run used: `PROCS_PER_NODE` × (`PPN` + 1)
per node, at most the node's cores. The launcher also hands the recorder what makes runs comparable, under the names
the dataset uses for them (`--metric procs_per_node=<PROCS_PER_NODE> --metric pes_per_proc=<PPN> --char
avx512_tiles=on|off`; `on` when `namd.out` says the AVX-512 tile-list kernels are `ENABLED`), so that records of runs
made with other layouts or kernels stay apart. It also passes the build's target and instruction set, which the env
script of a build made by `x86/build_namd_x86.sbatch` names (`--char target_cpu=<TARGET_CPU> --char isa=avx512|avx2`),
so that records of runs of other builds stay apart too. An env script that names neither adds neither.

On more than one node, the launcher also passes the EFA settings it gave NAMD's processes, as the job log's `EFA:` line
names them (for example `--char "efa_settings=FI_EFA_MR_CACHE_ENABLE=0 FI_EFA_INTER_MAX_MEDIUM_MESSAGE_SIZE=0"`), or
`--char "efa_settings=libfabric's defaults"` when it passed neither (see "More than one node"), so that records of
runs made with other settings stay apart too. On one node it passes none.

## Files

| File | Description |
|---|---|
| [`x86/build_namd_x86.sbatch`](x86/build_namd_x86.sbatch) | Builds static FFTW, Charm++ (`mpi-linux-x86_64-smp`, on the system Open MPI), NAMD and its `psfgen`; installs `namd3`, `psfgen` and the env script |
| [`x86/namd-benchmark.sbatch`](x86/namd-benchmark.sbatch) | Runs ApoA1, F1-ATPase, STMV, DHFR or 20STMV with `mpirun`; fetches and caches the deck (builds 20STMV's); reports days/ns and ns/day, and records a complete run |
| [`dynamodb/record-benchmark.sh`](dynamodb/record-benchmark.sh) | Records one run in the shared AI-Powered HPC benchmark dataset (see "Contribute your results") |
| [`dynamodb/README.md`](dynamodb/README.md) | How to run the recorder by hand |
| [`tests/test_namd_launcher.py`](../../tests/test_namd_launcher.py), [`tests/test_namd_build.py`](../../tests/test_namd_build.py), [`tests/test_namd_properties.py`](../../tests/test_namd_properties.py), [`tests/test_namd_recorder.py`](../../tests/test_namd_recorder.py) | Tests of the two scripts and the recorder, with stubs only: no NAMD, MPI, Slurm or AWS needed |
| [`Doc/img/NAMD/generate_charts.py`](../../Doc/img/NAMD/generate_charts.py) | Draws the charts of "Performance" from the relative values and run counts it holds (matplotlib) |
