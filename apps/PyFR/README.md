# PyFR

This directory contains scripts for building and benchmarking [PyFR](https://www.pyfr.org/) on AWS. PyFR is an open-source Python framework for high-order computational fluid dynamics on unstructured grids, using the flux reconstruction approach. It generates its compute kernels at run time for the backend it runs on: CUDA on NVIDIA GPUs, OpenMP on CPUs (with [libxsmm](https://github.com/libxsmm/libxsmm) for the matrix multiplications), and others.

The scripts are organised by target:

- [`GPU/`](GPU/): build and benchmark scripts for one node of `p5.48xlarge` (8x H100), `p6-b200.48xlarge` (8x B200) or `g7e.48xlarge` (8x RTX PRO 6000 Blackwell Server Edition), one MPI rank per GPU
- [`x86/`](x86/): build and benchmark scripts for `hpc7a.96xlarge` and `hpc8a.96xlarge`, one or more nodes, MPI over EFA
- [`tgv/`](tgv/): the mesh generators for the Taylor-Green vortex benchmark, and the script that reads PyFR's own timing out of its solution files

## Best practices in brief

From December 2026 runs on AWS of the Taylor-Green vortex benchmark below (PyFR 3.1, order 3, single precision; see [Performance](#performance)). Every result is a throughput relative to a named baseline of the same vendor = 1.00. NVIDIA GPU instances are compared only with each other. AMD CPU instances are compared only with each other.

- **GPU instance type.** Against one `p5.48xlarge` (8x H100) = 1.00 at 128^3 on 8 GPUs, one `p6-b200.48xlarge` (8x B200) ran 1.64 and one `g7e.48xlarge` (8x RTX PRO 6000) 0.49; on the 96 x 96 x 768 weak-scaling box, 1.49 and 0.55.
- **CPU instance type.** Against one `hpc7a.96xlarge` node = 1.00 at 128^3, one `hpc8a.96xlarge` node ran 1.39, and 2 and 4 hpc8a nodes 1.33 and 1.34 of the same number of hpc7a nodes.
- **GPU price/performance.** At On-Demand list prices in US East (Ohio), throughput per dollar on 8 GPUs was 0.72-0.79 (p6-b200) and 0.81-0.92 (g7e) of the p5's = 1.00.
- **CPU price/performance.** At On-Demand list prices in US East (Ohio), hpc8a gave 1.21-1.26 of hpc7a's throughput per dollar = 1.00 at the same node count, on every case but the one-node box (0.98; see the hpc8a note).
- **GPU transport.** Use `mpi-type = cuda-aware` on p5 and p6-b200 (Open MPI 5 `pml cm`, `mtl ofi`, NVLink between the GPUs) and `mpi-type = standard` on g7e (PyFR stages halos through host memory). The benchmark script picks them from the instance type. With them, strong scaling at 128^3 kept 0.93 (p5), 0.97 (p6-b200) and 0.85 (g7e) parallel efficiency at 8 GPUs against 1 GPU of the same type, and weak scaling 0.97, 0.98 and 0.98.
- **Across GPU nodes, p5 and p6-b200.** Use `mpi-type = cuda-aware` with Open MPI's OFI path (`pml cm`, `mtl ofi`, the EFA provider), each rank pinned with `FI_EFA_IFACE` to the EFA cards nearest its GPU (see [Multi-node GPU runs](#multi-node-gpu-runs)). At 128^3 it kept 0.90 (2 p5 nodes), 0.71 (4 p5 nodes) and 0.91 (2 p6-b200 nodes) parallel efficiency against one node of the same type, and 1.00, 0.98 and 1.00 on the weak-scaling boxes. Host-staged halos (`standard`) gave 0.38-0.47 of OFI cuda-aware at 128^3 and 0.80-0.92 on the weak-scaling boxes.
- **Across GPU nodes, g7e.** Use `mpi-type = standard` (host-staged halos) with the same pinned OFI settings. `cuda-aware` runs on g7e do not repeat bit for bit: PyFR 3.1 can post a receive into a device buffer before a kernel still queued on the GPU has read that buffer's previous halo (see [Why cuda-aware does not repeat on g7e](#why-cuda-aware-does-not-repeat-on-g7e)). At 32 ranks on 4 g7e nodes even the host-staged runs did not repeat bit for bit. OFI pinned host-staged kept 0.85 (2 nodes) and 0.70 (4 nodes) parallel efficiency at 128^3 against one g7e node, and 1.00 and 0.96 on the weak-scaling boxes.
- **CPU layout.** On one hpc7a node, run 1 MPI rank x 192 OpenMP threads; across nodes, 96 ranks x 2 threads per node (each rank's two cores inside one L3). These are the script's defaults. On hpc8a, 1 x 192 on one node varied from run to run (on one box the slowest of 3 repeats ran at 0.65 of the fastest) and gave less per node than 96 x 2 across 2 nodes on the box; try `RANKS_PER_NODE=96` there on one node too (not measured here).
- **CPU node count.** At 128^3, 4 nodes kept 0.91 (hpc7a) and 0.88 (hpc8a) of the 1-node throughput per node. The price is per node, so throughput per dollar changes with node count as the efficiency does.
- **Start-up.** PyFR generates and compiles its kernels and times GiMMiK's matrix kernels on first use, so a run's first outputs take much longer than its steady state. Measure rates between two outputs after the first, as `tgv/pyfr_rate.py` does.
- **Start-up on the GPU instances.** In these runs of about 850 steps, setup (until the solver is built) took 0.52 to 0.84 of the whole `pyfr run`.
- **Start-up on the CPU instances.** In these runs of about 850 steps, setup took 0.38 to 0.50 of the whole `pyfr run` on one node (1 rank x 192 threads) and at most 0.08 on 2 and 4 nodes (96 ranks x 2 threads per node).

## The benchmark case

The case is the 3D Taylor-Green vortex of [PyFR-Test-Cases](https://github.com/PyFR/PyFR-Test-Cases/tree/10e42880081b65b4a11736ffccb385a0b50bfe79/3d-taylor-green): compressible Navier-Stokes at Re = 1,600, order 3 hexahedra (64 solution points per element, 5 variables), single precision, the `rk34` scheme with the PI step-size controller. PyFR-Test-Cases carries no licence, so this repository does not copy its files: the benchmark scripts download `taylor-green.ini` from commit `10e42880` and check its sha256 (`edc825b9…`).

The meshes are periodic boxes of linear hexahedra made by [`tgv/gen_box.py`](tgv/gen_box.py):

| Mesh | Elements | Used for |
|---|---:|---|
| 128^3 (`128`) | 2,097,152 | strong scaling |
| 96^3 (`96x96x96`) | 884,736 | weak scaling, 1 GPU or the base of the CPU boxes |
| 96 x 96 x 96k (`96x96x192`, `…x384`, `…x768`) | 884,736 k | weak scaling: the 96^3 flow repeated k times along z |
| 192^3, 256^3 | 7,077,888, 16,777,216 | one large single-node case per GPU type |

`gen_mesh.py 32` writes the published 32^3 mesh byte for byte, and `gen_box.py N N N` equals `gen_mesh.py N`. Each mesh is imported with `pyfr import` and partitioned with METIS (`pyfr partition add -p metis`) once per rank count. The benchmark scripts print each mesh's `mesh-uuid` (PyFR's digest of the imported mesh) next to the value the results below used.

## Build

Both build scripts install a relocatable standalone CPython 3.12 with PyFR 3.1 and its dependencies from a hash-pinned lock, mpi4py 4.1.2 built from source against the node's Open MPI 5 (`/opt/amazon/openmpi5`, from the EFA installer) with hash-pinned `setuptools`, `build` and Cython and no build isolation, and METIS 5.2.1; every source archive is sha256-checked. They need Ubuntu 24.04 or newer; the results below used Ubuntu 24.04 (the AWS Deep Learning AMI, on the GPU nodes) and Ubuntu 26.04 (on the CPU nodes). Run each build on a node of the partition the runs will use, since METIS and libxsmm are compiled for the build host's CPU: each instance family gets its own install under `$BASE_DIR/<family>…/3.1/`.

```bash
# GPU: PyFR 3.1 + NVRTC 13.5 (CUDA kernels are compiled at run time, no nvcc needed)
sbatch -p p5 GPU/build_pyfr_gpu.sbatch
sbatch -p p6-b200 GPU/build_pyfr_gpu.sbatch
sbatch -p g7e GPU/build_pyfr_gpu.sbatch

# CPU: PyFR 3.1 + libxsmm (OpenMP backend)
sbatch -p hpc7a x86/build_pyfr_x86.sbatch
sbatch -p hpc8a x86/build_pyfr_x86.sbatch
```

- **NVRTC 13.** PyFR compiles its CUDA kernels with NVRTC. The build points PyFR at NVRTC 13.5 (the `nvidia-cuda-nvrtc` wheel); the results below used it. NVRTC 13.5 compiles for the B200's sm_100 (PyFR passes the device's compute capability, 10.0, to NVRTC), so B200 needs nothing extra.
- **Node prerequisites (GPU).** An NVIDIA driver with CUDA 13 support (`libcuda.so.1`) and Open MPI 5. The AWS Deep Learning AMI (Ubuntu 24.04) has both. No CloudFormation template in this repository provides a `g7e`, `p5` or `p6-b200` PCS queue: add one to your cluster for the GPU scripts.
- **What is compiled.** The GPU build compiles METIS only. The CPU build compiles METIS and libxsmm.

| Variable | Default | Description |
|---|---|---|
| `BASE_DIR` | `/fsx/pyfr` | Install root, shared by the nodes that run PyFR |
| `COMPILE_CORES` | `nproc` | Parallel compile jobs |
| `OMPI` | `/opt/amazon/openmpi5` | Open MPI 5 prefix (x86: used when there is no `openmpi5` module) |

## Running the benchmark

```bash
# GPU: strong scaling at 128^3 and weak scaling at 96^3 per GPU, on 1, 2, 4 and 8 GPUs of one node (the default CASES)
sbatch -p p5 GPU/pyfr-benchmark.sbatch
sbatch -p g7e GPU/pyfr-benchmark.sbatch
# one large case on all 8 GPUs, one pass
CASES="256:8" PASSES=i0 sbatch -p p5 GPU/pyfr-benchmark.sbatch

# CPU: 128^3 on 1, 2 and 4 nodes, and one 96x96x192 box per node (weak scaling)
CASES="128 96x96x192" sbatch -p hpc7a --nodes=1 x86/pyfr-benchmark.sbatch
CASES="128 96x96x384" sbatch -p hpc7a --nodes=2 x86/pyfr-benchmark.sbatch
CASES="128 96x96x768" sbatch -p hpc7a --nodes=4 x86/pyfr-benchmark.sbatch
```

The PCS template's compute queues allow 3 instances each (`MaxInstanceCount: 3`): raise it to 4 for the 4-node example, as [PCS/README.md](../../PCS/README.md) describes. The x86 script asks for 192 tasks per node, so Slurm cannot place it on the smaller hpc7a sizes that share the template's `hpc7a` queue, and it stops if a node is not of a type in `REQUIRE_TYPES`.

Each run is one plain `pyfr run` of the published ini with its integrate and dtstats plugins on. Only these settings change:

- `[backend] memory-model = large`, needed from 128^3 on one GPU up;
- `[solver-time-integrator] tend` and `[soln-plugin-writer] dt-out`, so that the solver writes at t = 0, TOUT and 2 TOUT, about `INTERVAL_STEPS` steps apart (TOUT is estimated from the element size: a step is about 5.7e-4 x 32 / NX);
- `[soln-plugin-writer] region`, a small box, so that the solution files stay small;
- GPU: `[backend-cuda] device-id = local-rank` and `mpi-type` (below).

| Variable | Default | Description |
|---|---|---|
| `CASES` | GPU: `128:1 128:2 128:4 128:8 96x96x96:1 96x96x192:2 96x96x384:4 96x96x768:8`; x86: `128` | GPU: `<mesh>:<GPUs>`; x86: meshes, each run on all nodes of the job. A mesh is `N` (N^3) or `NXxNYxNZ` |
| `PASSES` | `i0 r1 r2 r3` | Run labels: every case runs once per label, all cases of a label before the next one, and a case that fails its first label is skipped after it |
| `INTERVAL_STEPS` | `400` | Steps between the two timed outputs, roughly |
| `MPI_TYPE` | from the instance family | GPU: `cuda-aware` or `standard` |
| `RANKS_PER_NODE` | `1` on one node, `96` on more | x86: MPI ranks per node; each gets cores / `RANKS_PER_NODE` OpenMP threads |
| `REQUIRE_TYPES` | `hpc7a.96xlarge hpc8a.96xlarge` | x86: instance types the job may run on |
| `MESH_DIR` | `$BASE_DIR/meshes` | Mesh cache, on a file system every node of a job sees |
| `MESH_ONLY` | `0` | GPU: `1` makes the meshes of `CASES` and stops (runs on a CPU node too) |
| `RESULTS_DIR` | `$BASE_DIR/results/<gpu\|x86>-<job id>` | Output directory |
| `RUN_TIMEOUT` | `3600` | Seconds per run |
| `WRITER_REGION` | `box((0, 0, 0), (0.2, 0.2, 0.2))` | Region the writer writes |

### GPU transport

The GPU script reads the instance type from the instance metadata and sets PyFR's `mpi-type`:

- **p5 and p6-b200: `cuda-aware`.** PyFR hands device buffers to Open MPI 5 (`pml cm`, `mtl ofi`, the EFA provider), which moves them between the H100s or B200s over NVLink.
- **g7e: `standard`.** PyFR copies each halo to pinned host memory and exchanges host buffers over shared memory (`pml ob1`, `btl sm`). With `cuda-aware`, PyFR 3.1 posts each receive straight into a device buffer, and it can post the next one while a kernel still queued on the GPU's stream has to read that buffer's previous halo (`CUDAGraph.run` in `pyfr/backends/cuda/types.py`). On g7e, `cuda-aware` runs therefore did not repeat bit for bit, on one node as across nodes; see [Multi-node GPU runs](#multi-node-gpu-runs). The single-node results below used `standard` only on g7e.

The script prints the PML and MTL or BTL that Open MPI selects, and binds each rank (`numactl`) to the NUMA node of its GPU, found from the GPU's PCI bus id as `nvidia-smi` reports it.

## Passing settings

Pass the settings above in the job's environment, as the examples do (`CASES="256:8" sbatch ...`): sbatch passes its environment to the job. With an `--export` list instead (`sbatch --export=ALL,CASES=256:8 ...`, or any other value but `ALL` or `NIL`, `NONE` included), Slurm loads your login environment on the job's first node with `su - <user>`, which opens and closes a systemd-logind session there. On nodes where systemd-logind removes a user's IPC objects once the user's last session has ended (`RemoveIPC=yes`, its default), your files in `/dev/shm` on that node are removed about 10 seconds later ([logind.conf](https://www.freedesktop.org/software/systemd/man/latest/logind.conf.html), `RemoveIPC=` and `UserStopDelaySec=`), including the shared memory that MPI creates for the ranks on the node. So before MPI starts, both benchmark scripts wait while systemd-logind closes such a session (`loginctl show-user <uid> -p State` reads `closing`), at most 30 seconds, and print how long they waited; with no such session they do not wait.

## Metrics

Each solution file PyFR writes holds the solver's `stats`: the integrator's wall time (`wall-time`, counted from the start of the integrator's construction, after the mesh read) and its counts of accepted steps, rejected steps and RHS evaluations (`nfevals`). [`tgv/pyfr_rate.py`](tgv/pyfr_rate.py) takes the difference between the outputs at TOUT and 2 TOUT, so PyFR's start-up (mesh read, kernel generation, GiMMiK kernel selection) is left out of the rate:

- **ms/RHS** = wall time between the outputs / RHS evaluations between them, rejected step attempts included;
- **GDoF/s** = degrees of freedom x RHS evaluations / wall time / 10^9, with 320 degrees of freedom per order-3 hexahedron (64 points x 5 variables).

The README gives these rates only as ratios: each table and chart names its baseline, which is 1.00. The ranks synchronise at every RHS evaluation (halo exchange), so rank 0's wall time, which PyFR records, is the slowest rank's to within one exchange. **Setup** is the integrator's wall time in the t = 0 output: the solver's construction (kernel generation and GiMMiK kernel selection) and the first write. PyFR reads the mesh before the integrator starts this clock, so setup leaves the mesh read out. The scripts also record each run's **whole** wall time around `mpirun`. The first interval (t = 0 to TOUT) still holds one-off costs of kernels compiled on first use, which is why the rate is taken over the second one. The rate includes the cost of the case's own integrate (every 500 steps) and dtstats plugins.

## Performance

All results below are from December 2026 runs on AWS Parallel Computing Service (PCS) clusters. The single-node GPU results and all CPU results are from the scripts in this directory. The p5 nodes, on one node as across nodes, were in their queue's cluster placement group, and the other GPU and CPU nodes in none. The multi-node GPU runs used job scripts of their own (see [Multi-node GPU runs](#multi-node-gpu-runs)). Software on every node: PyFR 3.1, CPython 3.12.16, GiMMiK 3.2.1, NumPy 2.4.6, h5py 3.16.0, mpi4py 4.1.2, METIS 5.2.1.

- **GPU nodes:** one `p5.48xlarge` node per job in Asia Pacific (Sydney), one `p6-b200.48xlarge` node per job in Asia Pacific (Mumbai) and one `g7e.48xlarge` node per job in US East (Ohio), on Spot; Ubuntu 24.04 Deep Learning AMI, NVIDIA driver 595.91, NVRTC 13.5, Open MPI 5.0.9 and libfabric 2.6 (EFA installer 1.50), on one node as across nodes.
- **CPU nodes:** 1, 2 or 4 `hpc7a.96xlarge` or `hpc8a.96xlarge` nodes per job in Europe (Stockholm), On-Demand; Ubuntu 26.04, GCC 15.2, Open MPI 5.0.11 and libfabric 2.7 (EFA installer 1.52), libxsmm `5424ec5e`.

Each setting was run once (i0), and each setting that passed was then run 3 more times (r1-r3) in one job on a different instance from the one that ran i0. Every value below is a throughput (DoF x RHS evaluations / wall time, as `tgv/pyfr_rate.py` computes it) relative to the baseline the table names = 1.00: the mean of r1-r3 over the baseline's mean, with [min, max] the slowest and the fastest repeat over the same baseline mean, and the run count. NVIDIA GPU instances are compared only with NVIDIA GPU instances. AMD CPU instances are compared only with AMD CPU instances. Each chart shows one vendor. `Doc/img/PyFR/generate_charts.py` computes every table from the runs' relative throughputs and stops if a table here differs.

![NVIDIA GPU instances against p5.48xlarge](../../Doc/img/PyFR/pyfr-instance-gpu.png)

![Strong scaling at 128^3 on NVIDIA GPUs](../../Doc/img/PyFR/pyfr-strong-scaling-gpu.png)

![Weak scaling on NVIDIA GPUs](../../Doc/img/PyFR/pyfr-weak-scaling-gpu.png)

![AMD CPU nodes against hpc7a.96xlarge](../../Doc/img/PyFR/pyfr-instance-cpu.png)

![Strong scaling at 128^3 on AMD CPU nodes](../../Doc/img/PyFR/pyfr-strong-scaling-cpu.png)

![Weak scaling on AMD CPU nodes](../../Doc/img/PyFR/pyfr-weak-scaling-cpu.png)

![Across GPU nodes](../../Doc/img/PyFR/pyfr-multinode.png)

### Instance types

The GPU instances, each against one `p5.48xlarge` at the same mesh and GPU count (the rows with 1 GPU compare one GPU of each type):

#### GPU instances, relative to p5.48xlarge (8x H100)

| Mesh | GPUs | p5.48xlarge (8x H100) | p6-b200.48xlarge (8x B200) | g7e.48xlarge (8x RTX PRO 6000) |
|---|---:|---|---|---|
| 128^3 | 1 | 1.00 [1.00, 1.00] (n=3) | 1.57 [1.57, 1.58] (n=3) | 0.54 [0.54, 0.54] (n=3) |
| 96^3 | 1 | 1.00 [1.00, 1.00] (n=3) | 1.48 [1.48, 1.48] (n=3) | 0.55 [0.55, 0.55] (n=3) |
| 128^3 | 8 | 1.00 [1.00, 1.00] (n=3) | 1.64 [1.63, 1.64] (n=3) | 0.49 [0.49, 0.49] (n=3) |
| 96x96x768 | 8 | 1.00 [1.00, 1.00] (n=3) | 1.49 [1.49, 1.49] (n=3) | 0.55 [0.55, 0.56] (n=3) |
| 256^3 | 8 | 1.00 [1.00, 1.00] (n=3) | 1.60 [1.60, 1.60] (n=3) | not run |

The CPU instances, each against `hpc7a.96xlarge` at the same mesh and node count:

#### CPU instances, relative to hpc7a.96xlarge

| Mesh | Nodes | Layout (ranks x threads per node) | hpc7a.96xlarge | hpc8a.96xlarge |
|---|---:|---|---|---|
| 128^3 | 1 | 1 x 192 | 1.00 [0.99, 1.01] (n=3) | 1.39 [1.38, 1.39] (n=3) |
| 128^3 | 2 | 96 x 2 | 1.00 [1.00, 1.01] (n=3) | 1.33 [1.33, 1.33] (n=3) |
| 128^3 | 4 | 96 x 2 | 1.00 [1.00, 1.00] (n=3) | 1.34 [1.34, 1.34] (n=3) |
| 96x96x192 | 1 | 1 x 192 | 1.00 [1.00, 1.00] (n=3) | 1.08 [0.88, 1.37] (n=3) |
| 96x96x384 | 2 | 96 x 2 | 1.00 [1.00, 1.00] (n=3) | 1.37 [1.37, 1.38] (n=3) |
| 96x96x768 | 4 | 96 x 2 | 1.00 [1.00, 1.00] (n=3) | 1.37 [1.37, 1.37] (n=3) |

Price/performance is throughput per dollar at the **On-Demand list price in US East (Ohio)** for every type, whatever region a run used (AWS Price List, read 2026-12-15; p6-b200 2026-12-16). Each type is relative to the baseline of its vendor at the same mesh and count.

#### Price/performance, GPU instances, relative to p5.48xlarge

| Mesh | GPUs | p5.48xlarge (8x H100) | p6-b200.48xlarge (8x B200) | g7e.48xlarge (8x RTX PRO 6000) |
|---|---:|---:|---:|---:|
| 128^3 | 8 | 1.00 | 0.79 | 0.81 |
| 96x96x768 | 8 | 1.00 | 0.72 | 0.92 |
| 256^3 | 8 | 1.00 | 0.77 | not run |

#### Price/performance, CPU instances, relative to hpc7a.96xlarge

| Mesh | Nodes | hpc7a.96xlarge | hpc8a.96xlarge |
|---|---:|---:|---:|
| 128^3 | 1 | 1.00 | 1.26 |
| 128^3 | 2 | 1.00 | 1.21 |
| 128^3 | 4 | 1.00 | 1.22 |
| 96x96x192 | 1 | 1.00 | 0.98 |
| 96x96x384 | 2 | 1.00 | 1.25 |
| 96x96x768 | 4 | 1.00 | 1.25 |

### Scaling

Each type is against its own 1 GPU or 1 node. Efficiency is the ratio over the number of GPUs or nodes.

- **GPU types:** strong scaling at 128^3 against 128^3 on 1 GPU; weak scaling with the 96 x 96 x 96k boxes, which keep one 96^3 block per GPU, against 96^3 on 1 GPU. The large mesh on 8 GPUs is against 128^3 on 8 GPUs of the same type.
- **CPU types:** strong scaling at 128^3 against 128^3 on 1 node; weak scaling with two 96^3 blocks per node, against 96 x 96 x 192 on 1 node. The 1-node runs use 1 rank x 192 threads and the 2- and 4-node runs 96 ranks x 2 threads per node, so their efficiencies compare two layouts.

#### Scaling on p5.48xlarge (8x H100)

| Mesh | GPUs | Baseline (= 1.00) | Throughput relative to the baseline, mean [min, max] (n) | Efficiency |
|---|---:|---|---|---:|
| 128^3 | 1 | 128^3 on 1 GPU | 1.00 [1.00, 1.00] (n=3) | 1.00 |
| 128^3 | 2 | 128^3 on 1 GPU | 1.93 [1.93, 1.93] (n=3) | 0.96 |
| 128^3 | 4 | 128^3 on 1 GPU | 3.74 [3.74, 3.74] (n=3) | 0.93 |
| 128^3 | 8 | 128^3 on 1 GPU | 7.46 [7.44, 7.47] (n=3) | 0.93 |
| 96^3 | 1 | 96^3 on 1 GPU | 1.00 [1.00, 1.00] (n=3) | 1.00 |
| 96x96x192 | 2 | 96^3 on 1 GPU | 1.99 [1.99, 1.99] (n=3) | 1.00 |
| 96x96x384 | 4 | 96^3 on 1 GPU | 3.90 [3.90, 3.90] (n=3) | 0.98 |
| 96x96x768 | 8 | 96^3 on 1 GPU | 7.79 [7.78, 7.79] (n=3) | 0.97 |
| 256^3 | 8 | 128^3 on 8 GPUs | 1.02 [1.02, 1.03] (n=3) |  |

#### Scaling on p6-b200.48xlarge (8x B200)

| Mesh | GPUs | Baseline (= 1.00) | Throughput relative to the baseline, mean [min, max] (n) | Efficiency |
|---|---:|---|---|---:|
| 128^3 | 1 | 128^3 on 1 GPU | 1.00 [1.00, 1.00] (n=3) | 1.00 |
| 128^3 | 2 | 128^3 on 1 GPU | 1.93 [1.92, 1.93] (n=3) | 0.96 |
| 128^3 | 4 | 128^3 on 1 GPU | 3.80 [3.79, 3.82] (n=3) | 0.95 |
| 128^3 | 8 | 128^3 on 1 GPU | 7.76 [7.75, 7.78] (n=3) | 0.97 |
| 96^3 | 1 | 96^3 on 1 GPU | 1.00 [1.00, 1.00] (n=3) | 1.00 |
| 96x96x192 | 2 | 96^3 on 1 GPU | 1.96 [1.95, 1.96] (n=3) | 0.98 |
| 96x96x384 | 4 | 96^3 on 1 GPU | 3.91 [3.90, 3.92] (n=3) | 0.98 |
| 96x96x768 | 8 | 96^3 on 1 GPU | 7.83 [7.81, 7.83] (n=3) | 0.98 |
| 256^3 | 8 | 128^3 on 8 GPUs | 1.00 [1.00, 1.00] (n=3) |  |

#### Scaling on g7e.48xlarge (8x RTX PRO 6000)

| Mesh | GPUs | Baseline (= 1.00) | Throughput relative to the baseline, mean [min, max] (n) | Efficiency |
|---|---:|---|---|---:|
| 128^3 | 1 | 128^3 on 1 GPU | 1.00 [1.00, 1.00] (n=3) | 1.00 |
| 128^3 | 2 | 128^3 on 1 GPU | 1.95 [1.95, 1.96] (n=3) | 0.98 |
| 128^3 | 4 | 128^3 on 1 GPU | 3.77 [3.76, 3.79] (n=3) | 0.94 |
| 128^3 | 8 | 128^3 on 1 GPU | 6.79 [6.76, 6.81] (n=3) | 0.85 |
| 96^3 | 1 | 96^3 on 1 GPU | 1.00 [1.00, 1.00] (n=3) | 1.00 |
| 96x96x192 | 2 | 96^3 on 1 GPU | 1.97 [1.97, 1.97] (n=3) | 0.99 |
| 96x96x384 | 4 | 96^3 on 1 GPU | 3.94 [3.94, 3.94] (n=3) | 0.98 |
| 96x96x768 | 8 | 96^3 on 1 GPU | 7.85 [7.83, 7.87] (n=3) | 0.98 |
| 192^3 | 8 | 128^3 on 8 GPUs | 0.99 [0.98, 0.99] (n=3) |  |

#### Scaling on hpc7a.96xlarge

| Mesh | Nodes | Layout (ranks x threads per node) | Baseline (= 1.00) | Throughput relative to the baseline, mean [min, max] (n) | Efficiency |
|---|---:|---|---|---|---:|
| 128^3 | 1 | 1 x 192 | 128^3 on 1 node | 1.00 [0.99, 1.01] (n=3) | 1.00 |
| 128^3 | 2 | 96 x 2 | 128^3 on 1 node | 1.75 [1.74, 1.76] (n=3) | 0.87 |
| 128^3 | 4 | 96 x 2 | 128^3 on 1 node | 3.62 [3.61, 3.63] (n=3) | 0.91 |
| 96x96x192 | 1 | 1 x 192 | 96x96x192 on 1 node | 1.00 [1.00, 1.00] (n=3) | 1.00 |
| 96x96x384 | 2 | 96 x 2 | 96x96x192 on 1 node | 1.86 [1.86, 1.86] (n=3) | 0.93 |
| 96x96x768 | 4 | 96 x 2 | 96x96x192 on 1 node | 3.74 [3.74, 3.74] (n=3) | 0.94 |

#### Scaling on hpc8a.96xlarge

| Mesh | Nodes | Layout (ranks x threads per node) | Baseline (= 1.00) | Throughput relative to the baseline, mean [min, max] (n) | Efficiency |
|---|---:|---|---|---|---:|
| 128^3 | 1 | 1 x 192 | 128^3 on 1 node | 1.00 [1.00, 1.00] (n=3) | 1.00 |
| 128^3 | 2 | 96 x 2 | 128^3 on 1 node | 1.68 [1.67, 1.68] (n=3) | 0.84 |
| 128^3 | 4 | 96 x 2 | 128^3 on 1 node | 3.51 [3.50, 3.52] (n=3) | 0.88 |
| 96x96x192 | 1 | 1 x 192 | 96x96x192 on 1 node | 1.00 [0.82, 1.27] (n=3) | 1.00 |
| 96x96x384 | 2 | 96 x 2 | 96x96x192 on 1 node | 2.37 [2.37, 2.37] (n=3) | 1.19 |
| 96x96x768 | 4 | 96 x 2 | 96x96x192 on 1 node | 4.74 [4.74, 4.75] (n=3) | 1.19 |

### Multi-node GPU runs

These runs used job scripts of their own, not `GPU/pyfr-benchmark.sbatch`, which runs on one node. Everything else is as above: the same PyFR 3.1 build (`GPU/build_pyfr_gpu.sbatch`), the published ini with the same edits and plugins, meshes from `tgv/gen_box.py` partitioned with METIS for the rank count, and the rate from `tgv/pyfr_rate.py`. 128^3 is the same mesh at every node count (strong scaling); the weak-scaling boxes keep one 96^3 block per GPU (96 x 96 x 1536 on 2 nodes, 96 x 96 x 3072 on 4). The 96 x 96 x 1536 box has the published `mesh-uuid` (`f8ccda5d…`); 96 x 96 x 3072 has none to check against, and every run on it read the same mesh (`095ce8d3…`).

- **Ranks.** `mpirun -np <8 x nodes> --map-by ppr:8:node --bind-to none`, local rank r on GPU r (`device-id = local-rank`), each rank bound with `numactl --cpunodebind --membind` to its GPU's NUMA node.
- **EFA cards per GPU.** From the PCIe tree of each node, counting only devices of the `efa` driver: 4 cards of its own per GPU on p5, 2 cards per pair of GPUs on p6-b200 (which also shows 2 InfiniBand devices that are not EFA), 1 card per pair of GPUs on g7e. "Pinned" means each rank uses only its GPU's cards.
- **OFI pinned** (the Deep Learning AMI's Open MPI 5.0.9 and libfabric 2.6, EFA installer 1.50): `--mca pml cm --mca mtl ofi --mca mtl_ofi_provider_include efa --mca btl ^tcp`, `FI_PROVIDER=efa`, `FI_EFA_USE_DEVICE_RDMA=1`, `FI_HMEM_CUDA_USE_GDRCOPY=1` and `FI_EFA_IFACE` = the GPU's cards, comma-separated.
- **Which cards carried data.** Per-card EFA byte counters, read before and after each run, show pinned OFI putting each rank's halo traffic on one card.
- **Runs.** i0 and then r1-r3 of every arm and case, in one allocation per node count (the single-node results ran r1-r3 on a different instance from i0). Every run ended with return code 0.
- **Check.** One run per arm with fixed kernels (`gimmik-nkerns = cublas-nkerns = 1`) at 128^3, and on p5 and p6-b200 also on the weak box, compared with the OFI host-staged run: step counts, every integrate-plugin row and every value of the written region. The host-staged reference was run twice. On 2 p5 nodes, every arm was also bitwise equal to the reference at 128^3 out to t = 1.0.

Each region's runs, with the placement and the network topology (`describe-instance-topology`) the runs recorded for every node:

- **p5.48xlarge**, Asia Pacific (Sydney), Spot, in the queue's cluster placement group. 2 nodes: the timed pair shares 2 of 3 network-node layers, the pair of the t = 1.0 check all 3. 4 nodes: all 4 share the first two layers and sit under 3 different third-layer nodes.
- **p6-b200.48xlarge**, Asia Pacific (Mumbai), Spot, no placement group. 2 nodes: the pair shares 2 of 4 layers.
- **g7e.48xlarge**, US East (Ohio), Spot, no placement group. 2 nodes: the pair shares all 3 layers. 4 nodes: three nodes share all 3 layers, the fourth only the first.

Each node count ran on one set of nodes. The single-node run of the same type on 8 GPUs is 1.00 in every table (cuda-aware over NVLink on p5 and p6-b200, host-staged on g7e); efficiency is given only for the arms with that run's `mpi-type`, since a ratio between two `mpi-type`s measures the transport as well as the scaling. The column against OFI host-staged compares the arms at the same node count.

#### Across nodes on p5.48xlarge (8x H100)

| Mesh | Nodes (GPUs) | Arm | Throughput vs 1 node, mean [min, max] (n) | Efficiency | vs OFI host-staged, same nodes | Pinned-kernel check |
|---|---:|---|---|---:|---:|---|
| 128^3 | 1 (8) | single node, cuda-aware over NVLink | 1.00 [1.00, 1.00] (n=3) | 1.00 |  |  |
| 128^3 | 2 (16) | OFI pinned, cuda-aware | 1.79 [1.79, 1.80] (n=3) | 0.90 | 2.63 | bitwise equal to the reference |
| 128^3 | 2 (16) | OFI pinned, standard (host-staged) | 0.68 [0.68, 0.68] (n=3) |  | 1.00 | reference; repeat bitwise equal |
| 128^3 | 4 (32) | OFI pinned, cuda-aware | 2.83 [2.77, 2.93] (n=3) | 0.71 | 2.51 | bitwise equal to the reference |
| 128^3 | 4 (32) | OFI pinned, standard (host-staged) | 1.13 [1.13, 1.13] (n=3) |  | 1.00 | reference; repeat bitwise equal |
| 96x96x768 | 1 (8) | single node, cuda-aware over NVLink | 1.00 [1.00, 1.00] (n=3) | 1.00 |  |  |
| 96x96x1536 | 2 (16) | OFI pinned, cuda-aware | 2.00 [1.99, 2.01] (n=3) | 1.00 | 1.20 | bitwise equal to the reference |
| 96x96x1536 | 2 (16) | OFI pinned, standard (host-staged) | 1.67 [1.66, 1.67] (n=3) |  | 1.00 | reference; repeat bitwise equal |
| 96x96x3072 | 4 (32) | OFI pinned, cuda-aware | 3.94 [3.91, 3.98] (n=3) | 0.98 | 1.25 | bitwise equal to the reference |
| 96x96x3072 | 4 (32) | OFI pinned, standard (host-staged) | 3.15 [3.13, 3.18] (n=3) |  | 1.00 | reference; repeat bitwise equal |

#### Across nodes on p6-b200.48xlarge (8x B200)

| Mesh | Nodes (GPUs) | Arm | Throughput vs 1 node, mean [min, max] (n) | Efficiency | vs OFI host-staged, same nodes | Pinned-kernel check |
|---|---:|---|---|---:|---:|---|
| 128^3 | 1 (8) | single node, cuda-aware over NVLink | 1.00 [1.00, 1.00] (n=3) | 1.00 |  |  |
| 128^3 | 2 (16) | OFI pinned, cuda-aware | 1.83 [1.82, 1.83] (n=3) | 0.91 | 2.13 | bitwise equal to the reference |
| 128^3 | 2 (16) | OFI pinned, standard (host-staged) | 0.86 [0.86, 0.86] (n=3) |  | 1.00 | reference; repeat bitwise equal |
| 96x96x768 | 1 (8) | single node, cuda-aware over NVLink | 1.00 [1.00, 1.00] (n=3) | 1.00 |  |  |
| 96x96x1536 | 2 (16) | OFI pinned, cuda-aware | 1.99 [1.99, 2.00] (n=3) | 1.00 | 1.08 | bitwise equal to the reference |
| 96x96x1536 | 2 (16) | OFI pinned, standard (host-staged) | 1.85 [1.84, 1.85] (n=3) |  | 1.00 | reference; repeat bitwise equal |

#### Across nodes on g7e.48xlarge (8x RTX PRO 6000)

| Mesh | Nodes (GPUs) | Arm | Throughput vs 1 node, mean [min, max] (n) | Efficiency | vs OFI host-staged, same nodes | Pinned-kernel check |
|---|---:|---|---|---:|---:|---|
| 128^3 | 1 (8) | single node, standard (host-staged) | 1.00 [1.00, 1.00] (n=3) | 1.00 |  |  |
| 128^3 | 2 (16) | OFI pinned, standard (host-staged) | 1.70 [1.69, 1.70] (n=3) | 0.85 | 1.00 | reference; repeat bitwise equal |
| 128^3 | 2 (16) | OFI pinned, cuda-aware | 0.52 [0.52, 0.52] (n=3) |  | 0.31 | differs from the reference and between its 2 runs |
| 128^3 | 4 (32) | OFI pinned, standard (host-staged) | 2.79 [2.58, 2.94] (n=3) | 0.70 | 1.00 | not repeatable: no 2 of 4 runs bitwise equal |
| 128^3 | 4 (32) | OFI pinned, cuda-aware | 1.03 [1.02, 1.04] (n=3) |  | 0.37 | differs from the first host-staged run (1 run) |
| 96x96x768 | 1 (8) | single node, standard (host-staged) | 1.00 [1.00, 1.00] (n=3) | 1.00 |  |  |
| 96x96x1536 | 2 (16) | OFI pinned, standard (host-staged) | 2.00 [2.00, 2.01] (n=3) | 1.00 | 1.00 | checked at 128^3 only |
| 96x96x1536 | 2 (16) | OFI pinned, cuda-aware | 1.16 [1.16, 1.17] (n=3) |  | 0.58 | checked at 128^3 only |
| 96x96x3072 | 4 (32) | OFI pinned, standard (host-staged) | 3.84 [3.50, 4.01] (n=3) | 0.96 | 1.00 | checked at 128^3 only |
| 96x96x3072 | 4 (32) | OFI pinned, cuda-aware | 2.29 [2.24, 2.37] (n=3) |  | 0.60 | checked at 128^3 only |

On 4 g7e nodes, the third repeat at 128^3 was slower in every arm at once, which widens their ranges; the cause was not found. On g7e the weak box was not checked with fixed kernels: the 128^3 check covers its arms.

### Why cuda-aware does not repeat on g7e

With `mpi-type = cuda-aware`, PyFR 3.1 receives each halo straight into a device array. `CUDAGraph.run` (`pyfr/backends/cuda/types.py`) launches a graph and then at once posts that graph's MPI receives, without waiting for graphs still queued on the stream. The flux kernel at the MPI interfaces reads the scalar receive buffer in the third graph of each right-hand-side evaluation, and the first graph of the next evaluation posts a new receive into the same buffer. If that third graph is still queued, a neighbour that is ahead can overwrite the buffer before the kernel has read it.

Diagnostic runs on one g7e node, 8 ranks, no network, with the same fixed-kernel check:

- without a change to PyFR, OFI cuda-aware was bitwise equal to the OFI host-staged reference in 0 of 2 runs;
- with a wrapper that waits for the stream to drain before each graph is launched, OFI cuda-aware and OFI host-staged were each bitwise equal in 2 of 2 runs, with the transport path unchanged;
- over OFI, GPU-buffer transfers between two GPUs passed OSU's data validation (`-c`) at every size tested: every size on the same PCIe switch; on different switches every size for latency and up to 2 MB for bandwidth (larger sizes hit the job's time limit); on different NUMA nodes up to 128 KB for bandwidth (the rest was not run). So the transport delivered correct data;
- every run that differed did so within its first 9 steps, when PyFR builds its graphs and kernels on first use.

That wrapper was a diagnostic, was not timed, and is not part of the method. It did not help at 16 or 32 ranks on one node (2 or 4 ranks per GPU), where OFI host-staged and cuda-aware runs alike differed from run to run, as at 32 ranks on 4 nodes; that second cause was not found. On p5 and p6-b200 every cuda-aware run here was bitwise equal to the host-staged reference; why the race shows on g7e and not there was not tested.

### Notes

- **Mesh identity.** Every run's mesh has the `mesh-uuid` the scripts list. On the p5's AMD EPYC 7R13 host, `pyfr import` of the same `.msh` file gave a different `mesh-uuid` for the 32^3 test mesh than on Intel and on hpc7a/hpc8a hosts; the p5 meshes were therefore imported and partitioned on an Intel build node of the same cluster with `MESH_ONLY=1`, and the GPU job read them from there. The p6-b200 jobs made their meshes on their own Intel host, and every `mesh-uuid` matched. The `.msh` sha256 values are the same on every host.
- **hpc8a on one node.** With 1 rank x 192 threads, one hpc8a node (8 NUMA domains) varied from run to run: on the 96 x 96 x 192 box the slowest of the 3 repeats ran at 0.65 of the fastest, and at 128^3 the initial pass ran at 0.81 of the repeats' mean. That is why the weak-scaling efficiencies of the 96 x 2 multi-node runs are above 1. The layout was chosen on hpc7a (2 NUMA domains), where it is the fastest on one node and steady; on hpc8a, try 96 x 2 (`RANKS_PER_NODE=96`) on one node as well; it was not measured here, and the cause of the variation was not investigated.
- **Plugins are on.** The rate includes the cost of the case's integrate plugin (every 500 steps) and dtstats plugin, as in a production run of the case.
- **Region.** The CPU runs used Europe (Stockholm). Price/performance still uses the Ohio list prices.

## Files

### GPU ([`GPU/`](GPU/))

- `build_pyfr_gpu.sbatch`: PyFR 3.1 CUDA environment for the instance family it runs on
- `pyfr-benchmark.sbatch`: meshes, transport selection and the timed runs on one node (the multi-node runs used their own scripts; their settings are under [Multi-node GPU runs](#multi-node-gpu-runs))

### x86 ([`x86/`](x86/))

- `build_pyfr_x86.sbatch`: PyFR 3.1 OpenMP environment with libxsmm for the instance family it runs on
- `pyfr-benchmark.sbatch`: meshes, node checks and the timed runs on one or more nodes

### Case tools ([`tgv/`](tgv/))

- `gen_mesh.py`, `gen_box.py`: periodic Taylor-Green meshes in Gmsh 2.2 format
- `pyfr_rate.py`: the steady-state rate between two PyFR solution files

### Charts ([`Doc/img/PyFR/`](../../Doc/img/PyFR/))

Regenerate the charts with `python3 generate_charts.py` in `Doc/img/PyFR/`. The script holds each run's throughput relative to one fixed reference run per vendor (not published, and cancelled out of every ratio), computes every ratio of the tables and charts from them, and stops if a table in this README differs; `python3 generate_charts.py --tables` prints the tables.

## Contribute your results

`apps/PyFR` does not ship a benchmark recorder yet (see [apps/BENCHMARK-RECORDERS.md](../BENCHMARK-RECORDERS.md)), so its runs are not saved as dataset records. Each run's `rate.json` and the job's `node.txt` hold what such a record would need.
