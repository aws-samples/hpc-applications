#!/bin/bash
# =============================================================================
# Ansys Mechanical -> AI-Powered HPC benchmark contribution recorder
# =============================================================================
# Records one Ansys Mechanical benchmark run into the shared AI-Powered HPC
# DynamoDB dataset so it can train the HPC performance-prediction model.
#
# This script is SELF-CONTAINED: it has no dependency on any other file in this
# repository. Copy just this one file to your cluster (or `curl` it) and run it.
#
# It is also SAFE by default:
#   * It ALWAYS writes the record as a local JSON file you can inspect/keep.
#   * It only calls `aws dynamodb put-item` when AWS credentials with write
#     access are available (or you pass --put). With no credentials it just
#     saves the JSON and tells you where it is. Nothing fails.
#   * `--dry-run` prints the record to stdout and touches neither disk nor AWS.
#
# ---------------------------------------------------------------------------
# What gets recorded (the canonical schema the model ingests)
# ---------------------------------------------------------------------------
# Required (the run is rejected by the model if any of these is missing):
#   instance_type, operating_system, num_cores, num_instances, libraries
# Strongly recommended (this is what makes the row USEFUL for training):
#   benchmark_case            the dataset/case name (e.g. V24sp-1)
#   time_to_solution_seconds  solve time: MAPDL's Elapsed Time (sec), the model's target
#   analysis_type             static | modal | transient | thermal | ...
#   solver_type               solver family: sparse-direct-* | pcg-iterative | jcg-iterative
#   mdofs                     model size in millions of degrees of freedom
# Optional but valuable:
#   model_name, num_gpus, release, mechanical_version, core_solver_rating,
#   core_solver_speedup, core_solver_efficiency, cores_per_node
#
# The record lands in a DynamoDB table named  External_<Source>_Mechanical  in
# the owner's account/region. The ingestion side reads the record by
# the canonical attribute names below, so keep them as they
# are.
#
# ---------------------------------------------------------------------------
# Quick start
# ---------------------------------------------------------------------------
#   # On a SLURM compute node, right after the solve (auto-detects most fields):
#   ./record-benchmark.sh --case V24sp-1 --analysis-type static \
#       --mdofs 12.5 --time-to-solution 845 --core-solver-rating 1234 \
#       --source AcmeCorp
#
#   # Off-cluster / replaying a result (pass everything explicitly):
#   ./record-benchmark.sh --case V24ln-2 --analysis-type modal \
#       --instance-type hpc6id.32xlarge --os "Amazon Linux 2" \
#       --num-cores 64 --num-nodes 1 --mpi intelmpi --version 2024R2 \
#       --mdofs 8.0 --time-to-solution 612 --source AcmeCorp --dry-run
#
# Run  ./record-benchmark.sh --help  for the full option list.
# =============================================================================

set -uo pipefail

# --- Application identity (do not change) ------------------------------------
readonly APPLICATION="mechanical"
readonly APP_TABLE_SEGMENT="Mechanical"   # matches Python str.capitalize("mechanical")

# --- Defaults ----------------------------------------------------------------
SOURCE="${SOURCE:-Community}"
REGION="${DYNAMODB_REGION:-us-east-1}"
RUN_REGION="${RUN_REGION:-}"
TABLE=""
OUTDIR="${PWD}"
DRY_RUN=0
DO_PUT="auto"

INSTANCE_TYPE="${INSTANCE_TYPE:-}"
THP_ENABLED="${THP_ENABLED:-}"
OPERATING_SYSTEM="${OPERATING_SYSTEM:-}"
CLUSTER_PLATFORM="${CLUSTER_PLATFORM:-}"
PC_VERSION="${PC_VERSION:-}"
EFA_INSTALLER_VERSION="${EFA_INSTALLER_VERSION:-}"
KERNEL="${KERNEL:-}"
CUDA_VERSION="${CUDA_VERSION:-}"
RECORDER_SYSROOT="${RECORDER_SYSROOT:-}"
PLACEMENT_GROUP="${PLACEMENT_GROUP:-}"
INSTANCE_IDS="${INSTANCE_IDS:-}"
NUM_CORES="${NUM_CORES:-}"
NUM_INSTANCES="${NUM_INSTANCES:-}"
NODE_UPTIMES_SECONDS="${NODE_UPTIMES_SECONDS:-}"
CORES_PER_NODE="${CORES_PER_NODE:-}"
PINNING="${PINNING:-}"
MPI_IMPLEMENTATION="${MPI_IMPLEMENTATION:-}"
MPI_VERSION="${MPI_VERSION:-}"
BENCHMARK_CASE="${BENCHMARK_CASE:-}"
FABRIC="${FABRIC:-}"
EFA_BYTES_SENT="${EFA_BYTES_SENT:-}"
RECORD_ID="${RECORD_ID:-}"
CONCURRENCY_AT_START="${CONCURRENCY_AT_START:-}"
CONCURRENCY_AT_END="${CONCURRENCY_AT_END:-}"
ENGINE_VERSION="${MECHANICAL_VERSION:-}"

# Mechanical performance metrics (env-overridable so a launch script can export them).
TIME_TO_SOLUTION="${TIME_TO_SOLUTION:-}"
CORE_SOLVER_RATING="${CORE_SOLVER_RATING:-}"
CORE_SOLVER_SPEEDUP="${CORE_SOLVER_SPEEDUP:-}"
CORE_SOLVER_EFFICIENCY="${CORE_SOLVER_EFFICIENCY:-}"

# Mechanical dataset characteristics (also env-overridable).
ANALYSIS_TYPE="${ANALYSIS_TYPE:-}"
SOLVER_TYPE="${SOLVER_TYPE:-}"
_solver_type_flag=0   # 1 once --solver-type is given on the command line
MODEL_NAME="${MODEL_NAME:-}"
MDOFS="${MDOFS:-}"
NUM_GPUS="${NUM_GPUS:-}"
RELEASE="${RELEASE:-}"

# Directory scanned for the solver output to recover metrics not passed in
# (defaults to the current dir, which is the run dir when called from a job).
RUN_DIR="${RUN_DIR:-$PWD}"

declare -a EXTRA_METRICS=()
declare -a EXTRA_CHARS=()

usage() {
    # The header comment: line 2 up to the first line that is not a comment.
    awk 'NR == 1 { next } !/^#/ { exit } { print }' "$0" | sed 's/^# \{0,1\}//'
    cat <<'EOF'

OPTIONS
  Identity / destination:
    --source LABEL            Your org/handle, e.g. AcmeCorp (default: Community).
                              Becomes External_<LABEL>_Mechanical + provenance.
    --table NAME              Override the destination table name entirely.
    --region REGION           AWS region of the table (default: us-east-1).
    --run-region REGION       AWS Region the run was made in (or RUN_REGION;
                              default: the instance metadata's
                              placement/region). --region is the table's.
    --id ID                   Record id (DynamoDB key). Auto-generated if omitted.
                              A row is written once. To replay a run that has
                              a row, give its record id here (the table then
                              refuses the put) or use --no-put.

  Core run configuration (auto-detected on SLURM/EC2 when omitted):
    --instance-type TYPE      EC2 instance type (e.g. hpc6id.32xlarge).
    --os NAME                 Operating system (e.g. "Amazon Linux 2").
    --thp-enabled MODE        Transparent huge pages during the run: always,
                              madvise or never (or THP_ENABLED; default: the
                              bracketed word of
                              /sys/kernel/mm/transparent_hugepage/enabled on the
                              node that runs this script).
    --num-cores N             Total cores (MPI ranks) used.
    --num-nodes N             Number of instances/nodes used.
    --node-uptimes S[,S...]   Each node's uptime in seconds when the timed phase
                              started (or NODE_UPTIMES_SECONDS): one value per
                              node, in the launcher's node order, separated by
                              commas, spaces or newlines (e.g. 412.5,388.02 on
                              two nodes). Recorded as node_uptimes_seconds, with
                              the smallest as min_node_uptime_seconds. Not read
                              on the node.
    --cores-per-node N        Cores per node (derived from the two above if omitted).
    --pinning TEXT            How the ranks were pinned (or PINNING; e.g.
                              flexible-cores, compact, mpi-default,
                              cpubind-bandwidth): up to 64 letters, digits and
                              ._:,=+- characters. Not read on the node.
    --mpi NAME                MPI implementation (e.g. intelmpi).
    --mpi-version VER         Version of that MPI (or MPI_VERSION; e.g.
                              2021.18). Without it, read from the mpirun on the
                              PATH when that mpirun is the MPI --mpi names, or
                              --mpi is not given.
    --version VER             Mechanical version (e.g. 2024R2).
    --fabric NAME             The fabric the MPI used between the nodes (or
                              FABRIC; e.g. efa, tcp, shm on one node, or a
                              layered libfabric provider such as tcp;ofi_rxm):
                              up to 32 lowercase letters, digits and _;+-
                              characters. Not read on the node.
    --efa-bytes-sent N        Bytes the EFA devices sent during the run, summed
                              over the nodes (or EFA_BYTES_SENT; each device's
                              hw_counters/tx_bytes after the run less before): a
                              whole number. Not read on the node.

  Result + dataset description (recommended):
    --case NAME               Benchmark case / dataset id (e.g. V24sp-1).
    --time-to-solution SEC    Solve time: MAPDL's Elapsed Time (sec), the model target.
    --concurrency-at-start N  Jobs running on the cluster when the timed phase
                              started, this one included (or
                              CONCURRENCY_AT_START; e.g. squeue -h -t
                              RUNNING,COMPLETING | wc -l at the solver's start):
                              a whole number. Not read on the node.
    --concurrency-at-end N    The same when the timed phase ended (or
                              CONCURRENCY_AT_END): a whole number. Not read on
                              the node.
    --analysis-type T         static | modal | transient | thermal | harmonic.
    --solver-type T           Solver family: sparse-direct-symmetric,
                              sparse-direct-nonsymmetric, sparse-direct-complex,
                              pcg-iterative or jcg-iterative.
                              Also SOLVER_TYPE, or --char solver_type=T. Another
                              value is left out, with a WARN.
    --mdofs X                 Model size in millions of degrees of freedom.
    --model-name NAME         Model description / name.
    --num-gpus N              GPUs used (0 for CPU-only).
    --release VER             Product release label (e.g. 2024 R2).
    --core-solver-rating X    Mechanical core-solver rating.
    --core-solver-speedup X   Core-solver speedup.
    --core-solver-efficiency X Core-solver efficiency.
    --metric NAME=VALUE       Any extra numeric performance metric (repeatable).
    --char NAME=VALUE         Any extra dataset characteristic (repeatable).
                              Stored as text, but as a number (a plain decimal,
                              such as 12 or 0.5) under mdofs and num_gpus; under
                              those names another value is left out, with a
                              WARN.

  Software stack (read on the node, unless set in the environment):
    CLUSTER_PLATFORM          ParallelCluster or PCS (from the node's files).
    PC_VERSION                The version of that software: ParallelCluster's,
                              or the AWS PCS agent's. Set it or
                              CLUSTER_PLATFORM, and the node is read for
                              neither.
    EFA_INSTALLER_VERSION     The EFA installer's version (the efa: entry of
                              libraries is the EFA provider's).
    KERNEL                    The kernel release (uname -r, on Linux).
    CUDA_VERSION              The CUDA toolkit's version (nvcc --version).
    RECORDER_SYSROOT          For tests: a directory put before the paths of the
                              node's files.
    A value set in another form is left out, with a WARN, and the node is not
    read for it. To replay a run on another host, set them: otherwise that
    host's are recorded.

  Network placement (set in the environment):
    PLACEMENT_GROUP           The placement group the instances ran in (default:
                              the instance metadata's placement/group-name).
    INSTANCE_IDS              The run's instance ids (space-, comma- or
                              newline-separated), for EC2's
                              DescribeInstanceTopology: network_nodes_layer1 to
                              _layer3 (and _layer4 where the topology has four
                              layers) count the distinct network nodes in each
                              layer, layer 1 the top, and
                              network_instances_found the instances it
                              described. Needs the AWS CLI and
                              ec2:DescribeInstanceTopology; not called with
                              --no-put or --dry-run.
    A value set in another form is left out, with a WARN, and nothing stands in
    for it.

  Behavior:
    --put                     Force the DynamoDB put-item (error out if it fails).
                              With no AWS CLI on the PATH, keep the JSON and exit 0.
    --no-put                  Never call AWS; only write the JSON file.
    --dry-run                 Print the record to stdout; touch no file and no AWS.
    --run-dir DIR             Dir to scan for the solver output when metrics aren't
                              supplied (default: current dir). Lets a launch
                              script call the recorder with no arguments.
                              A --char scratch_mode=shared is recorded as fsx
                              when this directory is on a Lustre file system
                              (FSx for Lustre).
    --out DIR                 Directory for the saved JSON (default: current dir).
    -h, --help                Show this help.
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --source)                 SOURCE="$2"; shift 2;;
        --table)                  TABLE="$2"; shift 2;;
        --region)                 REGION="$2"; shift 2;;
        --run-region)             RUN_REGION="$2"; shift 2;;
        --id)                     RECORD_ID="$2"; shift 2;;
        --instance-type)          INSTANCE_TYPE="$2"; shift 2;;
        --os)                     OPERATING_SYSTEM="$2"; shift 2;;
        --thp-enabled)            THP_ENABLED="$2"; shift 2;;
        --num-cores)              NUM_CORES="$2"; shift 2;;
        --num-nodes)              NUM_INSTANCES="$2"; shift 2;;
        --node-uptimes)           NODE_UPTIMES_SECONDS="$2"; shift 2;;
        --cores-per-node)         CORES_PER_NODE="$2"; shift 2;;
        --pinning)                PINNING="$2"; shift 2;;
        --mpi)                    MPI_IMPLEMENTATION="$2"; shift 2;;
        --mpi-version)            MPI_VERSION="$2"; shift 2;;
        --version)                ENGINE_VERSION="$2"; shift 2;;
        --fabric)                 FABRIC="$2"; shift 2;;
        --efa-bytes-sent)         EFA_BYTES_SENT="$2"; shift 2;;
        --case)                   BENCHMARK_CASE="$2"; shift 2;;
        --time-to-solution)       TIME_TO_SOLUTION="$2"; shift 2;;
        --concurrency-at-start)   CONCURRENCY_AT_START="$2"; shift 2;;
        --concurrency-at-end)     CONCURRENCY_AT_END="$2"; shift 2;;
        --analysis-type)          ANALYSIS_TYPE="$2"; shift 2;;
        --solver-type)            SOLVER_TYPE="$2"; _solver_type_flag=1; shift 2;;
        --mdofs)                  MDOFS="$2"; shift 2;;
        --model-name)             MODEL_NAME="$2"; shift 2;;
        --num-gpus)               NUM_GPUS="$2"; shift 2;;
        --release)                RELEASE="$2"; shift 2;;
        --core-solver-rating)     CORE_SOLVER_RATING="$2"; shift 2;;
        --core-solver-speedup)    CORE_SOLVER_SPEEDUP="$2"; shift 2;;
        --core-solver-efficiency) CORE_SOLVER_EFFICIENCY="$2"; shift 2;;
        --metric)                 EXTRA_METRICS+=("$2"); shift 2;;
        --char)                   EXTRA_CHARS+=("$2"); shift 2;;
        --put)                    DO_PUT="yes"; shift;;
        --no-put)                 DO_PUT="no"; shift;;
        --dry-run)                DRY_RUN=1; shift;;
        --run-dir)                RUN_DIR="$2"; shift 2;;
        --out)                    OUTDIR="$2"; shift 2;;
        -h|--help)                usage; exit 0;;
        *) echo "ERROR: unknown option '$1' (try --help)" >&2; exit 2;;
    esac
done

# imds <path>: the instance metadata's answer at <path> (IMDSv2), or nothing.
# Each request gives up after 2 seconds (1 to connect), and an HTTP error, or an
# answer cut off at that limit, gives nothing.
imds() {
    local path="$1" token answer
    token=$(curl -fsS --connect-timeout 1 --max-time 2 -X PUT \
        "http://169.254.169.254/latest/api/token" \
        -H "X-aws-ec2-metadata-token-ttl-seconds: 60" 2>/dev/null) || return 0
    answer=$(curl -fsS --connect-timeout 1 --max-time 2 -H "X-aws-ec2-metadata-token: $token" \
        "http://169.254.169.254/latest/meta-data/${path}" 2>/dev/null) || return 0
    printf '%s' "$answer"
}
# imds_instance_type: the instance type from the instance metadata, when the
# answer is an instance type name (tested in the C locale: in some locales [a-z]
# leaves out i). Anything else, a proxy's page for example, counts as none.
imds_instance_type() {
    local itype
    itype="$(imds instance-type)"
    if ( LC_ALL=C; [[ "$itype" =~ ^[a-z][a-z0-9-]*\.[a-z0-9-]+$ ]] ); then printf '%s' "$itype"; fi
}
# imds_region: the Region the instance runs in, from the instance metadata, when the
# answer is a Region name (eu-north-1, us-gov-west-1; tested in the C locale too).
# Anything else counts as none: the record then holds no region.
imds_region() {
    local region
    region="$(imds placement/region)"
    if ( LC_ALL=C; [[ "$region" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] ); then printf '%s' "$region"; fi
}
json_escape() { local s="${1//\\/\\\\}"; printf '%s' "${s//\"/\\\"}"; }
is_number() { [[ "$1" =~ ^-?[0-9]+([.][0-9]+)?$ ]]; }

declare -a ITEM_LINES=()
add_s() { [ -n "${2:-}" ] || return 0; ITEM_LINES+=("    \"$1\": {\"S\": \"$(json_escape "$2")\"}"); }
add_n() {
    [ -n "${2:-}" ] || return 0
    if ! is_number "$2"; then echo "WARN: ignoring non-numeric value for '$1': '$2'" >&2; return 0; fi
    ITEM_LINES+=("    \"$1\": {\"N\": \"$2\"}")
}
add_kv() {
    local fn="$1" pair="$2" name="${2%%=*}" val="${2#*=}"
    if [ "$pair" = "$name" ] || [ -z "$name" ]; then echo "WARN: ignoring malformed '$pair' (expected name=value)" >&2; return 0; fi
    "$fn" "$name" "$val"
}
# --char values: text, but a JSON number under a name in NUMBER_CHARS (a plain decimal) and true or false
# under a name in BOOL_CHARS (true, on, yes; false, off, no; any case). Under those names any other value is
# left out, with a WARN.
NUMBER_CHARS="mdofs num_gpus"
BOOL_CHARS=""
add_bool() { [ -n "${2:-}" ] || return 0; ITEM_LINES+=("    \"$1\": {\"BOOL\": $2}"); }
add_char() {
    [ -n "${2:-}" ] || return 0
    case " $NUMBER_CHARS " in
        *" $1 "*)
            if is_number "$2"; then add_n "$1" "$2"; else echo "WARN: $1: '$2' is not a number; left out." >&2; fi
            return 0;;
    esac
    case " $BOOL_CHARS " in
        *" $1 "*)
            case "$(printf '%s' "$2" | LC_ALL=C tr '[:upper:]' '[:lower:]')" in
                true|on|yes)  add_bool "$1" true;;
                false|off|no) add_bool "$1" false;;
                *) echo "WARN: $1: '$2' is not true or false; left out." >&2;;
            esac
            return 0;;
    esac
    add_s "$1" "$2"
}

[ -n "$INSTANCE_TYPE" ]    || INSTANCE_TYPE="$(imds_instance_type)"
# The Region the run was made in (--run-region or RUN_REGION, else the instance metadata's); --region is the
# table's. A given value must be a Region name: otherwise it is left out, and the instance metadata is not asked.
if [ -n "$RUN_REGION" ]; then
    if ! ( LC_ALL=C; [[ "$RUN_REGION" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] ); then
        echo "WARN: region: '${RUN_REGION}' is not a Region name; left out." >&2
        RUN_REGION=""
    fi
else
    RUN_REGION="$(imds_region)"
fi
[ -n "$NUM_CORES" ]        || NUM_CORES="${SLURM_NTASKS:-${SLURM_NPROCS:-}}"
[ -n "$NUM_INSTANCES" ]    || NUM_INSTANCES="${SLURM_JOB_NUM_NODES:-}"
if [ -z "$OPERATING_SYSTEM" ] && [ -r /etc/os-release ]; then
    OPERATING_SYSTEM="$(. /etc/os-release 2>/dev/null && printf '%s' "${PRETTY_NAME:-}")"
fi
# --- cores_per_node: derive only when it is genuinely a single value -----------
# NEVER invent a uniform per-node count for a layout that is not uniform. The old
# rule (ceil(num_cores / num_nodes)) turned an 85-core / 2-node allocation into
# "cores_per_node = 43", which is one node's share reported as though it applied to
# both -- incorrect topology written straight into the benchmark dataset.
#
# Two no-derive conditions, so a wrong value cannot appear even if the caller
# forgets to describe the layout:
#   1. a task_placement characteristic was supplied  -> the real layout is on
#      record, so any single number would contradict it;
#   2. num_cores is not an exact multiple of num_nodes -> no single value exists.
# An explicitly supplied --cores-per-node is always honoured.
_has_task_placement=0
for _pair in "${EXTRA_CHARS[@]:-}"; do
    case "$_pair" in task_placement=*) _has_task_placement=1;; esac
done

if [ -z "$CORES_PER_NODE" ] && is_number "${NUM_CORES:-}" && is_number "${NUM_INSTANCES:-}" \
        && [ "${NUM_INSTANCES:-0}" -gt 0 ] 2>/dev/null; then
    if [ "$_has_task_placement" -eq 1 ]; then
        echo "NOTE: task_placement supplied; not deriving cores_per_node (the layout is not a single value)." >&2
    elif [ $(( NUM_CORES % NUM_INSTANCES )) -ne 0 ]; then
        echo "WARN: ${NUM_CORES} cores over ${NUM_INSTANCES} node(s) is not uniform; omitting cores_per_node." >&2
        echo "      Pass --char task_placement=<host:cores:...> to record the real layout." >&2
    else
        CORES_PER_NODE=$(( NUM_CORES / NUM_INSTANCES ))
    fi
fi

# --- solver_type: one value per item ------------------------------------------
# The family can come from --solver-type, from --char solver_type=..., or from
# SOLVER_TYPE in the environment (how the sbatch passes it on). A value on the
# command line beats the environment, as for every other field, and --solver-type
# beats --char, so the item takes one source's value and a SOLVER_TYPE left in the
# environment cannot replace the family a command line gives. A NOTE names a
# --char set aside by --solver-type, or SOLVER_TYPE set aside by a --char.
_char_solver_type=0
for _pair in "${EXTRA_CHARS[@]:-}"; do
    case "$_pair" in solver_type=*) _char_solver_type=1;; esac
done
if [ "$_char_solver_type" -eq 1 ] && [ -n "$SOLVER_TYPE" ]; then
    if [ "$_solver_type_flag" -eq 1 ]; then
        echo "NOTE: --solver-type given; ignoring --char solver_type." >&2
    else
        echo "NOTE: --char solver_type given; ignoring SOLVER_TYPE from the environment." >&2
        SOLVER_TYPE=""
    fi
fi
# The MPI the run used: --mpi and --mpi-version (or MPI_IMPLEMENTATION and MPI_VERSION) as given. What is not given
# is read from the mpirun on the PATH, its version only when that mpirun is the MPI the run names: a job's own MPI
# (an application's Intel MPI, or GROMACS's Thread-MPI) is often not the mpirun on the PATH.
_mpiv=""
if command -v mpirun >/dev/null 2>&1; then _mpiv="$(mpirun --version 2>&1)"; fi
_path_mpi=""
if   echo "$_mpiv" | grep -qi "Intel";    then _path_mpi="intelmpi"
elif echo "$_mpiv" | grep -qi "Open MPI"; then _path_mpi="openmpi"
fi
_mpi_named="$MPI_IMPLEMENTATION"
[ -n "$MPI_IMPLEMENTATION" ] || MPI_IMPLEMENTATION="$_path_mpi"
if [ -n "$MPI_VERSION" ]; then
    if ! ( LC_ALL=C; [[ "$MPI_VERSION" =~ ^[0-9][A-Za-z0-9._+-]{0,31}$ ]] ); then
        echo "WARN: mpi-version: '${MPI_VERSION}' is not a version; left out." >&2
        MPI_VERSION=""
    fi
elif [ -n "$_mpiv" ]; then
    _same_mpi=0
    case "$(printf '%s' "$_mpi_named" | LC_ALL=C tr '[:upper:]' '[:lower:]')" in
        "")                                       _same_mpi=1;;
        *intel*|*impi*)                           [ "$_path_mpi" = "intelmpi" ] && _same_mpi=1;;
        *openmpi*|*open-mpi*|*"open mpi"*|*ompi*) [ "$_path_mpi" = "openmpi" ] && _same_mpi=1;;
    esac
    if [ "$_same_mpi" -eq 1 ]; then
        MPI_VERSION="$(printf '%s\n' "$_mpiv" | grep -oE '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -1)"
    else
        echo "NOTE: mpi-version not recorded: the mpirun on the PATH is not the MPI the run names (${_mpi_named}); give --mpi-version." >&2
    fi
fi
LIBFABRIC_VERSION="$(fi_info --version 2>/dev/null | awk '/libfabric:/ {print $2; exit}')"
EFA_VERSION="$(fi_info -p efa -t FI_EP_RDM 2>/dev/null | awk '/version:/ {print $2; exit}')"
# The software stack: CLUSTER_PLATFORM, PC_VERSION, EFA_INSTALLER_VERSION, KERNEL and CUDA_VERSION as given, else
# read on the node: the cluster software (ParallelCluster, or the AWS PCS agent) and its version, the EFA installer's
# version (the efa: entry of libraries is the EFA provider's), the kernel release and the CUDA toolkit's version
# (nvcc's, never the driver's). A given value of another form is left out with a WARN, and the node is not read for
# it; the cluster software and its version go together (set either, and the node is read for neither). A node read
# of another form gives nothing. The node's files are read under RECORDER_SYSROOT (empty but for tests).
_stack_form() {   # _stack_form <field> <value> <regex> <what>: 0 when the value has that form, else 1 and a WARN
    if ( LC_ALL=C; [[ "$2" =~ $3 ]] ); then return 0; fi
    echo "WARN: $1: '$2' is not $4; left out." >&2; return 1
}
_version_form='^[0-9][A-Za-z0-9._+-]{0,31}$'
_kernel_form='^[0-9][A-Za-z0-9._+~-]{0,63}$'
if [ -n "${CLUSTER_PLATFORM}${PC_VERSION}" ]; then
    if [ -n "$CLUSTER_PLATFORM" ]; then
        _stack_form cluster_platform "$CLUSTER_PLATFORM" '^[A-Za-z0-9._-]{1,32}$' "a platform name" || CLUSTER_PLATFORM=""
    fi
    if [ -n "$PC_VERSION" ]; then
        _stack_form pc_version "$PC_VERSION" "$_version_form" "a version" || PC_VERSION=""
    fi
else
    if [ -f "${RECORDER_SYSROOT}/opt/parallelcluster/.bootstrapped" ]; then
        CLUSTER_PLATFORM="ParallelCluster"
        PC_VERSION="$(grep -oE '[0-9]+\.[0-9]+\.[0-9]+' "${RECORDER_SYSROOT}/opt/parallelcluster/.bootstrapped" 2>/dev/null | head -1)"
    elif [ -f "${RECORDER_SYSROOT}/opt/aws/pcs/version" ]; then
        CLUSTER_PLATFORM="PCS"
        PC_VERSION="$(grep -m1 -E '^[[:space:]]*(export[[:space:]]+)?AGENT_VERSION=' "${RECORDER_SYSROOT}/opt/aws/pcs/version" 2>/dev/null \
            | sed -E "s/^[^=]*=//; s/^[\"']//; s/[\"'[:space:]].*$//")"
    fi
    ( LC_ALL=C; [[ "$PC_VERSION" =~ $_version_form ]] ) || PC_VERSION=""
fi
if [ -n "$EFA_INSTALLER_VERSION" ]; then
    _stack_form efa_installer_version "$EFA_INSTALLER_VERSION" "$_version_form" "a version" || EFA_INSTALLER_VERSION=""
else
    EFA_INSTALLER_VERSION="$(grep -oE 'EFA installer version: *[^ ]+' "${RECORDER_SYSROOT}/opt/amazon/efa_installed_packages" 2>/dev/null | awk '{print $NF}' | head -1)"
    ( LC_ALL=C; [[ "$EFA_INSTALLER_VERSION" =~ $_version_form ]] ) || EFA_INSTALLER_VERSION=""
fi
if [ -n "$KERNEL" ]; then
    _stack_form kernel "$KERNEL" "$_kernel_form" "a kernel release" || KERNEL=""
elif [ "$(uname -s 2>/dev/null)" = "Linux" ]; then
    KERNEL="$(uname -r 2>/dev/null)"
    ( LC_ALL=C; [[ "$KERNEL" =~ $_kernel_form ]] ) || KERNEL=""
fi
if [ -n "$CUDA_VERSION" ]; then
    _stack_form cuda_version "$CUDA_VERSION" "$_version_form" "a version" || CUDA_VERSION=""
elif command -v nvcc >/dev/null 2>&1; then
    CUDA_VERSION="$(nvcc --version 2>/dev/null | awk '/release/ {print $(NF-1); exit}' | tr -d ',')"
    ( LC_ALL=C; [[ "$CUDA_VERSION" =~ ^[0-9]+([.][0-9]+)+$ ]] ) || CUDA_VERSION=""
fi
# The placement group and the network nodes. The placement group: PLACEMENT_GROUP as given, else the instance
# metadata's placement/group-name, asked as the instance type is. Only a placement group name counts: a given value
# of another form is left out with a WARN, and the metadata is then not asked. The network nodes: INSTANCE_IDS, the
# run's instances (space-, comma- or newline-separated), described by EC2's DescribeInstanceTopology (at most 100 a
# call), only when the row is put (not with --no-put or --dry-run) and the AWS CLI is on the PATH. Each answer line
# whose first three fields are network node ids is one instance: network_nodes_layer1 to _layer3 count the distinct
# nodes in each field (layer 1 is the top of the network), _layer4 too when every instance's topology has four
# layers, and network_instances_found counts the lines. Otherwise, or when the call fails, a NOTE says why, and the
# row is recorded without them. The NOTE gives the error's code, never its message.
_placement_form='^[A-Za-z0-9._-]{1,255}$'
if [ -n "$PLACEMENT_GROUP" ]; then
    if ! ( LC_ALL=C; [[ "$PLACEMENT_GROUP" =~ $_placement_form ]] ); then
        echo "WARN: placement_group: '${PLACEMENT_GROUP}' is not a placement group name; left out." >&2
        PLACEMENT_GROUP=""
    fi
else
    PLACEMENT_GROUP="$(imds placement/group-name)"
    ( LC_ALL=C; [[ "$PLACEMENT_GROUP" =~ $_placement_form ]] ) || PLACEMENT_GROUP=""
fi
NETWORK_INSTANCES="" NETWORK_LAYER1="" NETWORK_LAYER2="" NETWORK_LAYER3="" NETWORK_LAYER4=""
if [ -n "$INSTANCE_IDS" ]; then
    _ids=() _id_words=() _bad_id=0
    read -r -d '' -a _id_words <<< "${INSTANCE_IDS//,/ }"
    for _id in "${_id_words[@]:-}"; do
        [ -n "$_id" ] || continue
        if ( LC_ALL=C; [[ "$_id" =~ ^i-[0-9a-f]{8,17}$ ]] ); then
            case " ${_ids[*]:-} " in *" $_id "*) ;; *) _ids+=("$_id");; esac
        else
            echo "WARN: instance-ids: '${_id}' is not an instance id; left out." >&2
            _bad_id=1
        fi
    done
    if [ "$_bad_id" -eq 1 ]; then
        echo "NOTE: network nodes not recorded: INSTANCE_IDS holds a value that is not an instance id." >&2
    elif [ "${#_ids[@]}" -eq 0 ]; then
        :   # separators only: as if INSTANCE_IDS were not set
    elif [ "$DRY_RUN" -eq 1 ]; then
        echo "NOTE: network nodes not recorded: --dry-run calls no AWS." >&2
    elif [ "$DO_PUT" = "no" ]; then
        echo "NOTE: network nodes not recorded: --no-put calls no AWS." >&2
    elif ! command -v aws >/dev/null 2>&1; then
        echo "NOTE: network nodes not recorded: no AWS CLI on the PATH." >&2
    else
        # The run's Region when it is a Region name, else the AWS CLI's own.
        _topology_region=""
        if ( LC_ALL=C; [[ "${RUN_REGION:-}" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] ); then _topology_region="$RUN_REGION"; fi
        _topology="" _topology_rc=0
        for (( _i = 0; _i < ${#_ids[@]}; _i += 100 )); do
            # AWS_CLI_SESSION_ID_DISABLED: AWS CLI v2 then writes no session cache under $HOME.
            _answer="$(AWS_CLI_SESSION_ID_DISABLED=true aws ec2 describe-instance-topology ${_topology_region:+--region "$_topology_region"} \
                --instance-ids "${_ids[@]:_i:100}" --query 'Instances[].NetworkNodes' --output text \
                --cli-connect-timeout 5 --cli-read-timeout 10 2>&1)" || { _topology_rc=$?; _topology="$_answer"; break; }
            _topology+="${_answer}"$'\n'
        done
        if [ "$_topology_rc" -ne 0 ]; then
            _code="$(printf '%s\n' "$_topology" | grep -oE 'An error occurred \([A-Za-z0-9.]+\)' | head -1 | sed -E 's/^An error occurred \((.*)\)$/\1/')"
            _hint=""
            case "$_code" in *Unauthorized*|*AccessDenied*) _hint="; the node's role needs ec2:DescribeInstanceTopology";; esac
            echo "NOTE: network nodes not recorded: DescribeInstanceTopology failed (${_code:-exit ${_topology_rc}})${_hint}." >&2
        else
            read -r NETWORK_INSTANCES NETWORK_LAYER1 NETWORK_LAYER2 NETWORK_LAYER3 NETWORK_LAYER4 <<< "$(printf '%s\n' "$_topology" | awk '
                $1 ~ /^nn-[0-9a-f]+$/ && $2 ~ /^nn-[0-9a-f]+$/ && $3 ~ /^nn-[0-9a-f]+$/ {
                    n++; for (l = 1; l <= 3; l++) if (!seen[l, $l]++) c[l]++
                    if ($4 ~ /^nn-[0-9a-f]+$/) { n4++; if (!seen[4, $4]++) c[4]++ }
                }
                END { if (n) printf "%d %d %d %d %s\n", n, c[1], c[2], c[3], (n4 == n ? c[4] : "") }')"
            [ -n "$NETWORK_INSTANCES" ] || echo "NOTE: network nodes not recorded: DescribeInstanceTopology described none of the instances." >&2
        fi
    fi
fi

# --- Timing validity ---------------------------------------------------------
# time_to_solution_seconds is the model's target metric, so it must be a finite
# POSITIVE number. This applies to an explicitly supplied value exactly as much
# as to a derived one: recording 0 or -5 quietly poisons the training set.
is_positive_number() { is_number "$1" && awk -v x="$1" 'BEGIN { exit !(x + 0 > 0) }'; }

if [ -n "$TIME_TO_SOLUTION" ] && ! is_positive_number "$TIME_TO_SOLUTION"; then
    echo "WARN: ignoring --time-to-solution '$TIME_TO_SOLUTION' (must be a number > 0)." >&2
    TIME_TO_SOLUTION=""
fi

# --- Fallback: recover the solve time from the solver output -----------------
# MAPDL writes an "Elapsed Time (sec) = <N>" line near the end of its output.
# Launch scripts that already time the solve should export TIME_TO_SOLUTION
# instead of relying on this.
#
# Timing is only derived from a solve this script can VERIFY completed, because
# a truncated log still carries an intermediate elapsed value that looks
# perfectly valid. The authoritative implementation of these rules is
# ../lib/mapdl-verdict.sh (unit-tested in ../tests); the compact copy below
# keeps this recorder self-contained, which is a deliberate property - it must
# stay runnable as a single copied file.
# The benign pattern is ANCHORED at both ends: a block that carries the expected
# termination text PLUS another genuine failure must NOT count as benign.
#
# This MUST classify identically to ../lib/mapdl-verdict.sh, which is the
# authoritative implementation -- if the two disagree, the same solver output is
# accepted live and rejected on replay (or vice versa). Kept in step deliberately:
# same whitespace normalisation (squeeze, then trim BOTH ends) and the same
# literal-apostrophe possessive. The apostrophe arrives as an awk variable
# because the program body is single-quoted here.
mapdl_unexpected_error_blocks() {   # <file> -> count of non-benign error blocks
    awk -v apos="'" '
      function flush() {
          if (inblk) {
              gsub(/[[:space:]]+/, " ", buf)
              sub(/^[[:space:]]+/, "", buf); sub(/[[:space:]]+$/, "", buf)
              re = "^The number of (iterations|substeps) exceeds [0-9]+(\\. The run is terminated| and the run was terminated) at the user(" apos "|’)s request\\.?$"
              if (buf !~ re) n++
          }
          inblk = 0; buf = ""
      }
      /\*\*\* ERROR \*\*\*/                   { flush(); inblk = 1; next }
      inblk && /^[[:space:]]*$/               { flush(); next }
      inblk && /\*\*\* (WARNING|NOTE) \*\*\*/ { flush(); next }
      inblk && /^[[:space:]]*\*-|^[[:space:]]*\|-/ { flush(); next }
      inblk                                   { buf = buf " " $0; next }
      END { flush(); print n + 0 }
    ' "$1" 2>/dev/null
}

if [ -z "$TIME_TO_SOLUTION" ]; then
    # Include the launcher's own output-<jobid>.log naming, not just output.log.
    _out=""
    for _cand in "$RUN_DIR"/output.log "$RUN_DIR"/output-*.log "$RUN_DIR"/*.out; do
        [ -r "$_cand" ] || continue
        if [ -z "$_out" ] || [ "$_cand" -nt "$_out" ]; then _out="$_cand"; fi
    done
    if [ -n "$_out" ]; then
        if ! grep -q 'RUN COMPLETED' "$_out" 2>/dev/null; then
            echo "NOTE: '$_out' has no 'RUN COMPLETED' marker; not deriving a solve time from" >&2
            echo "      an unverified run. Pass --time-to-solution explicitly if you trust it." >&2
        elif [ "$(mapdl_unexpected_error_blocks "$_out")" -ne 0 ]; then
            echo "NOTE: '$_out' contains unexpected MAPDL error block(s); not deriving a solve" >&2
            echo "      time from a run that did not finish cleanly." >&2
        else
            # Take the number immediately AFTER the '='. MAPDL's summary line ends
            # with a Date field (`... = 600.000   Date = 08/29/2026 |`), so taking
            # the LAST number on the line records the YEAR as the solve time.
            _mln="$(grep -hiE 'Elapsed [Tt]ime *\(sec\)' "$_out" 2>/dev/null | tail -1)"
            if [ -n "$_mln" ]; then
                TIME_TO_SOLUTION="$(printf '%s\n' "$_mln" \
                    | sed -E 's/.*[Ee]lapsed [Tt]ime *\(sec\) *= *(-?[0-9]+(\.[0-9]+)?).*/\1/')"
                if ! is_positive_number "${TIME_TO_SOLUTION:-}"; then
                    echo "NOTE: '$_out' reports a non-positive elapsed time ('${TIME_TO_SOLUTION:-none}'); ignoring it." >&2
                    TIME_TO_SOLUTION=""
                else
                    echo "NOTE: derived time_to_solution_seconds=${TIME_TO_SOLUTION} from ${_out} (verified complete)." >&2
                fi
            fi
        fi
    fi
fi

SOURCE="$(printf '%s' "$SOURCE" | tr -cd '[:alnum:]')"
[ -n "$SOURCE" ] || SOURCE="Community"
[ -n "$TABLE" ]  || TABLE="External_${SOURCE}_${APP_TABLE_SEGMENT}"

errors=0
require() { if [ -z "${2:-}" ]; then echo "ERROR: missing required field: $1" >&2; errors=1; fi; }
require "instance_type (--instance-type)" "$INSTANCE_TYPE"
require "operating_system (--os)"         "$OPERATING_SYSTEM"
require "num_cores (--num-cores)"         "$NUM_CORES"
require "num_instances (--num-nodes)"     "$NUM_INSTANCES"
if [ -z "${MPI_IMPLEMENTATION}${MPI_VERSION}${LIBFABRIC_VERSION}${EFA_VERSION}${ENGINE_VERSION}" ]; then
    echo "ERROR: cannot compose 'libraries' (provide at least --mpi or --version)" >&2; errors=1
fi
if [ "$errors" -ne 0 ]; then echo "Aborting: fill the missing field(s) above. See --help." >&2; exit 1; fi

[ -n "$BENCHMARK_CASE" ]   || echo "NOTE: no --case given; the case/dataset name strongly improves model accuracy." >&2
[ -n "$TIME_TO_SOLUTION" ] || echo "NOTE: no --time-to-solution given; this is the model's primary target metric." >&2
[ -n "$MDOFS" ]            || echo "NOTE: no --mdofs given; model size (millions of DOFs) is a key driver of runtime." >&2

RECORDED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
if [ -z "$RECORD_ID" ]; then
    _jid="${SLURM_JOB_ID:-$RANDOM}"; _case="${BENCHMARK_CASE:-run}"
    RECORD_ID="${APPLICATION}-${SOURCE}-${INSTANCE_TYPE:-na}-${NUM_CORES}c-${_case}-${RECORDED_AT//[:-]/}-${_jid}"
fi

declare -a LIBS=()
[ -n "$MPI_IMPLEMENTATION" ] && LIBS+=("mpi:${MPI_IMPLEMENTATION}")
[ -n "$MPI_VERSION" ]        && LIBS+=("mpi-version:${MPI_VERSION}")
[ -n "$LIBFABRIC_VERSION" ]  && LIBS+=("libfabric:${LIBFABRIC_VERSION}")
[ -n "$EFA_VERSION" ]        && LIBS+=("efa:${EFA_VERSION}")
[ -n "$ENGINE_VERSION" ]     && LIBS+=("mechanical:${ENGINE_VERSION}")
libraries_json=""
for lib in "${LIBS[@]}"; do
    frag="{\"S\": \"$(json_escape "$lib")\"}"
    if [ -z "$libraries_json" ]; then libraries_json="$frag"; else libraries_json="$libraries_json, $frag"; fi
done

add_s "record_id"            "$RECORD_ID"
add_s "application"          "$APPLICATION"
add_s "benchmark_case"       "$BENCHMARK_CASE"
add_s "instance_type"        "$INSTANCE_TYPE"
# A --char region=... given by the caller (not empty) wins: the item holds one region.
_region_char=0
for _pair in "${EXTRA_CHARS[@]:-}"; do case "$_pair" in region=?*) _region_char=1;; esac; done
[ "$_region_char" -eq 1 ] || add_s "region" "$RUN_REGION"
add_s "operating_system"     "$OPERATING_SYSTEM"
# The software stack. A --char or --metric of one of these names given by the caller (not empty) wins: the item
# holds each name once.
_stack_given=" "
for _pair in "${EXTRA_CHARS[@]:-}" "${EXTRA_METRICS[@]:-}"; do case "$_pair" in ?*=?*) _stack_given+="${_pair%%=*} ";; esac; done
case "$_stack_given" in *" cluster_platform "*) ;; *) add_s "cluster_platform" "$CLUSTER_PLATFORM";; esac
case "$_stack_given" in *" pc_version "*) ;; *) add_s "pc_version" "$PC_VERSION";; esac
case "$_stack_given" in *" efa_installer_version "*) ;; *) add_s "efa_installer_version" "$EFA_INSTALLER_VERSION";; esac
case "$_stack_given" in *" kernel "*) ;; *) add_s "kernel" "$KERNEL";; esac
case "$_stack_given" in *" cuda_version "*) ;; *) add_s "cuda_version" "$CUDA_VERSION";; esac
# The placement group and the network nodes. A --char or --metric of one of these names given by the caller (not
# empty) wins: the item holds each name once.
_placement_given=" "
for _pair in "${EXTRA_CHARS[@]:-}" "${EXTRA_METRICS[@]:-}"; do case "$_pair" in ?*=?*) _placement_given+="${_pair%%=*} ";; esac; done
case "$_placement_given" in *" placement_group "*) ;; *) add_s "placement_group" "$PLACEMENT_GROUP";; esac
case "$_placement_given" in *" network_nodes_layer1 "*) ;; *) add_n "network_nodes_layer1" "$NETWORK_LAYER1";; esac
case "$_placement_given" in *" network_nodes_layer2 "*) ;; *) add_n "network_nodes_layer2" "$NETWORK_LAYER2";; esac
case "$_placement_given" in *" network_nodes_layer3 "*) ;; *) add_n "network_nodes_layer3" "$NETWORK_LAYER3";; esac
case "$_placement_given" in *" network_nodes_layer4 "*) ;; *) add_n "network_nodes_layer4" "$NETWORK_LAYER4";; esac
case "$_placement_given" in *" network_instances_found "*) ;; *) add_n "network_instances_found" "$NETWORK_INSTANCES";; esac
add_n "num_cores"            "$NUM_CORES"
# The transparent huge pages setting during the run: --thp-enabled or THP_ENABLED as given, else the bracketed word of
# this node's /sys/kernel/mm/transparent_hugepage/enabled (read under RECORDER_SYSROOT, for tests). Only always,
# madvise or never counts: a given value of another form is left out with a WARN, and the node is then not read for
# it; a file of another form gives nothing. A --char or --metric thp_enabled given by the caller (not empty) wins: the
# item holds the name once.
if [ -n "$THP_ENABLED" ]; then
    case "$THP_ENABLED" in
        always|madvise|never) ;;
        *) echo "WARN: thp_enabled: '${THP_ENABLED}' is not always, madvise or never; left out." >&2; THP_ENABLED="";;
    esac
else
    THP_ENABLED="$(LC_ALL=C sed -n 's/^[^[]*\[\([^]]*\)\].*$/\1/p' "${RECORDER_SYSROOT:-}/sys/kernel/mm/transparent_hugepage/enabled" 2>/dev/null | head -1)"
    case "$THP_ENABLED" in always|madvise|never) ;; *) THP_ENABLED="";; esac
fi
_thp_given=0
for _pair in "${EXTRA_CHARS[@]:-}" "${EXTRA_METRICS[@]:-}"; do case "$_pair" in thp_enabled=?*) _thp_given=1;; esac; done
[ "$_thp_given" -eq 1 ] || add_s "thp_enabled" "$THP_ENABLED"
add_n "num_instances"        "$NUM_INSTANCES"
# Each node's uptime when the timed phase started: --node-uptimes or NODE_UPTIMES_SECONDS as given (commas, spaces
# or newlines between the values), one non-negative number of seconds per node, in the launcher's node order; nothing
# is read on the node. A value of another form, or not one value per node, leaves both fields out, with a WARN. A
# --char or --metric of either name given by the caller (not empty) wins: the item holds each name once.
_uptimes=() _uptime_words=() _uptimes_ok=1
read -r -d '' -a _uptime_words <<< "${NODE_UPTIMES_SECONDS//,/ }"
for _u in "${_uptime_words[@]:-}"; do
    [ -n "$_u" ] || continue
    if ( LC_ALL=C; [[ "$_u" =~ ^[0-9]+([.][0-9]+)?$ ]] ); then
        _uptimes+=("$_u")
    else
        echo "WARN: node_uptimes_seconds: '${_u}' is not a number of seconds; left out, with min_node_uptime_seconds." >&2
        _uptimes_ok=0; break
    fi
done
if [ "$_uptimes_ok" -eq 1 ] && [ "${#_uptimes[@]}" -gt 0 ] \
        && ! { ( LC_ALL=C; [[ "$NUM_INSTANCES" =~ ^[0-9]+$ ]] ) && [ "${#_uptimes[@]}" -eq "$((10#$NUM_INSTANCES))" ]; }; then
    echo "WARN: node_uptimes_seconds: ${#_uptimes[@]} values for ${NUM_INSTANCES} nodes, not one per node; left out, with min_node_uptime_seconds." >&2
    _uptimes_ok=0
fi
_uptime_given=" "
for _pair in "${EXTRA_CHARS[@]:-}" "${EXTRA_METRICS[@]:-}"; do case "$_pair" in ?*=?*) _uptime_given+="${_pair%%=*} ";; esac; done
if [ "$_uptimes_ok" -eq 1 ] && [ "${#_uptimes[@]}" -gt 0 ]; then
    case "$_uptime_given" in
        *" node_uptimes_seconds "*) ;;
        *)  _uptimes_json=""
            for _u in "${_uptimes[@]}"; do _uptimes_json+="${_uptimes_json:+, }{\"N\": \"${_u}\"}"; done
            ITEM_LINES+=("    \"node_uptimes_seconds\": {\"L\": [${_uptimes_json}]}");;
    esac
    case "$_uptime_given" in
        *" min_node_uptime_seconds "*) ;;
        *)  add_n "min_node_uptime_seconds" "$(printf '%s\n' "${_uptimes[@]}" | awk 'NR == 1 || $1 + 0 < m + 0 { m = $1 } END { print m }')";;
    esac
fi
add_n "cores_per_node"       "$CORES_PER_NODE"
add_s "mpi_implementation"   "$MPI_IMPLEMENTATION"
# The pinning the run used: --pinning or PINNING as given; nothing is read on the node. Only a pinning name counts
# (at most 64 letters, digits and ._:,=+-, tested in the C locale): another form is left out. A --char or --metric
# pinning given by the caller (not empty) wins: the item holds the name once.
_pinning_form='^[A-Za-z0-9._:,=+-]{1,64}$'
if [ -n "$PINNING" ] && ! ( LC_ALL=C; [[ "$PINNING" =~ $_pinning_form ]] ); then
    echo "WARN: pinning: '${PINNING}' is not a pinning name; left out." >&2
    PINNING=""
fi
_pinning_given=0
for _pair in "${EXTRA_CHARS[@]:-}" "${EXTRA_METRICS[@]:-}"; do case "$_pair" in pinning=?*) _pinning_given=1;; esac; done
[ "$_pinning_given" -eq 1 ] || add_s "pinning" "$PINNING"
ITEM_LINES+=("    \"libraries\": {\"L\": [$libraries_json]}")
# The fabric the run's MPI used between the nodes, and the bytes the EFA devices sent during the run (summed over the
# nodes): --fabric and --efa-bytes-sent (or FABRIC and EFA_BYTES_SENT) as given; nothing is read on the node. Only a
# fabric name (at most 32 lowercase letters, digits and _;+-, tested in the C locale) and a whole number of bytes
# count: a value of another form is left out, with a WARN. A --char or --metric of either name given by the caller
# (not empty) wins: the item holds each name once.
_fabric_form='^[a-z0-9_;+-]{1,32}$'
if [ -n "$FABRIC" ] && ! ( LC_ALL=C; [[ "$FABRIC" =~ $_fabric_form ]] ); then
    echo "WARN: fabric: '${FABRIC}' is not a fabric name; left out." >&2
    FABRIC=""
fi
if [ -n "$EFA_BYTES_SENT" ] && ! ( LC_ALL=C; [[ "$EFA_BYTES_SENT" =~ ^[0-9]+$ ]] ); then
    echo "WARN: efa_bytes_sent: '${EFA_BYTES_SENT}' is not a whole number of bytes; left out." >&2
    EFA_BYTES_SENT=""
fi
_fabric_given=" "
for _pair in "${EXTRA_CHARS[@]:-}" "${EXTRA_METRICS[@]:-}"; do case "$_pair" in ?*=?*) _fabric_given+="${_pair%%=*} ";; esac; done
case "$_fabric_given" in *" fabric "*) ;; *) add_s "fabric" "$FABRIC";; esac
case "$_fabric_given" in *" efa_bytes_sent "*) ;; *) add_n "efa_bytes_sent" "$EFA_BYTES_SENT";; esac
add_n "time_to_solution_seconds" "$TIME_TO_SOLUTION"
# The jobs running on the cluster when the timed phase started and ended, this one included (every user's, as
# squeue -h -t RUNNING,COMPLETING counts them): --concurrency-at-start and --concurrency-at-end (or
# CONCURRENCY_AT_START and CONCURRENCY_AT_END) as given; nothing is read on the node. Only a whole number counts: a
# value of another form is left out, with a WARN. A --char or --metric of either name given by the caller (not empty)
# wins: the item holds each name once.
if [ -n "$CONCURRENCY_AT_START" ] && ! ( LC_ALL=C; [[ "$CONCURRENCY_AT_START" =~ ^[0-9]+$ ]] ); then
    echo "WARN: concurrency_at_start: '${CONCURRENCY_AT_START}' is not a whole number of jobs; left out." >&2
    CONCURRENCY_AT_START=""
fi
if [ -n "$CONCURRENCY_AT_END" ] && ! ( LC_ALL=C; [[ "$CONCURRENCY_AT_END" =~ ^[0-9]+$ ]] ); then
    echo "WARN: concurrency_at_end: '${CONCURRENCY_AT_END}' is not a whole number of jobs; left out." >&2
    CONCURRENCY_AT_END=""
fi
_concurrency_given=" "
for _pair in "${EXTRA_CHARS[@]:-}" "${EXTRA_METRICS[@]:-}"; do case "$_pair" in ?*=?*) _concurrency_given+="${_pair%%=*} ";; esac; done
case "$_concurrency_given" in *" concurrency_at_start "*) ;; *) add_n "concurrency_at_start" "$CONCURRENCY_AT_START";; esac
case "$_concurrency_given" in *" concurrency_at_end "*) ;; *) add_n "concurrency_at_end" "$CONCURRENCY_AT_END";; esac
add_n "core_solver_rating"     "$CORE_SOLVER_RATING"
add_n "core_solver_speedup"    "$CORE_SOLVER_SPEEDUP"
add_n "core_solver_efficiency" "$CORE_SOLVER_EFFICIENCY"
for pair in "${EXTRA_METRICS[@]:-}"; do [ -n "$pair" ] && add_kv add_n "$pair"; done
add_s "analysis_type"        "$ANALYSIS_TYPE"
# The solver family, one of the five the dataset reads (sparse-direct-symmetric, sparse-direct-nonsymmetric,
# sparse-direct-complex, pcg-iterative, jcg-iterative): the value chosen above (--solver-type, else SOLVER_TYPE), else
# the last --char solver_type given. Another value (unknown, PCG, sparse) is left out, with a WARN, and with none given
# a NOTE says so. A --char scratch_mode=shared (AnsysMechanical.sbatch's word for the shared run directory) is
# recorded as fsx, the dataset's word for FSx for Lustre, when the run directory is on a Lustre file system (findmnt);
# on any other it stays shared. Both pairs are taken out of the --char list below, which then adds neither a second
# solver_type nor the word replaced.
_solver_family="$SOLVER_TYPE"
_kept_chars=()
for _pair in "${EXTRA_CHARS[@]:-}"; do
    case "$_pair" in
        "") ;;
        solver_type=*) [ -n "$SOLVER_TYPE" ] || _solver_family="${_pair#solver_type=}";;
        scratch_mode=shared)
            if [ "$(findmnt -n -o FSTYPE --target "$RUN_DIR" 2>/dev/null | head -1)" = "lustre" ]; then
                _kept_chars+=("scratch_mode=fsx")
            else
                _kept_chars+=("$_pair")
            fi;;
        *) _kept_chars+=("$_pair");;
    esac
done
EXTRA_CHARS=()
for _pair in "${_kept_chars[@]:-}"; do [ -z "$_pair" ] || EXTRA_CHARS+=("$_pair"); done
if [ -z "$_solver_family" ]; then
    echo "NOTE: solver_type not recorded: no solver family given (--solver-type sparse-direct-symmetric, sparse-direct-nonsymmetric, sparse-direct-complex, pcg-iterative or jcg-iterative)." >&2
else
    case "$_solver_family" in
        sparse-direct-symmetric|sparse-direct-nonsymmetric|sparse-direct-complex|pcg-iterative|jcg-iterative)
            add_s "solver_type" "$_solver_family";;
        *) echo "WARN: solver_type: '${_solver_family}' is not one of the solver families (sparse-direct-symmetric, sparse-direct-nonsymmetric, sparse-direct-complex, pcg-iterative, jcg-iterative); left out." >&2;;
    esac
fi
add_s "model_name"           "$MODEL_NAME"
add_n "mdofs"                "$MDOFS"
add_n "num_gpus"             "$NUM_GPUS"
add_s "release"              "$RELEASE"
for pair in "${EXTRA_CHARS[@]:-}"; do
    [ -n "$pair" ] || continue
    # One value per attribute: the solver_type chosen above is already in the item.
    if [ -n "$SOLVER_TYPE" ] && [ "${pair%%=*}" = "solver_type" ]; then continue; fi
    add_kv add_char "$pair"
done
add_s "mechanical_version"   "$ENGINE_VERSION"
add_s "provenance_origin"    "external"
add_s "provenance_source_id" "$SOURCE"
add_s "recorded_at"          "$RECORDED_AT"

ITEM_JSON="{"$'\n'
for i in "${!ITEM_LINES[@]}"; do
    ITEM_JSON+="${ITEM_LINES[$i]}"
    [ "$i" -lt $(( ${#ITEM_LINES[@]} - 1 )) ] && ITEM_JSON+=","
    ITEM_JSON+=$'\n'
done
ITEM_JSON+="}"

if [ "$DRY_RUN" -eq 1 ]; then
    # Banner on stderr so stdout stays pure JSON and can be piped to jq/python.
    echo "# DRY RUN — would write to table '${TABLE}' (region ${REGION}); no file, no AWS." >&2
    echo "$ITEM_JSON"; exit 0
fi

mkdir -p "$OUTDIR"
JSON_FILE="${OUTDIR}/$(printf '%s' "$RECORD_ID" | tr -cd '[:alnum:]._-').json"
printf '%s\n' "$ITEM_JSON" > "$JSON_FILE"
echo "Record written: ${JSON_FILE}"

attempt_put=0
case "$DO_PUT" in
    yes) attempt_put=1;;
    no)  attempt_put=0;;
    auto) attempt_put=1;;
esac
if [ "$attempt_put" -eq 1 ]; then
    if ! command -v aws >/dev/null 2>&1; then
        echo "NOTE: AWS CLI not found; kept JSON only. To share it, attach ${JSON_FILE} to a Benchmark results issue:" >&2
        echo "      https://github.com/aws-samples/hpc-applications/issues/new?template=benchmark-results.yml" >&2
        echo "      The issue is public, and so are the JSON and its file's name: rename a confidential case in both first." >&2; exit 0
    fi
    # Test the command directly rather than a separate `$?` read, so the status
    # cannot be clobbered by anything between the call and the check.
    # AWS_CLI_SESSION_ID_DISABLED: AWS CLI v2 then writes no session cache under $HOME.
    if put_err="$( AWS_CLI_SESSION_ID_DISABLED=true aws dynamodb put-item --region "$REGION" --table-name "$TABLE" \
                       --item "file://${JSON_FILE}" \
                       --condition-expression "attribute_not_exists(record_id)" 2>&1 )"; then
        echo "Stored in DynamoDB: table=${TABLE} record_id=${RECORD_ID}"
    elif [[ "$put_err" == *ConditionalCheckFailedException* ]]; then
        # A row is written once: the table already holds this record_id, and the put changed nothing.
        if [ "$DO_PUT" = "yes" ]; then
            echo "ERROR: ${TABLE} already holds record_id=${RECORD_ID}; nothing was written (a row is written once)." >&2
            exit 1
        fi
        echo "NOTE: ${TABLE} already holds record_id=${RECORD_ID}; nothing was written (a row is written once)." >&2
        echo "      The JSON is kept at ${JSON_FILE}." >&2
    else
        if [ "$DO_PUT" = "yes" ]; then echo "ERROR: put-item failed: ${put_err}" >&2; exit 1; fi
        echo "NOTE: could not write to DynamoDB (expected without write access to the owner's account)." >&2
        echo "      Your result is saved at ${JSON_FILE}. To share it, attach it to a Benchmark results issue:" >&2
        echo "      https://github.com/aws-samples/hpc-applications/issues/new?template=benchmark-results.yml" >&2
        echo "      The issue is public, and so are the JSON and its file's name: rename a confidential case in both first." >&2
    fi
else
    echo "Skipped DynamoDB write (--no-put). JSON saved at ${JSON_FILE}."
fi
exit 0
