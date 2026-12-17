# OpenRadioss

This directory contains scripts for building and benchmarking [OpenRadioss](https://openradioss.org/) on AWS HPC instances. OpenRadioss is the open-source version of Altair Radioss, an explicit finite-element solver for highly non-linear dynamic events (crash, impact, drop test, blast).

The scripts are organised by CPU architecture:

- [`x86/`](x86/) — builds and benchmarks for x86_64 (`hpc8a`, `hpc7a`)
- [`Arm/`](Arm/) — builds and benchmarks for aarch64 (`hpc7g` / Graviton3E, `m8g` / Graviton4)

OpenRadioss is a two-stage solver:

- **starter** — a single-node, OpenMP-only pre-processor that partitions the mesh into `NSPMD` subdomains and writes the partitioned restart files
- **engine** — the MPI + OpenMP parallel solver that advances the time integration

Both stages are built from source with OpenRadioss' own `build_script.sh`, from the repository that `OPENRADIOSS_REPO` names (see [Source and models](#source-and-models)). The engine is linked against the system OpenMPI on AL2023 so EFA is used automatically at runtime.

## Source and models

The scripts take the OpenRadioss source and the two benchmark models from a location you give. On 2026-12-10, the project's GitHub repository address, `https://github.com/OpenRadioss/OpenRadioss`, and the two models' download addresses on the OpenRadioss wiki answered "not found" (HTTP 404), and the wiki's Example Models page said that it could not be found.

- The build scripts clone the tag `OPENRADIOSS_TAG` from `OPENRADIOSS_REPO`: a git URL, or the absolute path of a local clone, that holds the tag. It has no default. Without it, a build stops before it makes its build directory, with a message.
- The benchmark scripts read the model's input decks from `MODEL_DIR` (by default `/fsx/openradioss/models/<model>`). When `MODEL_DIR` is empty or missing, they unpack the model's zip archive, `MODEL_ARCHIVE`, into it: an absolute path, or a URL that `curl -fL` downloads, so a download the server refuses stops the job with curl's message, before anything is unpacked. `MODEL_ARCHIVE` has no default. Without a model in `MODEL_DIR` and without `MODEL_ARCHIVE`, a benchmark stops before it makes its run directory, with a message that names both.

## x86 build

A single build script targets hpc8a (Zen5) and hpc7a (Zen4) — both AMD EPYC with AVX-512 — using GCC + OpenMPI:

```bash
# OPENRADIOSS_REPO: a local clone of OpenRadioss that holds the tag, or a git URL
OPENRADIOSS_REPO=/path/to/OpenRadioss sbatch x86/build_openradioss_x86.sbatch
```

- Compiler: GCC 11.5 (gfortran/gcc, system)
- Flags: `-O3 -march=x86-64-v4 -mtune=znver4` (AVX-512, Zen 4/5 tuning)
- MPI: the system OpenMPI 4 at `/opt/amazon/openmpi` (EFA-enabled), from the `openmpi` module
- Install location: `/fsx/openradioss/x86_64/latest-20260319`
- Environment script: `/fsx/openradioss/x86_64/openradioss-latest-20260319-env.sh`
- Build time: ~30 minutes

The build loads `openmpi` without a version, so it links the cluster's Open MPI 4 release, and prints `Open MPI module: openmpi/<version>`. The environment script loads `openmpi` the same way, and its header comment names the version the build linked. An environment script written by an earlier version of this script loads `openmpi/4.1.7`: on a cluster with another Open MPI 4 release, rebuild, or change that line to `module load openmpi`.

Override in the job's environment (`VAR=value sbatch ...`):

| Variable | Default | Description |
|----------|---------|-------------|
| `OPENRADIOSS_TAG` | `latest-20260319` | Release tag to build, one that `OPENRADIOSS_REPO` holds |
| `OPENRADIOSS_REPO` | none | The OpenRadioss git repository to clone the tag from: a git URL or the absolute path of a local clone (see [Source and models](#source-and-models)) |
| `TARGET_CPU` | `hpc8a` | `hpc8a` / `hpc7a` (AVX-512 Zen 4/5) or `generic-avx2` (portable Zen 3+) |
| `COMPILE_CORES` | `48` | Parallel compile threads |

GCC 11.5 (AL2023) does not know `znver5`, so Zen 5 is compiled with `-mtune=znver4` — AVX-512 is still emitted and runs at full speed on Zen 5. A few Zen 5-only scheduling tweaks are missed but they have no measurable effect on OpenRadioss performance.

## Arm build

A single build script targets both Graviton generations. The generation is auto-detected from `/proc/cpuinfo` (`CPU part` field: `0xd40` = Neoverse V1 / Graviton3E, `0xd4f` = Neoverse V2 / Graviton4) so the same script works on hpc7g (16xlarge) and m8g (48xlarge). Build times are ~30 min.

Upstream ships two Arm build targets: `linuxa64` (Arm Compiler for Linux / ArmFlang) and `linuxa64_gf` (GCC + gfortran). We use the GCC path because AL2023 does not ship ACfL by default, and OpenFOAM / WRF on this cluster already use the GCC path.

> **Note:** OpenRadioss' HOWTO documentation refers to the Arm GCC target as `linux64a_gf`, but the actual directory in the source tree is `linuxa64_gf`. Our script uses the correct name.

### Which OpenMPI version?

Two `OMPI_VERSION` knobs are supported:

- `OMPI_VERSION=4` (default) — builds against the system OpenMPI 4 at `/opt/amazon/openmpi` (the `openmpi` module), for Graviton3E at full density (64 ranks/node). At Graviton4's 192 ranks/node it reaches an EFA endpoint limit, so use `OMPI_VERSION=5` there.
- `OMPI_VERSION=5` — builds against the system OpenMPI 5 at `/opt/amazon/openmpi5` (the `openmpi5` module). Handles full-density EFA on both platforms. **Use this for Graviton4.**

```bash
# Graviton3E (hpc7g.16xlarge, 64 cores) — OpenMPI 4 (the default)
OPENRADIOSS_REPO=/path/to/OpenRadioss sbatch -p hpc7g --ntasks-per-node=64 Arm/build_openradioss_arm.sbatch

# Graviton4 (m8g.48xlarge, 192 cores) — OpenMPI 5 required for 192 rpn
OPENRADIOSS_REPO=/path/to/OpenRadioss OMPI_VERSION=5 sbatch -p m8g --ntasks-per-node=192 Arm/build_openradioss_arm.sbatch
```

Install locations (named after the detected target + OpenMPI generation):

| Target | OpenMPI | Install prefix | Env script |
|--------|---------|----------------|------------|
| Graviton3E | 4 | `/fsx/openradioss/aarch64-graviton3` | `aarch64-graviton3/openradioss-latest-20260319-env.sh` |
| Graviton3E | 5 | `/fsx/openradioss/aarch64-graviton3-ompi5` | `aarch64-graviton3-ompi5/openradioss-latest-20260319-ompi5-env.sh` |
| Graviton4 | 5 | `/fsx/openradioss/aarch64-graviton4-ompi5` | `aarch64-graviton4-ompi5/openradioss-latest-20260319-ompi5-env.sh` |

The build loads `openmpi` or `openmpi5` without a version, so it links the cluster's release of that series, and prints `Open MPI module: <module>/<version>`. The environment script loads the module the same way, and its header comment names the version the build linked. An environment script written by an earlier version of this script loads `openmpi/4.1.7` or `openmpi5/5.0.9amzn1`: on a cluster with another release, rebuild, or change that line to `module load openmpi` or `module load openmpi5`.

Override in the job's environment (`VAR=value sbatch ...`):

| Variable | Default | Description |
|----------|---------|-------------|
| `OPENRADIOSS_TAG` | `latest-20260319` | Release tag to build |
| `OPENRADIOSS_REPO` | none | The OpenRadioss git repository to clone the tag from: a git URL or the absolute path of a local clone (see [Source and models](#source-and-models)) |
| `OMPI_VERSION` | `4` | `4` or `5` |
| `TARGET` | `auto` | `graviton3` or `graviton4` to override CPU auto-detection |
| `COMPILE_CORES` | `48` | Parallel compile threads |

### Upstream workarounds baked into the build

Both build scripts transparently patch or work around a handful of issues in the upstream OpenRadioss release so that the installed tree runs cleanly on AL2023. They are explained in comments in the scripts and called out here for visibility:

1. **Arm GCC release-build missing `${md5_inc}` in C/CXX flags** — `starter/CMake_Compilers/cmake_linuxa64_gf.txt` and the equivalent engine file use `${zlib_inc}` but not `${md5_inc}` in the release-build flag lines, so Starter fails with `fatal error: md5.h: No such file or directory`. The Arm build script patches both files in-place. The debug/asan branches of those files already have `${md5_inc}` — only the release path is broken upstream.
2. **CMake hardcodes `/lib` not `/lib64` for `-mpi-root`** — the `-mpi-root` CLI option expands to `-L${root}/lib`, but the Amazon-built OpenMPI on AL2023 places libraries under `lib64`. Both build scripts pass `-mpi-include` and `-mpi-libdir` explicitly instead.
3. **Bundled `libapr-1.so.0` is linked against `libcrypt.so.1`** — AL2023 ships only `libcrypt.so.2` via libxcrypt, so the bundled `extlib/hm_reader/linux*/libapr-1.so.0` fails to load once it's on `LD_LIBRARY_PATH`. Both build scripts rename the bundled file to `libapr-1.so.0.bundled` at install time so the system `/lib64/libapr-1.so.0` (which uses `libcrypt.so.2`) is picked up instead.

## Benchmark

Two benchmark models from the OpenRadioss example library are supported via the `MODEL` environment variable:

- `neon1m` — **Chrysler Neon 1M cells** crash test. ~1M elements, a short run on a single node. Good for smoke tests and per-rank tuning but saturates at 2 nodes — use Taurus for scaling studies.
- `taurus10m` — **Ford Taurus 10M cells** front-impact crash test. ~10M elements, a much longer run. This is the model used in the scaling charts below.

Each model's input decks are read from `MODEL_DIR` (by default `/fsx/openradioss/models/<model>`). The first run of a model with an empty `MODEL_DIR` unpacks the model's zip archive, `MODEL_ARCHIVE`, into it (see [Source and models](#source-and-models)). The examples below that set no `MODEL_ARCHIVE` expect the model in `MODEL_DIR` already.

### x86

```bash
# Neon 1M on hpc8a (default); this first run unpacks the model's archive into MODEL_DIR
MODEL_ARCHIVE=/path/to/Neon1m11_2017.zip sbatch --nodes=1 x86/openradioss-benchmark.sbatch

# Taurus 10M scaling sweep on hpc8a
for N in 1 2 4; do
  MODEL=taurus10m SIM_TIME=0.01 sbatch --nodes=$N x86/openradioss-benchmark.sbatch
done

# Same on hpc7a (same binary, AVX-512 Zen4)
for N in 1 2 4; do
  MODEL=taurus10m SIM_TIME=0.01 sbatch -p hpc7a --ntasks-per-node=192 --nodes=$N \
    x86/openradioss-benchmark.sbatch
done
```

### Arm

A single launcher works for both Graviton generations — pick the build via `OPENRADIOSS_ENV`, the partition via `-p`, and the rank count via `--ntasks-per-node`.

```bash
# Graviton3E (hpc7g, 64 cores/node)
MODEL=taurus10m SIM_TIME=0.01 OPENRADIOSS_ENV=/fsx/openradioss/aarch64-graviton3/openradioss-latest-20260319-env.sh \
  sbatch -p hpc7g --ntasks-per-node=64 --nodes=4 Arm/openradioss-benchmark.sbatch

# Graviton4 (m8g, 192 cores/node, OpenMPI 5)
MODEL=taurus10m SIM_TIME=0.01 OPENRADIOSS_ENV=/fsx/openradioss/aarch64-graviton4-ompi5/openradioss-latest-20260319-ompi5-env.sh \
  sbatch -p m8g --ntasks-per-node=192 --nodes=4 Arm/openradioss-benchmark.sbatch
```

All benchmark launchers:

- Use EFA for inter-node MPI (verified at job start via `fi_info`, `mpirun --version`, and a `ldd | grep libmpi|libfabric` sanity block in the slurm log)
- Print the OpenMPI MCA component selection at job start (`pml=cm`, `mtl=ofi`, `provider=efa`) so the log has direct evidence of the EFA fast path
- Create a unique run directory under `/fsx/openradioss/Run/`
- Drop page caches and enable transparent huge pages before the run
- Report Starter time, Engine time, total wall time, and the Radioss-reported `ELAPSED TIME` (from `engine.log`)

### Overrides

| Variable | Default | Description |
|----------|---------|-------------|
| `OPENRADIOSS_ENV` | see script | Path to environment setup script (select the build you want) |
| `MODEL` | `neon1m` | `neon1m` (Chrysler Neon 1M) or `taurus10m` (Ford Taurus 10M) |
| `SIM_TIME` | deck default | Override `/RUN` final simulation time in seconds — see below |
| `THREADS_PER_RANK` | `1` | OpenMP threads per MPI rank. Pure MPI (default) is fastest for both models on this hardware |
| `BASE_DIR` | `/fsx/openradioss` | Root for run output directories |
| `MODEL_DIR` | `/fsx/openradioss/models/<model>` | Directory that holds the model's input decks |
| `MODEL_ARCHIVE` | none | The model's zip archive, unpacked into `MODEL_DIR` when `MODEL_DIR` is empty or missing: an absolute path, or a URL that `curl -fL` downloads (see [Source and models](#source-and-models)) |
| `EFA_VERBOSE` | `0` | Set to `1` to add `--mca mtl_base_verbose 5 --mca pml_base_verbose 5` — useful once to confirm the EFA path, very noisy |

### Passing settings

Pass the settings above in the job's environment, as the examples do (`MODEL=taurus10m sbatch ...`): sbatch passes its environment to the job. With an `--export` list instead (`sbatch --export=ALL,MODEL=taurus10m ...`, or any other value but `ALL` or `NIL`, `NONE` included), Slurm loads your login environment on the job's first node with `su - <user>`, which opens and closes a systemd-logind session there. On nodes where systemd-logind removes a user's IPC objects once the user's last session has ended (`RemoveIPC=yes`, its default), your files in `/dev/shm` on that node are removed about 10 seconds later ([logind.conf](https://www.freedesktop.org/software/systemd/man/latest/logind.conf.html), `RemoveIPC=` and `UserStopDelaySec=`), including the shared memory that MPI creates for the ranks on the node. The benchmark launchers start MPI only once the starter, which runs as a single process, has partitioned the model, so they do not wait for such a session to close.

### Choosing `SIM_TIME` for Taurus

Taurus' recommended simulation times (from the OpenRadioss benchmark documentation) are:

| `SIM_TIME` | Cycles | Intended use |
|------------|--------|--------------|
| `0.00201` | ~10,000 | Cluster smoke test |
| `0.01001` | ~50,000 | **Performance / scaling studies** |
| `0.12001` | ~600,000 | Full 120 ms simulation |

The scaling numbers reported below use `SIM_TIME=0.01` (50,257 cycles). This is long enough that the engine dominates total wall time at all node counts and short enough to fit 3 replicas per node count in a reasonable queue-time budget.

## Performance

All performance charts use the same methodology: **Ford Taurus 10M**, `SIM_TIME=0.01` (50,257 cycles), pure MPI (1 OpenMP thread per rank), 3 replicas per data point (1 for 8N m8g). Performance is expressed as **speedup over a 1-node baseline** computed from the Radioss-reported engine `ELAPSED TIME`.

### x86 — hpc8a (Zen5) vs hpc7a (Zen4)

The same binary (built with `-march=x86-64-v4 -mtune=znver4`) runs on both instance families, so the comparison isolates the hardware contribution from any compiler-driven differences. Performance is normalised to a single `hpc7a.96xlarge` node — higher is better.

![OpenRadioss Taurus 10M hpc8a vs hpc7a](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/OpenRadioss/OpenRadioss-Taurus10M-Hpc8aVsHpc7a.png?raw=true)

| Nodes | Cores | hpc7a | hpc8a |
|------:|------:|------:|------:|
| 1 | 192 | 1.00× | **1.44×** |
| 2 | 384 | 1.75× | 2.44× |
| 4 | 768 | 3.00× | **4.14×** |

Key takeaways:

- A single hpc8a node delivers **1.44×** the performance of a single hpc7a node
- At 4 nodes — the scaling sweet spot on both families — hpc8a reaches **4.14×** vs **3.00×** for hpc7a (relative to 1N hpc7a)
- hpc8a maintains a consistent **38–44 %** advantage over hpc7a at every node count
- The chart stops at 4 nodes. From 4N to 8N (1536 ranks), hpc7a ran 1.26× as fast (3 runs at each node count, the medians) and hpc8a 1.31× as fast (3 runs at each, the medians), 63 % and 65 % of linear scaling, while "Contact sorting" grew from 18–21 % to 26–30 % of the CPU time (the CPU time summary at the end of `engine.log`). On hpc7a, the parallel efficiency against 1N falls from 75 % at 4N to 47 % at 8N.

### Arm — Graviton3E (c7gn) vs Graviton4 (m8g)

The Graviton3E runs used `c7gn.16xlarge`, which EC2 lists with the same 64 cores, clock, memory and EFA network bandwidth as `hpc7g.16xlarge`. The c7gn runs used the OpenMPI 4.1.7 build and the m8g runs the OpenMPI 5.0.9 build (required for Graviton4 at 192 rpn), each with CPU-tuned flags (`-mcpu=neoverse-v1` on c7gn, `-mcpu=neoverse-v2` on m8g). c7gn runs 64 ranks/node; m8g runs 192 ranks/node. Performance is normalised to a single `c7gn.16xlarge` node — higher is better.

![OpenRadioss Taurus 10M Graviton3E vs Graviton4](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/OpenRadioss/OpenRadioss-Taurus10M-Graviton3VsGraviton4.png?raw=true)

| Nodes | c7gn (64 c/n) | m8g (192 c/n) |
|------:|---------------:|--------------:|
| 1 | *1.00× (est. 2 × 2N)* | **3.31×** |
| 2 | 2.00× | 6.00× |
| 4 | 3.83× | **10.41×** |
| 8 | 6.65× | 12.75× (1 replica) |

Key takeaways:

- The **1N c7gn point is not measured**: the 1N baseline is estimated as 2 × the 2N time (the same convention as the WRF Arm chart in this repo)
- A single m8g node delivers **3.31×** the performance of a single (estimated) c7gn node — consistent with the 3× core-count ratio (192 vs 64) and the larger L2/L3 caches on Neoverse V2
- At 4 nodes m8g reaches **10.41×** vs **3.83×** for c7gn (both relative to the estimated 1N c7gn baseline)
- **From 2N to 8N, c7gn runs at 83 % of linear scaling (6.65× at 8N, 512 ranks)**
- **m8g 8N continues to improve over m8g 4N** (12.75× vs 10.41×)
- A single m8g node outperforms roughly **3.3 c7gn nodes** for this workload — useful when the node count or the interconnect cost matters

## Key metrics

- **Radioss ELAPSED TIME** (from `engine.log`) — the primary scaling metric; this is Radioss' internal wall-clock measurement inside the time-integration loop, excluding MPI startup and file I/O
- **Engine time** — the total wall time spent in `mpirun ... engine_*` as measured by the launcher, including MPI startup and final I/O
- **Starter time** — the single-node mesh-partitioning phase; grows super-linearly with `NSPMD` (the number of subdomains = MPI ranks the engine will use). For Taurus 10M the starter is negligible at 1–2 nodes, but at 8 nodes × 192 rpn on m8g it takes about four times as long as the engine's `ELAPSED TIME` at `SIM_TIME=0.01`. If you plan many engine runs on the same decomposition, run starter once and re-use the `.rst` files.

## Files

### x86 ([`x86/`](x86/))

| File | Description |
|------|-------------|
| `build_openradioss_x86.sbatch` | Build OpenRadioss with GCC + OpenMPI 4 (AVX-512, Zen 4/5) |
| `openradioss-benchmark.sbatch` | Run Neon 1M (default) or Taurus 10M (`MODEL=taurus10m`) |

### Arm ([`Arm/`](Arm/))

| File | Description |
|------|-------------|
| `build_openradioss_arm.sbatch` | Build OpenRadioss with GCC + OpenMPI 4 or 5 (auto-detects Graviton3E / Graviton4) |
| `openradioss-benchmark.sbatch` | Run Neon 1M or Taurus 10M — pick the build via `OPENRADIOSS_ENV` |

## Contribute your results

The benchmark scripts in this folder call [`dynamodb/record-benchmark.sh`](dynamodb/record-benchmark.sh) after every successful run. The recorder saves the run as a small JSON record (`<record_id>.json`) and adds it to the shared AI-Powered HPC benchmark dataset when you have write access to it. That dataset trains a model that predicts HPC performance on AWS, so every result you share helps. Set `SOURCE=<YourOrg>` to tag your runs, and see [BENCHMARK-RECORDERS.md](../BENCHMARK-RECORDERS.md) for the options and how to send the record in.
