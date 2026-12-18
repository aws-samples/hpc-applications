#!/bin/bash
# =============================================================================
# Simcenter STAR-CCM+ -> AI-Powered HPC benchmark contribution recorder
# =============================================================================
# Records one Simcenter STAR-CCM+ benchmark run into the shared AI-Powered HPC
# DynamoDB dataset so it can train the HPC performance-prediction model.
#
# This script is SELF-CONTAINED: it has no dependency on any other file in this
# repository. Copy just this one file to your cluster (or `curl` it) and run it.
#
# It is also SAFE by default:
#   * It ALWAYS writes the record as a local JSON file you can inspect/keep.
#   * It only calls `aws dynamodb put-item` when AWS credentials with write
#     access are available (or you pass --put). With no credentials it just
#     saves the JSON and tells you where it is, so you can share it in a public
#     Benchmark results issue (see apps/BENCHMARK-RECORDERS.md). Nothing fails.
#   * `--dry-run` prints the record to stdout and touches neither disk nor AWS.
#
# ---------------------------------------------------------------------------
# What gets recorded (the canonical schema the model ingests)
# ---------------------------------------------------------------------------
# Required (the run is rejected by the model if any of these is missing):
#   instance_type, operating_system, num_cores, num_instances, libraries
# Strongly recommended (this is what makes the row USEFUL for training):
#   benchmark_case            the case/dataset name (e.g. lemans_poly_17m)
#   time_to_solution_seconds  the -benchmark report's time, or the wall clock
#   mesh_cells_million        mesh size in millions of cells
# Optional but valuable:
#   turbulence_model, solver_type, analysis_type, starccm_version, cores_per_node
#
# The record lands in a DynamoDB table named  External_<Source>_Starccm  in the
# owner's account/region. The ingestion side reads the record by the canonical
# attribute names below, so keep them as they are.
#
# ---------------------------------------------------------------------------
# Quick start
# ---------------------------------------------------------------------------
#   # On a SLURM compute node, right after the solve (auto-detects most fields):
#   ./record-benchmark.sh \
#       --case lemans_poly_17m --mesh-cells-million 17 \
#       --time-to-solution 624 --turbulence-model k-omega-sst \
#       --source AcmeCorp
#
#   # Off-cluster / replaying a result (pass everything explicitly):
#   ./record-benchmark.sh --case civic_104m --mesh-cells-million 104 \
#       --instance-type hpc7a.96xlarge --os "Amazon Linux 2" \
#       --num-cores 192 --num-nodes 2 --mpi openmpi --version 19.04.007 \
#       --time-to-solution 1452 --turbulence-model k-epsilon \
#       --solver-type segregated --source AcmeCorp --dry-run
#
# Run  ./record-benchmark.sh --help  for the full option list.
# =============================================================================

set -uo pipefail

# --- Application identity (do not change) ------------------------------------
readonly APPLICATION="starccm"
readonly APP_TABLE_SEGMENT="Starccm"   # matches Python str.capitalize("starccm")

# --- Defaults ----------------------------------------------------------------
SOURCE="${SOURCE:-Community}"
REGION="${DYNAMODB_REGION:-us-east-1}"
RUN_REGION="${RUN_REGION:-}"
TABLE=""
OUTDIR="${PWD}"
DRY_RUN=0
DO_PUT="auto"           # auto | yes | no

# Canonical fields (may be supplied via flag or environment).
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
ENGINE_VERSION="${STARCCM_VERSION:-}"
TIME_TO_SOLUTION="${TIME_TO_SOLUTION:-}"
BENCHMARK_XML="${BENCHMARK_XML:-}"

# STAR-CCM+ dataset characteristics (env-overridable so a launch script can export them).
DISCIPLINE="CFD"          # always true for STAR-CCM+; override if you must
ANALYSIS_TYPE="${ANALYSIS_TYPE:-}"
TURBULENCE_MODEL="${TURBULENCE_MODEL:-}"
SOLVER_TYPE="${SOLVER_TYPE:-}"
MESH_CELLS_MILLION="${MESH_CELLS_MILLION:-}"

# Directory scanned for the solver .log to recover metrics not passed in
# (defaults to the current dir, which is the run dir when called from a job).
RUN_DIR="${RUN_DIR:-$PWD}"

# Generic extra metrics/characteristics (repeatable --metric/--char name=value).
declare -a EXTRA_METRICS=()
declare -a EXTRA_CHARS=()

usage() {
    # The header comment: line 2 up to the first line that is not a comment.
    awk 'NR == 1 { next } !/^#/ { exit } { print }' "$0" | sed 's/^# \{0,1\}//'
    cat <<'EOF'

OPTIONS
  Identity / destination:
    --source LABEL            Your org/handle, e.g. AcmeCorp (default: Community).
                              Becomes the table suffix External_<LABEL>_Starccm and
                              the record's external provenance. Letters/digits only.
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
    --instance-type TYPE      EC2 instance type (e.g. hpc7a.96xlarge).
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
    --mpi NAME                MPI implementation (e.g. openmpi, intelmpi).
    --mpi-version VER         Version of that MPI (or MPI_VERSION; e.g.
                              2021.18). Without it, read from the mpirun on the
                              PATH when that mpirun is the MPI --mpi names, or
                              --mpi is not given.
    --version VER             STAR-CCM+ version (e.g. 19.04.007).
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
    --case NAME               Benchmark case / dataset id (e.g. lemans_poly_17m).
    --time-to-solution SEC    Wall-clock time; the --benchmark-xml time wins.
    --concurrency-at-start N  Jobs running on the cluster when the timed phase
                              started, this one included (or
                              CONCURRENCY_AT_START; e.g. squeue -h -t
                              RUNNING,COMPLETING | wc -l at the solver's start):
                              a whole number. Not read on the node.
    --concurrency-at-end N    The same when the timed phase ended (or
                              CONCURRENCY_AT_END): a whole number. Not read on
                              the node.
    --mesh-cells-million X    Mesh size in millions of cells.
                              Without it, the cell count of the -benchmark
                              report that BENCHMARK_XML names (its
                              TotalNumberOfCells) / 10^6. That count is also
                              recorded as mesh_cells, whether or not a size is
                              given.
    --turbulence-model M      e.g. k-omega-sst, k-epsilon.
    --solver-type T           segregated | coupled; steady | transient.
    --analysis-type T         steady | transient | RANS | ...
    --discipline D            Defaults to CFD.
    --metric NAME=VALUE       Any extra numeric performance metric (repeatable).
    --char NAME=VALUE         Any extra dataset characteristic (repeatable).
                              Stored as text, but as a number (a plain decimal,
                              such as 12 or 0.5) under mesh_cells_million,
                              pre_iterations, timed_iterations,
                              mpi_ranks_per_node and threads_per_rank, and as
                              true or false (true, false, on, off, yes or no)
                              under preclear; under those names another value is
                              left out, with a WARN.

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
    --run-dir DIR             Dir to scan for the solver .log when metrics aren't
                              supplied (default: current dir). Lets a launch
                              script call the recorder with no arguments.
    --benchmark-xml FILE      The XML report of a STAR-CCM+ -benchmark run (or
                              BENCHMARK_XML); no report is read unless one is
                              named. When it holds one sample, the time is its
                              AverageElapsedTime x NumberOfSampleIterations (the
                              timed iterations, after the pre-iterations), a
                              time given is kept as starccm_wall_seconds, and
                              seconds_per_iteration, timed_iterations,
                              pre_iterations, preclear and
                              benchmark_sample_seconds are recorded with it. A
                              run whose report time is more than 5% from its
                              SampleElapsedTime is not recorded: the recorder
                              prints an ERROR and exits 1, with no JSON, in
                              every mode.
    --out DIR                 Directory for the saved JSON (default: current dir).
    -h, --help                Show this help.
  The record is checked for the Power-on-Demand key before it is printed or
  written: when LM_PROJECT, PODLIC or PODKEY holds a value of 8 characters or
  more and the record holds that value, its JSON-escaped form, a base64 form
  of it or the base64 of LM_PROJECT=<value>, the recorder prints an ERROR
  (never the value) and exits 1, with no JSON, in every mode. With such a
  value and no base64 command, it stops the same way.
EOF
}

# --- Argument parsing --------------------------------------------------------
while [ $# -gt 0 ]; do
    case "$1" in
        --source)             SOURCE="$2"; shift 2;;
        --table)              TABLE="$2"; shift 2;;
        --region)             REGION="$2"; shift 2;;
        --run-region)         RUN_REGION="$2"; shift 2;;
        --id)                 RECORD_ID="$2"; shift 2;;
        --instance-type)      INSTANCE_TYPE="$2"; shift 2;;
        --os)                 OPERATING_SYSTEM="$2"; shift 2;;
        --thp-enabled)        THP_ENABLED="$2"; shift 2;;
        --num-cores)          NUM_CORES="$2"; shift 2;;
        --num-nodes)          NUM_INSTANCES="$2"; shift 2;;
        --node-uptimes)       NODE_UPTIMES_SECONDS="$2"; shift 2;;
        --cores-per-node)     CORES_PER_NODE="$2"; shift 2;;
        --pinning)            PINNING="$2"; shift 2;;
        --mpi)                MPI_IMPLEMENTATION="$2"; shift 2;;
        --mpi-version)        MPI_VERSION="$2"; shift 2;;
        --version)            ENGINE_VERSION="$2"; shift 2;;
        --fabric)             FABRIC="$2"; shift 2;;
        --efa-bytes-sent)     EFA_BYTES_SENT="$2"; shift 2;;
        --case)               BENCHMARK_CASE="$2"; shift 2;;
        --time-to-solution)   TIME_TO_SOLUTION="$2"; shift 2;;
        --concurrency-at-start) CONCURRENCY_AT_START="$2"; shift 2;;
        --concurrency-at-end) CONCURRENCY_AT_END="$2"; shift 2;;
        --mesh-cells-million) MESH_CELLS_MILLION="$2"; shift 2;;
        --turbulence-model)   TURBULENCE_MODEL="$2"; shift 2;;
        --solver-type)        SOLVER_TYPE="$2"; shift 2;;
        --analysis-type)      ANALYSIS_TYPE="$2"; shift 2;;
        --discipline)         DISCIPLINE="$2"; shift 2;;
        --metric)             EXTRA_METRICS+=("$2"); shift 2;;
        --char)               EXTRA_CHARS+=("$2"); shift 2;;
        --put)                DO_PUT="yes"; shift;;
        --no-put)             DO_PUT="no"; shift;;
        --dry-run)            DRY_RUN=1; shift;;
        --run-dir)            RUN_DIR="$2"; shift 2;;
        --benchmark-xml)      BENCHMARK_XML="$2"; shift 2;;
        --out)                OUTDIR="$2"; shift 2;;
        -h|--help)            usage; exit 0;;
        *) echo "ERROR: unknown option '$1' (try --help)" >&2; exit 2;;
    esac
done

# --- Helpers -----------------------------------------------------------------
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
add_s() {
    [ -n "${2:-}" ] || return 0
    ITEM_LINES+=("    \"$1\": {\"S\": \"$(json_escape "$2")\"}")
}
add_n() {
    [ -n "${2:-}" ] || return 0
    if ! is_number "$2"; then
        echo "WARN: ignoring non-numeric value for '$1': '$2'" >&2; return 0
    fi
    ITEM_LINES+=("    \"$1\": {\"N\": \"$2\"}")
}
add_kv() {
    local fn="$1" pair="$2" name="${2%%=*}" val="${2#*=}"
    if [ "$pair" = "$name" ] || [ -z "$name" ]; then
        echo "WARN: ignoring malformed '$pair' (expected name=value)" >&2; return 0
    fi
    "$fn" "$name" "$val"
}
# --char values: text, but a JSON number under a name in NUMBER_CHARS (a plain decimal) and true or false
# under a name in BOOL_CHARS (true, on, yes; false, off, no; any case). Under those names any other value is
# left out, with a WARN.
NUMBER_CHARS="mesh_cells_million pre_iterations timed_iterations mpi_ranks_per_node threads_per_rank"
BOOL_CHARS="preclear"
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

# --- Auto-detect environment (only fills values not already supplied) --------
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
if [ -z "$CORES_PER_NODE" ] && is_number "${NUM_CORES:-}" && is_number "${NUM_INSTANCES:-}" \
        && [ "${NUM_INSTANCES:-0}" -gt 0 ] 2>/dev/null; then
    CORES_PER_NODE=$(( (NUM_CORES / NUM_INSTANCES) + (NUM_CORES % NUM_INSTANCES > 0) ))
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

# --- The -benchmark report: the timed iterations' time -----------------------
# A STAR-CCM+ -benchmark run writes an XML report. It is read only when named (--benchmark-xml FILE or BENCHMARK_XML):
# the launchers run in the submit directory, where an earlier run's report can be. When its <BenchmarkSamples> holds
# one <Sample> with AverageElapsedTime (the seconds per timed iteration), NumberOfSampleIterations and
# SampleElapsedTime above 0, the time is AverageElapsedTime x NumberOfSampleIterations: the timed iterations' time,
# after the pre-iterations, which Siemens's benchmark protocol reports (to three decimals). A time given
# (--time-to-solution or TIME_TO_SOLUTION: the launchers give the wall clock around starccm+) is then kept as
# starccm_wall_seconds, and the sample's values, NumberOfPreSteps and the -preclear argument are recorded with it
# (below). When that time and SampleElapsedTime differ by more than 5% of SampleElapsedTime, the run is not recorded,
# in every mode. awk reads the report in the C locale as one line, each line's carriage return taken off, so its line
# layout does not matter; a value of another form is left out.
_ccm_wall="" _ccm_avg="" _ccm_n="" _ccm_pre="" _ccm_preclear="" _ccm_sample=""
if [ -n "$BENCHMARK_XML" ]; then
    _ccm_report=""
    if [ -f "$BENCHMARK_XML" ] && [ -r "$BENCHMARK_XML" ]; then
        _ccm_report="$(LC_ALL=C awk '
            function tag(t, name,    v) {
                if (!match(t, "<" name "[ >][^<]*</" name ">")) return ""
                v = substr(t, RSTART, RLENGTH); sub(/^<[^>]*>/, "", v); sub(/<.*$/, "", v)
                gsub(/^[ \t]+|[ \t]+$/, "", v); return v
            }
            function above0(v) { return (v ~ /^[0-9]+([.][0-9]+)?$/ && v + 0 > 0) ? v : "-" }
            { sub(/\r$/, ""); s = s " " $0 }
            END {
                n = 0; t = ""; b = index(s, "<BenchmarkSamples"); e = index(s, "</BenchmarkSamples>")
                if (b && e > b) {
                    t = substr(s, b, e - b); u = t
                    while (match(u, /<Sample[ >]/)) { n++; u = substr(u, RSTART + RLENGTH) }
                }
                i = tag(t, "NumberOfSampleIterations"); i = (i ~ /^[0-9]+$/ && i + 0 > 0) ? i + 0 : "-"
                p = tag(t, "NumberOfPreSteps"); p = (p ~ /^[0-9]+$/) ? p + 0 : "-"
                c = "-"
                if (match(s, /<argument[^>]*key="-preclear"[^>]*>/)) {
                    a = substr(s, RSTART, RLENGTH)
                    if (match(a, /value="[^"]*"/)) c = tolower(substr(a, RSTART + 7, RLENGTH - 8))
                    if (c != "true" && c != "false") c = "-"
                }
                print n, above0(tag(t, "AverageElapsedTime")), i, above0(tag(t, "SampleElapsedTime")), p, c
            }' "$BENCHMARK_XML" 2>/dev/null)"
    fi
    read -r _ccm_s _ccm_a _ccm_i _ccm_e _ccm_p _ccm_c <<< "$_ccm_report"
    if [ -z "$_ccm_report" ]; then
        echo "NOTE: timed_iterations not recorded: ${BENCHMARK_XML} cannot be read." >&2
    elif [ "$_ccm_s" -gt 1 ]; then
        echo "NOTE: timed_iterations not recorded: ${BENCHMARK_XML} holds ${_ccm_s} samples, not one." >&2
    elif [ "$_ccm_a" = "-" ] || [ "$_ccm_i" = "-" ] || [ "$_ccm_e" = "-" ]; then
        echo "NOTE: timed_iterations not recorded: ${BENCHMARK_XML} holds no sample with AverageElapsedTime," \
             "NumberOfSampleIterations and SampleElapsedTime above 0." >&2
    else
        read -r _ccm_time _ccm_avg _ccm_sample _ccm_gate <<< "$(LC_ALL=C awk -v a="$_ccm_a" -v n="$_ccm_i" \
                -v s="$_ccm_e" '
            function plain(x, f,    v) { v = sprintf(f, x); sub(/0+$/, "", v); sub(/[.]$/, "", v); return v }
            BEGIN {
                d = a * n - s; if (d < 0) d = -d
                print plain(a * n, "%.3f"), plain(a, "%.6f"), plain(s, "%.3f"), (d > 0.05 * s ? "far" : "near")
            }')"
        if [ "$_ccm_gate" != "near" ]; then
            echo "ERROR: ${BENCHMARK_XML}: AverageElapsedTime x NumberOfSampleIterations (${_ccm_time} s) and" \
                 "SampleElapsedTime (${_ccm_sample} s) differ by more than 5%; nothing recorded." >&2
            exit 1
        fi
        _ccm_wall="$TIME_TO_SOLUTION"
        TIME_TO_SOLUTION="$_ccm_time"
        _ccm_n="$_ccm_i"
        [ "$_ccm_p" = "-" ] || _ccm_pre="$_ccm_p"
        [ "$_ccm_c" = "-" ] || _ccm_preclear="$_ccm_c"
    fi
fi
# --- Fallback: recover STAR-CCM+ result metrics from the solver .log ---------
# Conservative by design. STAR-CCM+ batch logs report elapsed time positionally
# inside the residual table (a "Total Solver Elapsed Time (hr)" COLUMN whose
# repeating header line lists column names, not a value), so a plain text match
# would wrongly pick up a header token. We therefore only accept a genuine
# labelled summary of the form "... Elapsed Time ... : <number>" and skip the
# residual-table header/monitor lines. It runs only when neither the caller nor
# the -benchmark report (above) gave a time; it stays silent otherwise.
if [ -z "$TIME_TO_SOLUTION" ]; then
    _ccmln="$(grep -rhiE 'elapsed time' "$RUN_DIR"/*.log 2>/dev/null \
             | grep -viE 'Iteration|Continuity|momentum|per Time Step|Monitor' \
             | grep -E ':[[:space:]]*[0-9]' | tail -1)"
    if [ -n "$_ccmln" ]; then
        TIME_TO_SOLUTION="$(printf '%s\n' "$_ccmln" | grep -oE '[0-9]+(\.[0-9]+)?' | tail -1)"
    fi
fi
# The mesh's cell count, from the -benchmark report that BENCHMARK_XML names: its <TotalNumberOfCells>, a positive
# whole number, recorded as mesh_cells (below) and, when no mesh size was given (--mesh-cells-million or
# MESH_CELLS_MILLION), as mesh_cells_million, the count / 10^6 (to six decimals). A report that cannot be read, or that
# holds no count of that form, gives neither. awk reads it in the C locale as one line, each line's carriage return
# taken off.
_cells=""
if [ -n "${BENCHMARK_XML:-}" ] && [ -f "$BENCHMARK_XML" ] && [ -r "$BENCHMARK_XML" ]; then
    _cells="$(LC_ALL=C awk '{ sub(/\r$/, ""); s = s " " $0 }
        END {
            if (!match(s, /<TotalNumberOfCells[ >][^<]*<\/TotalNumberOfCells>/)) exit
            v = substr(s, RSTART, RLENGTH); sub(/^<[^>]*>/, "", v); sub(/<.*$/, "", v); gsub(/^[ \t]+|[ \t]+$/, "", v)
            if (v ~ /^[1-9][0-9]*$/) print v
        }' "$BENCHMARK_XML" 2>/dev/null)"
fi
if [ -n "$_cells" ] && [ -z "$MESH_CELLS_MILLION" ]; then
    MESH_CELLS_MILLION="$(LC_ALL=C awk -v c="$_cells" 'BEGIN { v = sprintf("%.6f", c / 1000000); sub(/0+$/, "", v)
        sub(/[.]$/, "", v); print v }')"
fi

# --- Normalize source + table ------------------------------------------------
SOURCE="$(printf '%s' "$SOURCE" | tr -cd '[:alnum:]')"
[ -n "$SOURCE" ] || SOURCE="Community"
[ -n "$TABLE" ]  || TABLE="External_${SOURCE}_${APP_TABLE_SEGMENT}"

# --- Validate required fields ------------------------------------------------
errors=0
require() { if [ -z "${2:-}" ]; then echo "ERROR: missing required field: $1" >&2; errors=1; fi; }
require "instance_type (--instance-type)" "$INSTANCE_TYPE"
require "operating_system (--os)"         "$OPERATING_SYSTEM"
require "num_cores (--num-cores)"         "$NUM_CORES"
require "num_instances (--num-nodes)"     "$NUM_INSTANCES"
if [ -z "${MPI_IMPLEMENTATION}${MPI_VERSION}${LIBFABRIC_VERSION}${EFA_VERSION}${ENGINE_VERSION}" ]; then
    echo "ERROR: cannot compose 'libraries' (provide at least --mpi or --version)" >&2
    errors=1
fi
if [ "$errors" -ne 0 ]; then
    echo "Aborting: fill the missing field(s) above. See --help." >&2
    exit 1
fi

[ -n "$BENCHMARK_CASE" ]     || echo "NOTE: no --case given; the case/dataset name strongly improves model accuracy." >&2
[ -n "$TIME_TO_SOLUTION" ]   || echo "NOTE: no --time-to-solution given; this is the model's primary target metric." >&2
[ -n "$MESH_CELLS_MILLION" ] || echo "NOTE: no --mesh-cells-million given; mesh size is a key driver of runtime." >&2

# --- Identity / timestamps ---------------------------------------------------
RECORDED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
if [ -z "$RECORD_ID" ]; then
    _jid="${SLURM_JOB_ID:-$RANDOM}"
    _case="${BENCHMARK_CASE:-run}"
    RECORD_ID="${APPLICATION}-${SOURCE}-${INSTANCE_TYPE:-na}-${NUM_CORES}c-${_case}-${RECORDED_AT//[:-]/}-${_jid}"
fi

# --- Build the libraries list ------------------------------------------------
declare -a LIBS=()
[ -n "$MPI_IMPLEMENTATION" ] && LIBS+=("mpi:${MPI_IMPLEMENTATION}")
[ -n "$MPI_VERSION" ]        && LIBS+=("mpi-version:${MPI_VERSION}")
[ -n "$LIBFABRIC_VERSION" ]  && LIBS+=("libfabric:${LIBFABRIC_VERSION}")
[ -n "$EFA_VERSION" ]        && LIBS+=("efa:${EFA_VERSION}")
[ -n "$ENGINE_VERSION" ]     && LIBS+=("starccm:${ENGINE_VERSION}")
libraries_json=""
for lib in "${LIBS[@]}"; do
    frag="{\"S\": \"$(json_escape "$lib")\"}"
    if [ -z "$libraries_json" ]; then libraries_json="$frag"; else libraries_json="$libraries_json, $frag"; fi
done

# --- Assemble the canonical DynamoDB item ------------------------------------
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
# Performance metrics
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
for pair in "${EXTRA_METRICS[@]:-}"; do [ -n "$pair" ] && add_kv add_n "$pair"; done
# Dataset characteristics
add_s "discipline"           "$DISCIPLINE"
# The -benchmark report's values (read above), each unless a --char or --metric of its name given by the caller (not
# empty) wins: the item holds each name once. preclear is a boolean.
_ccm_given=" "
for _pair in "${EXTRA_CHARS[@]:-}" "${EXTRA_METRICS[@]:-}"; do case "$_pair" in ?*=?*) _ccm_given+="${_pair%%=*} ";; esac; done
for _ccm_pair in "seconds_per_iteration:$_ccm_avg" "timed_iterations:$_ccm_n" "pre_iterations:$_ccm_pre" \
        "benchmark_sample_seconds:$_ccm_sample" "starccm_wall_seconds:$_ccm_wall"; do
    _ccm_name="${_ccm_pair%%:*}" _ccm_value="${_ccm_pair#*:}"
    case "$_ccm_given" in *" ${_ccm_name} "*) continue;; esac
    add_n "$_ccm_name" "$_ccm_value"
done
case "$_ccm_given" in
    *" preclear "*) ;;
    *) [ -z "$_ccm_preclear" ] || ITEM_LINES+=("    \"preclear\": {\"BOOL\": ${_ccm_preclear}}");;
esac
add_s "analysis_type"        "$ANALYSIS_TYPE"
add_s "turbulence_model"     "$TURBULENCE_MODEL"
add_s "solver_type"          "$SOLVER_TYPE"
# The report's cell count (read above), unless a --char or --metric mesh_cells given by the caller (not empty) wins:
# the item holds the name once.
_cells_given=" "
for _pair in "${EXTRA_CHARS[@]:-}" "${EXTRA_METRICS[@]:-}"; do case "$_pair" in ?*=?*) _cells_given+="${_pair%%=*} ";; esac; done
case "$_cells_given" in *" mesh_cells "*) ;; *) add_n "mesh_cells" "$_cells";; esac
add_n "mesh_cells_million"   "$MESH_CELLS_MILLION"
for pair in "${EXTRA_CHARS[@]:-}"; do [ -n "$pair" ] && add_kv add_char "$pair"; done
# Application-specific setting (STAR-CCM+ version is an ingested extra attribute)
add_s "starccm_version"      "$ENGINE_VERSION"
# Provenance (tags this row as an external contribution from <source>)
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
# The Power-on-Demand key never goes into the record, which may be attached to a public issue: the launchers give
# STAR-CCM+ the key in LM_PROJECT, set from PODKEY, which they take from PODLIC, -l or Parameter Store. For each of the
# three whose value has 8 characters or more (LM_PROJECT can also hold a short FlexNet project name; a PoD key is
# longer), the item must not hold the value, its JSON-escaped form, its base64 at any of the three byte alignments (the
# part that does not depend on the bytes around it, kept when it has 8 characters or more) or the base64 of
# LM_PROJECT=<value> without its padding, as STAR-CCM+'s -xencoded-env forwards the environment. Else nothing is
# recorded, in every mode, and the value is never printed. With such a value and no base64 command, the base64 forms
# cannot be checked, and the recorder stops the same way. xtrace is off while the check runs, so bash -x prints no key.
case "$-" in *x*) _pod_xtrace=1; set +x;; *) _pod_xtrace="";; esac
for _pod_var in LM_PROJECT PODLIC PODKEY; do
    _pod_key="${!_pod_var:-}"
    [ "${#_pod_key}" -ge 8 ] || continue
    _pod_forms=("$_pod_key" "$(json_escape "$_pod_key")")
    if command -v base64 >/dev/null 2>&1; then
        _pod_bytes="$(printf '%s' "$_pod_key" | wc -c)"
        for _pod_off in 0 1 2; do
            case "$_pod_off" in
                0) _pod_enc="$(printf '%s' "$_pod_key" | base64 | tr -d '\n')";;
                1) _pod_enc="$(printf '\0%s' "$_pod_key" | base64 | tr -d '\n')";;
                2) _pod_enc="$(printf '\0\0%s' "$_pod_key" | base64 | tr -d '\n')";;
            esac
            _pod_start=0
            [ "$_pod_off" -eq 0 ] || _pod_start=4
            _pod_end=$(( 4 * ((_pod_off + _pod_bytes) / 3) ))
            if [ $(( _pod_end - _pod_start )) -ge 8 ]; then
                _pod_forms+=("${_pod_enc:_pod_start:_pod_end-_pod_start}")
            fi
        done
        _pod_enc="$(printf 'LM_PROJECT=%s' "$_pod_key" | base64 | tr -d '\n')"
        _pod_forms+=("${_pod_enc%%=*}")
    fi
    for _pod_form in "${_pod_forms[@]}"; do
        case "$ITEM_JSON" in
            *"$_pod_form"*)
                echo "ERROR: the record holds the value of ${_pod_var} (the PoD key) or a base64 form of it;" \
                     "nothing recorded." >&2
                exit 1;;
        esac
    done
    if ! command -v base64 >/dev/null 2>&1; then
        echo "ERROR: ${_pod_var} holds a value and there is no base64 command to check the record for its base64" \
             "forms; nothing recorded." >&2
        exit 1
    fi
done
[ -z "$_pod_xtrace" ] || set -x

# --- Output ------------------------------------------------------------------
if [ "$DRY_RUN" -eq 1 ]; then
    echo "# DRY RUN — would write to table '${TABLE}' (region ${REGION}); no file, no AWS."
    echo "$ITEM_JSON"
    exit 0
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
        echo "      The issue is public, and so are the JSON and its file's name: rename a confidential case in both first." >&2
        exit 0
    fi
    # AWS_CLI_SESSION_ID_DISABLED: AWS CLI v2 then writes no session cache under $HOME.
    put_err="$( AWS_CLI_SESSION_ID_DISABLED=true aws dynamodb put-item --region "$REGION" --table-name "$TABLE" \
                    --item "file://${JSON_FILE}" \
                    --condition-expression "attribute_not_exists(record_id)" 2>&1 )"
    if [ $? -eq 0 ]; then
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
        if [ "$DO_PUT" = "yes" ]; then
            echo "ERROR: put-item failed: ${put_err}" >&2
            exit 1
        fi
        echo "NOTE: could not write to DynamoDB (this is expected without write access to the owner's account)." >&2
        echo "      Your result is saved at ${JSON_FILE}. To share it, attach it to a Benchmark results issue:" >&2
        echo "      https://github.com/aws-samples/hpc-applications/issues/new?template=benchmark-results.yml" >&2
        echo "      The issue is public, and so are the JSON and its file's name: rename a confidential case in both first." >&2
    fi
else
    echo "Skipped DynamoDB write (--no-put). JSON saved at ${JSON_FILE}."
fi
exit 0
