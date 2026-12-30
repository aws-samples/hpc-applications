# LAMMPS — DynamoDB result store (optional)

This directory contains the optional helper that records every successful LAMMPS benchmark run to a centralised DynamoDB table. It is **not** required to build or run LAMMPS — the recorder call site is **commented out by default** in the benchmark scripts under [`x86/`](../x86/) and [`Arm/`](../Arm/), so customers who only want to run LAMMPS can ignore this directory entirely.

If you don't care about cross-run aggregation, simply leave the block commented (or delete this directory). The default benchmark scripts will not attempt any DynamoDB calls.

## Why a separate table

Tracking benchmark results in DynamoDB makes it easy to:

- Compare runs across instance types, node counts, models, and software versions over time
- Generate dashboards or charts without re-running jobs
- Detect performance regressions when MPI / libfabric / kernel versions change
- Share a single index of results across team members and clusters

## Table schema

- **Table:** `LAMMPS_Benchmarks` in `us-east-1`
- **Partition key:** `job_id` (S) — the Slurm job ID
- **Sort key:** `config` (S) — `<nodes>N-<rpn>rpn-<model>-s<scale>` (e.g. `4N-192rpn-rhodo-s1`)
- **Billing:** on-demand

### Item attributes

| Field | Type | Description |
|-------|------|-------------|
| `job_id` | S | Slurm job ID (partition key) |
| `config` | S | `<nodes>N-<rpn>rpn-<model>-s<scale>` (sort key) |
| `timestamp` | S | ISO 8601 UTC timestamp |
| `model` | S | `lj` / `rhodo` / `eam` |
| `scale` | N | Lattice replication factor |
| `nodes` | N | Node count |
| `node_uptimes_seconds` | L | Each node's uptime in seconds when the timed phase started, in the launcher's node order (`NODE_UPTIMES_SECONDS`, one value per node); left out when not given |
| `min_node_uptime_seconds` | N | The smallest of those uptimes |
| `ranks_total` | N | Total MPI ranks |
| `ranks_per_node` | N | MPI ranks per node |
| `threads_per_rank` | N | OpenMP threads per rank |
| `pinning` | S | How the ranks were pinned (`PINNING`, e.g. `flexible-cores` or `mpi-default`); left out when not given |
| `instance_type` | S | EC2 instance type from IMDSv2 |
| `cluster_name` | S | `SLURM_CLUSTER_NAME` |
| `lammps_tag` | S | LAMMPS git tag built from |
| `mpi_stack` | S | `openmpi-4` or `openmpi-5` |
| `mpi_version` | S | `MPI_VERSION` when the job gives it, else the version of the Open MPI that `mpi_stack` names (`mpirun --version`); left out when the `mpirun` on the PATH is not that Open MPI |
| `libfabric_version` | S | `fi_info --version` output |
| `efa_version` | S | EFA libfabric provider version |
| `fabric` | S | The fabric the MPI used between the nodes (`FABRIC`, e.g. `efa`, `tcp`, or `shm` on one node); left out when not given |
| `efa_bytes_sent` | N | Bytes the EFA devices sent during the run, summed over the nodes (`EFA_BYTES_SENT`); left out when not given |
| `kernel` | S | `uname -r` |
| `thp_enabled` | S | Transparent huge pages during the run: `always`, `madvise` or `never` (`THP_ENABLED`, or the node's `/sys/kernel/mm/transparent_hugepage/enabled`); left out when neither gives one |
| `os` | S | `/etc/os-release` PRETTY_NAME |
| `cluster_platform` | S | `ParallelCluster` or `PCS` (`CLUSTER_PLATFORM`, or read on the node); left out when neither is found |
| `pc_version` | S | ParallelCluster's version, or the AWS PCS agent's; left out when neither is found |
| `efa_installer_version` | S | The EFA installer's version (`EFA_INSTALLER_VERSION`, or `/opt/amazon/efa_installed_packages`); left out when not found |
| `region` | S | AWS region from IMDSv2 |
| `placement_group` | S | The placement group the instances ran in (`PLACEMENT_GROUP`, or the instance metadata's `placement/group-name`); left out when there is none |
| `network_nodes_layer1` | N | Distinct network nodes at layer 1, the top of the network, above the instances in `INSTANCE_IDS` (EC2's `DescribeInstanceTopology`); left out without `INSTANCE_IDS`, or when the call fails (a NOTE says why) |
| `network_nodes_layer2` | N | The same at layer 2 |
| `network_nodes_layer3` | N | The same at layer 3 |
| `network_nodes_layer4` | N | The same at layer 4, when every instance's topology has four layers |
| `network_instances_found` | N | The instances `DescribeInstanceTopology` described |
| `atoms` | N | Atoms in the simulation |
| `timesteps` | N | Timesteps actually run (from LAMMPS log) |
| `loop_time_s` | N | LAMMPS Loop time in seconds |
| `timesteps_per_sec` | N | Derived: `timesteps / loop_time_s` |
| `atom_steps_per_sec` | N | Derived: `atoms * timesteps / loop_time_s` |
| `wall_time_s` | N | Total mpirun wall time |
| `concurrency_at_start` | N | Jobs running on the cluster when the timed phase started, this one included (`CONCURRENCY_AT_START`); left out when not given |
| `concurrency_at_end` | N | The same when the timed phase ended (`CONCURRENCY_AT_END`) |
| `workdir` | S | Run directory on FSx |

## Setup

### 1. Create the table

```bash
aws dynamodb create-table \
  --table-name LAMMPS_Benchmarks \
  --attribute-definitions \
      AttributeName=job_id,AttributeType=S \
      AttributeName=config,AttributeType=S \
  --key-schema \
      AttributeName=job_id,KeyType=HASH \
      AttributeName=config,KeyType=RANGE \
  --billing-mode PAY_PER_REQUEST \
  --region us-east-1
```

### 2. Grant `dynamodb:PutItem` to your compute node IAM role

Attach the following inline policy to the role used by your compute nodes (e.g. `AWSPCS-...` for AWS PCS, `<stack>-RoleHeadNode-...` and `<stack>-ComputeFleetQueuesNested-Role*-...` for ParallelCluster):

```json
{
    "Version": "2012-10-17",
    "Statement": [
        {
            "Effect": "Allow",
            "Action": "dynamodb:PutItem",
            "Resource": "arn:aws:dynamodb:us-east-1:*:table/LAMMPS_Benchmarks"
        }
    ]
}
```

To record the network nodes of the instances a job lists in `INSTANCE_IDS` (`network_nodes_layer1` to `network_nodes_layer4` and `network_instances_found`), also allow `ec2:DescribeInstanceTopology` on `"Resource": "*"`. Without it the row is recorded without them, and a NOTE names the missing permission.

### 3. Place this script under `/fsx/lammps/scripts/dynamodb/` (or anywhere on shared storage) and uncomment the call site

A typical setup mirrors this repo's `apps/LAMMPS/` layout under `/fsx/lammps/scripts/`:

```
/fsx/lammps/scripts/
├── x86/lammps-benchmark.sbatch
├── Arm/lammps-benchmark.sbatch
└── dynamodb/record_to_dynamodb.sh    <-- this file
```

Then edit the `x86/lammps-benchmark.sbatch` and / or `Arm/lammps-benchmark.sbatch` you intend to run and **uncomment** the block at the bottom marked `Optional: record the result to DynamoDB.` (each line in that block starts with `# ` after the comment header — strip the leading `# ` to enable the call).

The block records a run only after the check the contribution recorder makes: `log.lammps` reports the requested `TIMESTEPS` on its `Loop time` line and ends with LAMMPS's `Total wall time` line. For any other run the job log says `NOTE: not recorded: <why>`, and neither recorder is called.

Override the recorder location with `DYNAMODB_RECORDER=/path/to/record_to_dynamodb.sh` on the `sbatch` command line if you place it somewhere other than the default. If the recorder isn't found at the resolved path, the benchmark prints a one-line note and continues — there is no failure path that depends on DynamoDB.

## Failure handling

A failed `aws dynamodb put-item` call is logged as a warning and **does not** fail the job. The local `log.lammps` file and the results block in the slurm output remain the authoritative record for any single run. The `dynamodb_record.json` file is preserved in the workdir so the put can be retried manually:

```bash
aws dynamodb put-item \
  --table-name LAMMPS_Benchmarks \
  --region us-east-1 \
  --item file:///path/to/Run/.../dynamodb_record.json
```

## Disabling DynamoDB recording

The default state in this repository is **disabled** — the call site is commented out in `x86/lammps-benchmark.sbatch` and `Arm/lammps-benchmark.sbatch`. To skip DynamoDB recording you don't need to do anything: just submit the benchmark scripts as shipped.

To disable recording **after** you've enabled it, you have three equivalent options:

1. Re-comment the `Optional: record the result to DynamoDB.` block at the bottom of the benchmark `.sbatch` file you submitted.
2. Set `DYNAMODB_RECORDER=/path/that/does/not/exist` on the `sbatch` command line — the benchmark will log a one-line skip note and continue.
3. Remove the `dynamodb:PutItem` permission from the compute role — the recorder will log a warning and exit successfully, the benchmark won't fail.

---

## Contributing your results to the shared dataset

The `record-benchmark.sh` script in this same folder is a **separate**, self-contained recorder for the shared **AI-Powered HPC** dataset. It captures a single run into `External_<Source>_Lammps` and is intended for colleagues and customers to contribute their own LAMMPS benchmark results — distinct from the internal `record_to_dynamodb.sh` documented above (which records the maintainers' own runs to the `LAMMPS_Benchmarks` table).

See **[../../BENCHMARK-RECORDERS.md](../../BENCHMARK-RECORDERS.md)** for usage, parameters, the contribution workflow, and `.sbatch` integration.
