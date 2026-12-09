# GROMACS Arm scaling sweep — runbook

This document is the operational checklist for the Arm (Graviton) scaling sweep:

> Submit (1N, 2N, 4N) × {benchMEM, benchPEP-h} × 2 replicates on hpc7g and
> m8g (24 jobs); pull means from DynamoDB; update
> `Doc/img/Gromacs/generate_charts.py` Arm section with real data; produce
> `Gromacs-<Workload>-Graviton3VsGraviton4.png`; embed in the Performance
> section of the README.

The sweep is the data feed for the Arm chart in
[`Doc/img/Gromacs/generate_charts.py`](../../../Doc/img/Gromacs/) (the
`data_available_arm` gate flips to `True` once the per-replicate lists are
populated) and the embedded PNGs in [`apps/Gromacs/README.md`](../README.md).

It is **not** runnable from a developer laptop — it must run on the head
node of the Arm cluster. The artefacts in this directory are intended
to be `git pull`'d on the cluster head node and invoked there.

## Status

**Ran in May and June 2026**; its benchPEP-h chart is in
[`apps/Gromacs/README.md`](../README.md). To run it again, the operator runs
`scaling_sweep_manifest.sh` on the head node, waits for the 24 jobs to
complete, runs `../dynamodb/scan_sweep.sh` to confirm DynamoDB landed
every record, then enters each cell's relative value and run count in
`Doc/img/Gromacs/generate_charts.py` (see the hand-off below).

## Prerequisites

Tick each box **before** running the manifest. Submitting the full sweep
with any of these red burns hpc7g/m8g hours and / or produces records the
chart pipeline can't consume.

| # | Check | How to verify |
|---|---|---|
| 1 | Arm build artefacts exist on FSx for both Graviton3E (OMPI 5) and Graviton4 (OMPI 5) | `ls /fsx/gromacs/aarch64-graviton3-ompi5/v2024.4/{tmpi,ompi}/bin/gmx*` and `ls /fsx/gromacs/aarch64-graviton4-ompi5/v2024.4/{tmpi,ompi}/bin/gmx*` each return two binaries; `/fsx/gromacs/aarch64-graviton3-ompi5/v2024.4/tmpi/bin/gmx --version \| grep ARM_SVE` matches; same for the Graviton4 prefix |
| 2 | Arm benchmark smoke runs produced `Performance:` lines on **both** partitions | A 1-node `MODEL=RNAse` submission of `gromacs-benchmark.sbatch` on hpc7g and a 1-node `MODEL=benchMEM` submission on m8g (`--ntasks-per-node=192`) each leave a non-zero `ns/day:` in their slurm log; a 4N benchPEP-h submission on m8g at 192 ranks/node confirms OpenMPI 5 endpoint scaling |
| 3 | `Gromacs_Benchmarks` table is `ACTIVE` in `us-east-1` (the table the x86 sweep uses) | `aws dynamodb describe-table --table-name Gromacs_Benchmarks --region us-east-1 --query 'Table.TableStatus' --output text` returns `ACTIVE` |
| 4 | `dynamodb:PutItem` on `Gromacs_Benchmarks` is attached to the **Arm cluster** compute role | `salloc -p hpc7g -N1 -t 5:00 bash -lc 'aws dynamodb put-item --table-name Gromacs_Benchmarks --region us-east-1 --item ''{"job_id":{"S":"smoke-arm"},"config":{"S":"0N-0rpn-test"}}'''` succeeds, then a follow-up `delete-item` cleans up. **The Arm cluster's compute role needs the same scoped policy as the x86 cluster's.** |
| 5 | Cluster copy of the launcher exists with the DynamoDB call site **uncommented** | `grep -c '^aws dynamodb put-item' /fsx/gromacs/scripts/Arm/gromacs-benchmark.sbatch` is at least 1 (the public-repo copy is `0`) — see [`apps/Gromacs/dynamodb/README.md`](../dynamodb/README.md) for the deploy-time uncomment recipe |

If you can tick (1) but not (2), do the smoke runs as specified in the prerequisites
before launching the sweep. If you can't tick (4), attach the inline
policy from [`apps/Gromacs/dynamodb/README.md`](../dynamodb/README.md) to
the Arm compute role and re-test. The 24-job sweep is meant to run with
steps 1-5 all green.

## Sweep contents (24 jobs)

| Partition | Node count | Ranks/node | Model | Replicates | Sub-total |
|-----------|-----------:|-----------:|-------|-----------:|----------:|
| hpc7g | 1 | 64 | benchMEM | 2 | 2 |
| hpc7g | 1 | 64 | benchPEP-h | 2 | 2 |
| hpc7g | 2 | 64 | benchMEM | 2 | 2 |
| hpc7g | 2 | 64 | benchPEP-h | 2 | 2 |
| hpc7g | 4 | 64 | benchMEM | 2 | 2 |
| hpc7g | 4 | 64 | benchPEP-h | 2 | 2 |
| m8g | 1 | 192 | benchMEM | 2 | 2 |
| m8g | 1 | 192 | benchPEP-h | 2 | 2 |
| m8g | 2 | 192 | benchMEM | 2 | 2 |
| m8g | 2 | 192 | benchPEP-h | 2 | 2 |
| m8g | 4 | 192 | benchMEM | 2 | 2 |
| m8g | 4 | 192 | benchPEP-h | 2 | 2 |
| **Total** | | | | | **24** |

The manifest runs 2 replicates per cell by default: 2 replicates × 6 cells
× 2 partitions = 24 jobs. If a cell's replicates spread by more than about
3 %, run a third replicate of that cell. Set `REPLICATES=3`
when invoking the manifest if you'd rather collect 36 jobs up front for
tighter error bars; the chart pipeline consumes either shape.

Both partitions are single-socket: hpc7g has 64 vCPUs (Graviton3E,
Neoverse V1) and m8g has 192 vCPUs (Graviton4, Neoverse V2). The
manifest sets `--ntasks-per-node` per partition so the m8g jobs land at
192 ranks/node — the launcher's default of 64 is correct for hpc7g but
would massively under-utilise m8g.

## Run the sweep

On the Arm cluster head node:

```bash
# 1. Sanity-check the prerequisites table above.

# 2. Submit the sweep (interactive — prompts for confirmation).
cd /fsx/gromacs/scripts/Arm     # or wherever you've git-pull'd the repo
./scaling_sweep_manifest.sh

# 3. Wait for the queue to drain. m8g 4N benchPEP-h is the longest
#    single job.
watch -n 30 'squeue -u $USER'
```

The manifest emits one `submitted <name> -> jobid <id>` line per job and
then exits. Slurm logs land under
`/fsx/gromacs/logs/gromacs_bench_arm_<jobid>.{out,err}` per the launcher's
SBATCH headers.

## Confirm DynamoDB has every record

After the queue drains:

```bash
# Total record count for today's sweep
aws dynamodb scan \
    --table-name Gromacs_Benchmarks \
    --region us-east-1 \
    --filter-expression '#ts >= :since' \
    --expression-attribute-names '{"#ts":"timestamp"}' \
    --expression-attribute-values "{\":since\":{\"S\":\"$(date -u +%Y-%m-%d)\"}}" \
    --select COUNT --output text --query 'Count'
# Expected: 24 (or 36 if REPLICATES=3)
```

For the structured per-cell view (one line per `(instance, nodes, model)`
cell with replicates and mean):

```bash
cd apps/Gromacs/dynamodb
./scan_sweep.sh                       # latest 24 hours
./scan_sweep.sh --since 2026-06-15    # explicit start date
./scan_sweep.sh --raw                 # full JSON of all matching items
```

`scan_sweep.sh` is architecture-agnostic — it groups rows by
`instance_type`, so the output for an Arm sweep will include both
`hpc7g.16xlarge` and `m8g.48xlarge` rows alongside any x86 sweep's hpc8a /
hpc7a rows still in the table. Filter on `--since` to scope to the
window the Arm sweep actually ran.

Sample output shape (illustrative — not measured GROMACS performance on
hpc7g/m8g):

```
instance             nodes         model        ns_per_day_replicates    mean_ns_per_day
hpc7g.16xlarge           1     benchMEM     [ 92.300,  92.612]                  92.456
hpc7g.16xlarge           1   benchPEP-h     [  1.420,   1.428]                   1.424
hpc7g.16xlarge           2     benchMEM     [175.700, 176.110]                 175.905
hpc7g.16xlarge           2   benchPEP-h     [  2.715,   2.718]                   2.717
hpc7g.16xlarge           4     benchMEM     [320.500, 321.220]                 320.860
hpc7g.16xlarge           4   benchPEP-h     [  4.910,   4.927]                   4.919
m8g.48xlarge             1     benchMEM     [240.500, 241.220]                 240.860
m8g.48xlarge             1   benchPEP-h     [  3.520,   3.535]                   3.528
m8g.48xlarge             2     benchMEM     [462.700, 463.140]                 462.920
m8g.48xlarge             2   benchPEP-h     [  6.810,   6.825]                   6.818
m8g.48xlarge             4     benchMEM     [855.700, 857.220]                 856.460
m8g.48xlarge             4   benchPEP-h     [ 12.510,  12.580]                  12.545
```

## Hand-off to the chart pipeline

[`Doc/img/Gromacs/generate_charts.py`](../../../Doc/img/Gromacs/generate_charts.py)
embeds relative values and run counts only. From the
`ns_per_day_replicates` lists of `scan_sweep.sh`, take each cell's median
ns/day (for a cell measured with several layouts, the fastest layout's),
divide it by the median of one Graviton3E node of the same workload, and
enter the result with the cell's run count in `ARM_DATA`, one entry per
workload (`ARM_SUBTITLES` holds each chart's subtitle):

```python
ARM_DATA = {
    "benchPEP-h": {
        "c7gn.16xlarge": {1: (1.00000, <runs>), 2: (<relative rate>, <runs>), 4: (...)},
        "m8g.48xlarge": {1: (...), 2: (...), 4: (...)},
    },
}
```

Then run `python3 generate_charts.py` in `Doc/img/Gromacs/`. It writes
`Gromacs-<workload>-Graviton3VsGraviton4.png` for each workload in
`ARM_DATA`. Check the chart's notes (run counts, layouts) against the
sweep, and embed a new workload's PNG in the Arm section of
[`apps/Gromacs/README.md`](../README.md).

`git add Doc/img/Gromacs/Gromacs-*-Graviton3VsGraviton4.png Doc/img/Gromacs/generate_charts.py`
and commit.

## Why this isn't auto-submitted

Same three reasons as for the x86 sweep, ported to the Arm cluster:

1. **Cost** — 24 hpc7g/m8g jobs at 1-4 nodes consume real cluster hours,
   billed to the AWS account that runs the cluster. The manifest asks the
   operator to confirm before it submits them.
2. **Determinism** — running the sweep before prerequisites 1, 2 and 5 are
   green produces records the chart pipeline can't consume (e.g.
   m8g jobs running at 64 ranks/node instead of 192). The prerequisite
   checklist above exists to prevent that.
3. **DynamoDB blast radius** — the `Gromacs_Benchmarks` table can hold the
   records of other users and other sweeps (the x86 sweep's among them);
   ad-hoc auto-runs would clutter it with mis-tagged records. The scan
   helper's `--since` option scopes a scan to one sweep's window without
   filtering on opaque job-id lists.

When the prerequisites are green and the operator wants to run the
sweep, there's nothing surprising — `scaling_sweep_manifest.sh` is a
one-line invocation that prompts before submitting and emits a job table
the operator can hand to `squeue` / `scan_sweep.sh` to follow up.
