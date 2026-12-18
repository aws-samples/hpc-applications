#!/bin/bash
# Record a GROMACS benchmark result to DynamoDB.
#
# Called at the end of apps/Gromacs/{x86,Arm,GPU}/gromacs-benchmark.sbatch with
# the run metrics and metadata exposed as environment variables. This is
# intentionally a separate script because most GROMACS users do not need
# centralised result persistence — if you don't want it, simply delete
# (or never deploy) the apps/Gromacs/dynamodb/ directory and the benchmark
# scripts will silently skip the recording step.
#
# Table:   Gromacs_Benchmarks (us-east-1)
#   - Partition key:  job_id (S)
#   - Sort key:       config (S) — formatted as "<nodes>N-<rpn>rpn-<model>"
#   - Billing:        PAY_PER_REQUEST
#
# Required IAM permission on compute nodes:
#   {
#     "Effect":   "Allow",
#     "Action":   "dynamodb:PutItem",
#     "Resource": "arn:aws:dynamodb:us-east-1:*:table/Gromacs_Benchmarks"
#   }
#
# See apps/Gromacs/dynamodb/README.md for the full table schema and the
# manual steps to enable the call site on the internal cluster copy under
# /fsx/gromacs/scripts/.
#
# Required env vars (set by the benchmark scripts before sourcing this file):
#   SLURM_JOB_ID, SLURM_JOB_NUM_NODES, SLURM_CLUSTER_NAME
#   MODEL
#   NRANK_TOTAL, NRANK_PER_NODE, THREADS_PER_RANK
#   INSTANCE_TYPE, REGION
#   GROMACS_TAG
#   MPI_STACK   (one of: tmpi, openmpi-4, openmpi-5)
#   MPI_VERSION, LIBFABRIC_VERSION, EFA_VERSION
#     (MPI_VERSION is recorded only when it is a version of the Open MPI that
#     MPI_STACK names: openmpi-4, 4.x; openmpi-5, 5.x. A thread-MPI run, tmpi,
#     records none: it runs no MPI library. "unknown" counts as no version.)
#   KERNEL_VERSION, OS_PRETTY, PC_VERSION
#   ATOMS, LOOP_STEPS
#   NS_PER_DAY, HOUR_PER_NS, WALL_TIME
#   WORKDIR
#
# Optional env vars (Phase 3 — GPU runs only):
#   GPU_COUNT       (Number)  — appended to the record only if BOTH are set
#   CUDA_VERSION    (String)
#
# The software stack (optional env vars; each one not set is read on this node,
# under RECORDER_SYSROOT, which is empty but for tests):
#   CLUSTER_PLATFORM       ParallelCluster or PCS
#   PC_VERSION             (above) that software's version: ParallelCluster's,
#                          or the AWS PCS agent's; "unknown" counts as not set
#   EFA_INSTALLER_VERSION  the EFA installer's version (efa_version is the EFA
#                          provider's, from fi_info)
# Each is recorded only when it has a value of its form.
#
# Optional env vars (with defaults):
#   DYNAMODB_TABLE   (default: Gromacs_Benchmarks)
#   DYNAMODB_REGION  (default: us-east-1)
#   RUN_REGION       (default: REGION) the run's Region: recorded only when it
#                    is a Region name, else region is recorded empty

set -euo pipefail

DYNAMODB_TABLE="${DYNAMODB_TABLE:-Gromacs_Benchmarks}"
DYNAMODB_REGION="${DYNAMODB_REGION:-us-east-1}"

# The run's Region: RUN_REGION when set, else REGION (the launcher reads it from the instance metadata). It is
# recorded only when it is a Region name, ^[a-z]{2}(-[a-z]+)+-[0-9]+$ tested in the C locale (in some locales [a-z]
# leaves out i); otherwise region is recorded empty, as when the launcher could read none.
REGION="${RUN_REGION:-${REGION:-}}"
if [ -n "${REGION}" ] && ! ( LC_ALL=C; [[ "${REGION}" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] ); then
    echo "WARN: region: '${REGION}' is not a Region name; recorded empty." >&2
    REGION=""
fi

CLUSTER_NAME="${SLURM_CLUSTER_NAME:-unknown}"
CONFIG="${SLURM_JOB_NUM_NODES}N-${NRANK_PER_NODE}rpn-${MODEL}"
DYNAMO_FILE="${WORKDIR}/dynamodb_record.json"

# The MPI the run used. MPI_VERSION is the version the launcher read from the mpirun on the PATH, which need not be
# the MPI the run used: it is recorded only when it is a version of the Open MPI that MPI_STACK names, never for
# thread-MPI (tmpi), which runs no MPI library, and as given for a stack the uploader does not know.
MPI_VERSION_FIELD=""
case "${MPI_VERSION:-unknown}" in
    unknown) ;;
    *)
        _mpi_line="    \"mpi_version\":        {\"S\": \"${MPI_VERSION}\"},"
        if ! ( LC_ALL=C; [[ "${MPI_VERSION}" =~ ^[0-9][A-Za-z0-9._+-]{0,31}$ ]] ); then
            echo "WARN: mpi_version: '${MPI_VERSION}' is not a version; left out." >&2
        else
            case "${MPI_STACK}:${MPI_VERSION}" in
                openmpi-4:4.*|openmpi-5:5.*) MPI_VERSION_FIELD="${_mpi_line}" ;;
                tmpi:*) echo "NOTE: mpi_version not recorded: thread-MPI (MPI_STACK=tmpi) runs no MPI library." >&2 ;;
                openmpi-4:*|openmpi-5:*)
                    echo "NOTE: mpi_version not recorded: ${MPI_VERSION} is not the Open MPI that MPI_STACK names" \
                         "(${MPI_STACK}): the mpirun on the PATH is not the MPI the run used." >&2 ;;
                *) MPI_VERSION_FIELD="${_mpi_line}" ;;
            esac
        fi ;;
esac

# Phase 3 hook: append gpu_count and cuda_version only when BOTH are set.
# When unset (Phase 1 / Phase 2 CPU runs), GPU_FIELDS stays empty and the
# JSON is emitted without those attributes.
GPU_FIELDS=""
if [ -n "${GPU_COUNT:-}" ] && [ -n "${CUDA_VERSION:-}" ]; then
    GPU_FIELDS=",
    \"gpu_count\":         {\"N\": \"${GPU_COUNT}\"},
    \"cuda_version\":      {\"S\": \"${CUDA_VERSION}\"}"
fi

# The software stack: CLUSTER_PLATFORM, PC_VERSION and EFA_INSTALLER_VERSION as the job gives them, each else read on
# this node, the job's own, under RECORDER_SYSROOT (empty but for tests): /opt/parallelcluster/.bootstrapped
# (ParallelCluster and its version) or /opt/aws/pcs/version (PCS and its agent's version), and
# /opt/amazon/efa_installed_packages (the EFA installer's version; efa_version stays the EFA provider's). A value
# given in another form is left out with a WARN, one read in another form silently, and a field with no value is left
# out.
RECORDER_SYSROOT="${RECORDER_SYSROOT:-}"
_version_form='^[0-9][A-Za-z0-9._+-]{0,31}$'
_node_platform=""
_node_pc_version=""
if [ -f "${RECORDER_SYSROOT}/opt/parallelcluster/.bootstrapped" ]; then
    _node_platform="ParallelCluster"
    _node_pc_version="$(grep -oE '[0-9]+\.[0-9]+\.[0-9]+' "${RECORDER_SYSROOT}/opt/parallelcluster/.bootstrapped" 2>/dev/null \
        | head -1 || true)"
elif [ -f "${RECORDER_SYSROOT}/opt/aws/pcs/version" ]; then
    _node_platform="PCS"
    _node_pc_version="$(grep -m1 -E '^[[:space:]]*(export[[:space:]]+)?AGENT_VERSION=' "${RECORDER_SYSROOT}/opt/aws/pcs/version" \
        2>/dev/null | sed -E "s/^[^=]*=//; s/^[\"']//; s/[\"'[:space:]].*$//" || true)"
fi
_node_efa_installer="$(grep -oE 'EFA installer version: *[^ ]+' "${RECORDER_SYSROOT}/opt/amazon/efa_installed_packages" \
    2>/dev/null | awk '{print $NF}' | head -1 || true)"
STACK_FIELDS=""
_stack_field() {   # _stack_field <field> <value given> <value read> <regex> <what>
    local value="$2"
    if [ -n "$value" ]; then
        if ! ( LC_ALL=C; [[ "$value" =~ $4 ]] ); then
            echo "WARN: $1: '$value' is not $5; left out." >&2
            return 0
        fi
    else
        value="$3"
        ( LC_ALL=C; [[ "$value" =~ $4 ]] ) || return 0
    fi
    printf -v value '    %-21s {"S": "%s"},' "\"$1\":" "$value"
    STACK_FIELDS+="${STACK_FIELDS:+$'\n'}${value}"
}
_pc_given="${PC_VERSION:-}"
[ "$_pc_given" != unknown ] || _pc_given=""
_stack_field cluster_platform "${CLUSTER_PLATFORM:-}" "$_node_platform" '^[A-Za-z0-9._-]{1,32}$' "a platform name"
_stack_field pc_version "$_pc_given" "$_node_pc_version" "$_version_form" "a version"
_stack_field efa_installer_version "${EFA_INSTALLER_VERSION:-}" "$_node_efa_installer" "$_version_form" "a version"

cat > "${DYNAMO_FILE}" <<DYNEOF
{
    "job_id":             {"S": "${SLURM_JOB_ID}"},
    "config":             {"S": "${CONFIG}"},
    "timestamp":          {"S": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"},
    "model":              {"S": "${MODEL}"},
    "nodes":              {"N": "${SLURM_JOB_NUM_NODES}"},
    "ranks_total":        {"N": "${NRANK_TOTAL}"},
    "ranks_per_node":     {"N": "${NRANK_PER_NODE}"},
    "threads_per_rank":   {"N": "${THREADS_PER_RANK}"},
    "instance_type":      {"S": "${INSTANCE_TYPE}"},
    "cluster_name":       {"S": "${CLUSTER_NAME}"},
    "gromacs_tag":        {"S": "${GROMACS_TAG:-unknown}"},
    "mpi_stack":          {"S": "${MPI_STACK}"},
${MPI_VERSION_FIELD}
    "libfabric_version":  {"S": "${LIBFABRIC_VERSION}"},
    "efa_version":        {"S": "${EFA_VERSION}"},
    "kernel":             {"S": "${KERNEL_VERSION}"},
    "os":                 {"S": "${OS_PRETTY}"},
${STACK_FIELDS}
    "region":             {"S": "${REGION}"},
    "atoms":              {"N": "${ATOMS}"},
    "nsteps":             {"N": "${LOOP_STEPS}"},
    "ns_per_day":         {"N": "${NS_PER_DAY}"},
    "hour_per_ns":        {"N": "${HOUR_PER_NS}"},
    "wall_time_s":        {"N": "${WALL_TIME}"},
    "workdir":            {"S": "${WORKDIR}"}${GPU_FIELDS}
}
DYNEOF

# AWS_CLI_SESSION_ID_DISABLED: AWS CLI v2 then writes no session cache under $HOME.
if AWS_CLI_SESSION_ID_DISABLED=true aws dynamodb put-item \
        --table-name "${DYNAMODB_TABLE}" \
        --region "${DYNAMODB_REGION}" \
        --item file://"${DYNAMO_FILE}" \
        --condition-expression "attribute_not_exists(job_id)" 2>"${DYNAMO_FILE}.put-error"; then
    echo "DynamoDB record stored: job_id=${SLURM_JOB_ID} config=${CONFIG}"
elif grep -q ConditionalCheckFailedException "${DYNAMO_FILE}.put-error" 2>/dev/null; then
    # A row is written once: the table already holds this job_id and config, and the put changed nothing.
    echo "NOTE: ${DYNAMODB_TABLE} already holds job_id=${SLURM_JOB_ID} config=${CONFIG}; nothing was written" \
         "(a row is written once)." >&2
    echo "      The JSON is kept at ${DYNAMO_FILE}." >&2
else
    cat "${DYNAMO_FILE}.put-error" >&2 2>/dev/null || true
    echo "WARNING: DynamoDB put-item failed; record JSON preserved at ${DYNAMO_FILE}" >&2
fi
rm -f "${DYNAMO_FILE}.put-error" || true

exit 0
