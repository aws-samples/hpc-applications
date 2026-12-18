#!/bin/bash
# =============================================================================
# Ansys Fluent -> AI-Powered HPC benchmark contribution recorder
# =============================================================================
# Records one Ansys Fluent benchmark run into the shared AI-Powered HPC DynamoDB
# dataset so it can train the HPC performance-prediction model.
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
#   benchmark_case            the dataset/case name (e.g. f1_racecar_140m)
#   time_to_solution_seconds  total solver wall-clock time (the model's target).
#                             If you omit it but pass --time-per-iteration and
#                             --num-iterations, it is computed (per-iter x iters).
#   num_cells_million         the case's published mesh size, in millions of cells
# Optional but valuable:
#   solver_rating, solver_speed, time_per_iteration_seconds, num_iterations,
#   turbulence_model, solver_type, analysis_type, cell_type, fluent_version
#   mesh_cells                the mesh's own cell count, from the 2026R1 harness's transcript
#                             ("Cell count = N", the count its MIUPS is computed on), when the
#                             MIUPS used is that transcript's (read from it, or given and equal
#                             to its line); the time per iteration is N / 1e6 / MIUPS, else
#                             num_cells_million / MIUPS
#
# The record lands in a DynamoDB table named  External_<Source>_Fluent  in the
# owner's account/region. The ingestion side reads the record by the canonical
# attribute names below, so keep them as they are.
#
# Fluent reports per-iteration timing in the solver .out/.trn:
#   "Solver wall time per iteration" -> --time-per-iteration
#   "Solver rating"                  -> --solver-rating
#   "Solver speed"                   -> --solver-speed
# The standard Fluent benchmarks run a fixed iteration count (--num-iterations);
# total solve time = per-iteration x iterations.
#
# ---------------------------------------------------------------------------
# Quick start
# ---------------------------------------------------------------------------
#   # On a SLURM compute node, right after the solve (auto-detects most fields):
#   ./record-benchmark.sh \
#       --case f1_racecar_140m --num-cells-million 140 \
#       --time-per-iteration 0.42 --num-iterations 25 \
#       --solver-rating 2057 --source AcmeCorp
#
#   # Off-cluster / replaying a result (pass everything explicitly):
#   ./record-benchmark.sh --case aircraft_wing_14m --num-cells-million 14 \
#       --instance-type hpc7a.96xlarge --os "Amazon Linux 2" \
#       --num-cores 192 --num-nodes 2 --mpi intelmpi --version 2024R2 \
#       --time-to-solution 437 --turbulence-model k-omega-sst \
#       --solver-type steady-pressure-based --source AcmeCorp --dry-run
#
# Run  ./record-benchmark.sh --help  for the full option list.
# =============================================================================

set -uo pipefail

# --- Application identity (do not change) ------------------------------------
readonly APPLICATION="fluent"
readonly APP_TABLE_SEGMENT="Fluent"   # matches Python str.capitalize("fluent")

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
ENGINE_VERSION="${FLUENT_VERSION:-}"

# Fluent performance metrics (env-overridable so a launch script can export them).
TIME_TO_SOLUTION="${TIME_TO_SOLUTION:-}"
TIME_PER_ITERATION="${TIME_PER_ITERATION:-}"
SOLVER_RATING="${SOLVER_RATING:-}"
SOLVER_SPEED="${SOLVER_SPEED:-}"
# New 2026R1 benchmark harness (fluent_benchmark_gpu.py) metrics.
MIUPS="${MIUPS:-}"                       # Million Cell Iterations per Wall Second
CASE_READ_SECONDS="${CASE_READ_SECONDS:-}"
DATA_READ_SECONDS="${DATA_READ_SECONDS:-}"
BENCHMARK_METHOD="${BENCHMARK_METHOD:-}" # fluent_benchmark_harness | fluentbench
SOLVER_MODE="${SOLVER_MODE:-}"           # cpu | gpu
TRANSCRIPT="${TRANSCRIPT:-}"             # the harness's transcript of the run (--transcript)

# Fluent dataset characteristics (also env-overridable).
DISCIPLINE="CFD"          # always true for Fluent; override if you must
NUM_CELLS_MILLION="${NUM_CELLS_MILLION:-}"
MESH_CELLS=""             # read from the 2026R1 harness's transcript only
NUM_ITERATIONS="${NUM_ITERATIONS:-}"
TURBULENCE_MODEL="${TURBULENCE_MODEL:-}"
SOLVER_TYPE="${SOLVER_TYPE:-}"
ANALYSIS_TYPE="${ANALYSIS_TYPE:-}"
CELL_TYPE="${CELL_TYPE:-}"

# Directory scanned for the solver log to recover metrics not passed in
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
                              Becomes the table suffix External_<LABEL>_Fluent and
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
    --mpi NAME                MPI implementation (e.g. intelmpi, openmpi).
    --mpi-version VER         Version of that MPI (or MPI_VERSION; e.g.
                              2021.18). Without it, read from the mpirun on the
                              PATH when that mpirun is the MPI --mpi names, or
                              --mpi is not given.
    --version VER             Fluent version (e.g. 2024R2).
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
    --case NAME               Benchmark case / dataset id (e.g. f1_racecar_140m).
    --time-to-solution SEC    Total solver wall-clock seconds (the model target).
    --concurrency-at-start N  Jobs running on the cluster when the timed phase
                              started, this one included (or
                              CONCURRENCY_AT_START; e.g. squeue -h -t
                              RUNNING,COMPLETING | wc -l at the solver's start):
                              a whole number. Not read on the node.
    --concurrency-at-end N    The same when the timed phase ended (or
                              CONCURRENCY_AT_END): a whole number. Not read on
                              the node.
    --time-per-iteration SEC  Solver wall time per iteration (Fluent .out).
    --num-iterations N        Iterations run (computes total = per-iter x iters).
                              With --char timed_iterations=N (the iterations the
                              harness timed: a transient case's time steps run
                              several iterations each), the total is per-iter x
                              that count.
    --solver-rating X         Fluent "Solver rating" (classic fluentbench.pl).
    --solver-speed X          Fluent "Solver speed" (classic fluentbench.pl).
    --miups X                 Million Cell Iterations per Wall Second (2026R1
                              fluent_benchmark_gpu.py harness; higher is faster).
    --case-read SEC           Avg wall-clock time to read the case (2026R1).
    --data-read SEC           Avg wall-clock time to read the data (2026R1).
    --benchmark-method M      fluent_benchmark_harness (2026R1) | fluentbench.
    --solver-mode M           cpu | gpu (which Fluent solver was benchmarked).
    --num-cells-million X     The case's published mesh size, in millions of cells.
                              With MIUPS, the time per iteration is X / MIUPS only
                              when no transcript gives the mesh's "Cell count = N"
                              (a transcript that prints the MIUPS used).
    --turbulence-model M      e.g. k-omega-sst, k-epsilon-realizable.
    --solver-type T           steady|transient; pressure-/density-based; coupled/segregated.
    --analysis-type T         steady | transient | RANS | ...
    --cell-type T             e.g. polyhedral, hex, tet.
    --metric NAME=VALUE       Any extra numeric performance metric (repeatable).
    --char NAME=VALUE         Any extra dataset characteristic (repeatable).
                              Stored as text, but as a number (a plain decimal,
                              such as 12 or 0.5) under mesh_cells_million,
                              num_cells_million, num_gpus, num_iterations,
                              warmup_iterations and timed_iterations; under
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
    --run-dir DIR             Dir to scan for the solver log when metrics aren't
                              supplied (default: current dir). Lets a launch
                              script call the recorder with no arguments.
    --transcript FILE         The 2026R1 harness's transcript of the run, to read
                              MIUPS, the mesh's cell count, the read times, the
                              case and the method from (the 2026R1 launch scripts
                              pass the one they checked). Default: the last
                              <case>-<cores>.trn of the case and core count, in the
                              run dir or its working/<tag>/transcript/, that
                              prints the harness's MIUPS line; never Fluent's own
                              session transcript, fluent-<date>-<time>-<pid>.trn.
    --out DIR                 Directory for the saved JSON (default: current dir).
    -h, --help                Show this help.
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
        --time-per-iteration) TIME_PER_ITERATION="$2"; shift 2;;
        --num-iterations)     NUM_ITERATIONS="$2"; shift 2;;
        --solver-rating)      SOLVER_RATING="$2"; shift 2;;
        --solver-speed)       SOLVER_SPEED="$2"; shift 2;;
        --miups)              MIUPS="$2"; shift 2;;
        --case-read)          CASE_READ_SECONDS="$2"; shift 2;;
        --data-read)          DATA_READ_SECONDS="$2"; shift 2;;
        --benchmark-method)   BENCHMARK_METHOD="$2"; shift 2;;
        --solver-mode)        SOLVER_MODE="$2"; shift 2;;
        --num-cells-million)  NUM_CELLS_MILLION="$2"; shift 2;;
        --turbulence-model)   TURBULENCE_MODEL="$2"; shift 2;;
        --solver-type)        SOLVER_TYPE="$2"; shift 2;;
        --analysis-type)      ANALYSIS_TYPE="$2"; shift 2;;
        --cell-type)          CELL_TYPE="$2"; shift 2;;
        --metric)             EXTRA_METRICS+=("$2"); shift 2;;
        --char)               EXTRA_CHARS+=("$2"); shift 2;;
        --put)                DO_PUT="yes"; shift;;
        --no-put)             DO_PUT="no"; shift;;
        --dry-run)            DRY_RUN=1; shift;;
        --run-dir)            RUN_DIR="$2"; shift 2;;
        --transcript)         TRANSCRIPT="$2"; shift 2;;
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

# transcript_cell_count <transcript>: the mesh's own cell count, from the 2026R1
# harness's "Cell count = N" line (its print of number-of-cells, the count its MIUPS
# is computed on), or nothing. N must be a positive integer (as Fluent prints one: no
# sign, no leading zero), and every such line of the transcript must give the same N.
# Lines that only mention it (the journal's echo of the print, the partition table)
# do not start with "Cell count =". awk reads the file on its standard input: given
# as an argument, a relative path such as run=1/... would be an assignment to awk.
transcript_cell_count() {
    LC_ALL=C awk '
        /^Cell count[[:space:]]*=/ {
            v = $0; sub(/^Cell count[[:space:]]*=[[:space:]]*/, "", v); sub(/[[:space:]]+$/, "", v)
            if (v !~ /^[1-9][0-9]*$/) bad = 1
            else if (n == "") n = v
            else if (v != n) bad = 1
        }
        END { if (!bad && n != "") print n }' 2>/dev/null < "$1"
}

json_escape() { local s="${1//\\/\\\\}"; printf '%s' "${s//\"/\\\"}"; }

is_number() { [[ "$1" =~ ^-?[0-9]+([.][0-9]+)?$ ]]; }

# same_number <a> <b>: true when both are numbers (is_number) of the same value (13.65, 13.650).
same_number() {
    is_number "$1" && is_number "$2" && LC_ALL=C awk -v a="$1" -v b="$2" 'BEGIN { exit !(a + 0 == b + 0) }'
}

# harness_transcript <dir>: the 2026R1 harness's transcript of the case and core count
# in <dir>, or nothing: the last <case>-<cores>.trn (of the case and core count given,
# when they are) at its top level, then under its working/<tag>/transcript/, that is a
# file, not a link, and prints the harness's "Million Cell Iteration Per Wall Second ="
# line: the one the 2026R1 launch scripts check, whose MIUPS an older launch script
# passes too, so that the MIUPS and the count come from one transcript. So never
# Fluent's own session transcript (fluent-<date>-<time>-<pid>.trn), fluentbench.pl's
# <case>-<cores>.trn (it prints no MIUPS), a link to a file shipped with the dataset,
# or a .trn anywhere else in <dir>.
harness_transcript() {
    local f name case_part cores_part last=""
    for f in "$1"/*.trn "$1"/working/*/transcript/*.trn; do
        name="${f##*/}"
        [[ "$name" =~ ^(.+)-([0-9]+)\.trn$ ]] || continue
        case_part="${BASH_REMATCH[1]}"; cores_part="${BASH_REMATCH[2]}"
        [[ "$name" =~ ^fluent-[0-9]{8}-[0-9]{6}-[0-9]+\.trn$ ]] && continue
        [ -z "$BENCHMARK_CASE" ] || [ "$case_part" = "$BENCHMARK_CASE" ] || continue
        [[ ! "$NUM_CORES" =~ ^[0-9]+$ ]] || [ "$cores_part" = "$NUM_CORES" ] || continue
        { [ -f "$f" ] && [ ! -L "$f" ]; } || continue
        grep -q '^Million Cell Iteration Per Wall Second[[:space:]]*=' "$f" 2>/dev/null || continue
        last="$f"
    done
    printf '%s' "$last"
}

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
NUMBER_CHARS="mesh_cells_million num_cells_million num_gpus num_iterations warmup_iterations timed_iterations"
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

# --- Fallback: recover Fluent result metrics from the solver log -------------
# When a value wasn't supplied (flag or env), parse it from the Fluent solver
# output in RUN_DIR, using the same patterns as Utils/record-results. This lets
# the recorder run with no arguments when called at the end of a benchmark job.
# Classic harness (fluentbench.pl): per-iteration timing in the solver .out/.trn.
if ls "$RUN_DIR"/*.out >/dev/null 2>&1; then
    [ -n "$TIME_PER_ITERATION" ] || TIME_PER_ITERATION="$(grep -h 'Solver wall time per iteration' "$RUN_DIR"/*.out 2>/dev/null | awk '{print $7}' | head -1)"
    [ -n "$SOLVER_SPEED" ]       || SOLVER_SPEED="$(grep -h 'Solver speed' "$RUN_DIR"/*.out 2>/dev/null | awk '{print $4}' | head -1)"
    [ -n "$SOLVER_RATING" ]      || SOLVER_RATING="$(grep -h 'Solver rating' "$RUN_DIR"/*.out 2>/dev/null | awk '{print $4}' | head -1)"
fi

# New 2026R1 harness (fluent_benchmark_gpu.py): its transcript of a case and core
# count, <case>-<cores>.trn under working/<tag>/transcript/, carries "Million Cell
# Iteration Per Wall Second = <MIUPS>", the mesh's "Cell count = N" and the case/data
# read wall times. They, the case and the method come from that transcript only:
# TRANSCRIPT (the 2026R1 launch scripts pass the one they checked), or else the one
# harness_transcript finds in RUN_DIR. Never from Fluent's own session transcript or
# fluentbench.pl's, which a run directory can hold too.
_trn=""
if [ -n "$TRANSCRIPT" ]; then
    if [ -f "$TRANSCRIPT" ] && [ -r "$TRANSCRIPT" ]; then
        _trn="$TRANSCRIPT"
    else
        echo "WARN: ignoring TRANSCRIPT '${TRANSCRIPT}': not a readable file, so no transcript is read." >&2
    fi
else
    _trn="$(harness_transcript "$RUN_DIR")"
fi
if [ -n "$_trn" ]; then
    _trn_miups="$(grep -h 'Million Cell Iteration Per Wall Second' "$_trn" 2>/dev/null | tail -1 | sed -E 's/.*=[[:space:]]*//' | awk '{print $1}')"
    [ -n "$MIUPS" ]             || MIUPS="$_trn_miups"
    # The transcript's cell count times the run only with the transcript's own MIUPS: the
    # MIUPS used is the number on its line, read from it here or given (a launcher passing
    # the transcript it checked). A transcript that prints no MIUPS, or another one than the
    # MIUPS given (a replay from a directory that holds another run's transcript), gives no
    # count, so the time per iteration is on the case's nominal size, with the NOTE.
    same_number "$MIUPS" "$_trn_miups" && MESH_CELLS="$(transcript_cell_count "$_trn")"
    [ -n "$CASE_READ_SECONDS" ] || CASE_READ_SECONDS="$(grep -h 'Average wall-clock time per case input' "$_trn" 2>/dev/null | tail -1 | sed -E 's/.*:[[:space:]]*//' | awk '{print $1}')"
    [ -n "$DATA_READ_SECONDS" ] || DATA_READ_SECONDS="$(grep -h 'Average wall-clock time per data input' "$_trn" 2>/dev/null | tail -1 | sed -E 's/.*:[[:space:]]*//' | awk '{print $1}')"
    [ -n "$BENCHMARK_METHOD" ]  || BENCHMARK_METHOD="fluent_benchmark_harness"
    [ -n "$BENCHMARK_CASE" ]    || BENCHMARK_CASE="$(basename "$_trn" 2>/dev/null | sed -E 's/-[0-9]+\.trn$//')"
fi
# The solver mode, when not given: gpu when the run directory holds a .gpu file, else
# cpu. As before, only when a transcript is read or the run directory holds any .trn.
if [ -z "$SOLVER_MODE" ] && { [ -n "$_trn" ] || [ -n "$(find "$RUN_DIR" -maxdepth 6 -name '*.trn' -print -quit 2>/dev/null)" ]; }; then
    if find "$RUN_DIR" -maxdepth 6 -name '*.gpu' 2>/dev/null | grep -q .; then SOLVER_MODE="gpu"; else SOLVER_MODE="cpu"; fi
fi
# If we only found classic metrics, label the method accordingly.
if [ -z "$BENCHMARK_METHOD" ] && [ -n "${SOLVER_RATING}${TIME_PER_ITERATION}" ]; then
    BENCHMARK_METHOD="fluentbench"
fi
if [ -z "$ENGINE_VERSION" ]; then
    ENGINE_VERSION="$(grep -hoE 'ANSYS Fluent [0-9]{4} R[0-9]+' "$RUN_DIR"/*.trn "$RUN_DIR"/*.out 2>/dev/null | head -1 | sed -E 's/.*([0-9]{4}) R([0-9]+)/\1R\2/')"
fi
if [ -z "$BENCHMARK_CASE" ]; then
    _cas="$(ls -1 "$RUN_DIR"/*.cas.gz "$RUN_DIR"/*.cas.h5 "$RUN_DIR"/*.cas 2>/dev/null | head -1)"
    [ -n "${_cas:-}" ] && BENCHMARK_CASE="$(basename "$_cas" | sed -E 's/\.(cas\.gz|cas\.h5|cas)$//')"
fi

# Recover mesh size from a case name like "f1_racecar_140m" (=> 140) when not given.
if [ -z "$NUM_CELLS_MILLION" ] && [ -n "$BENCHMARK_CASE" ]; then
    _ncm="$(printf '%s' "$BENCHMARK_CASE" | grep -oiE '[0-9]+m' | head -1 | grep -oE '[0-9]+')"
    [ -n "$_ncm" ] && NUM_CELLS_MILLION="$_ncm"
fi
# New harness: MIUPS = million-cell-iterations / wall-second, on the mesh's own cell
# count, which the transcript prints. So the per-iteration wall time is that count
# / 1e6 / MIUPS. With no usable count it is num_cells_million / MIUPS, on the size in
# the case's name, which can differ from the mesh's: a NOTE says so.
if [ -z "$TIME_PER_ITERATION" ] && is_number "${MIUPS:-}" && awk "BEGIN{exit !(${MIUPS:-0} > 0)}"; then
    if [ -n "$MESH_CELLS" ]; then
        TIME_PER_ITERATION="$(awk "BEGIN{printf \"%.6g\", ${MESH_CELLS} / 1e6 / ${MIUPS}}")"
    elif is_number "${NUM_CELLS_MILLION:-}"; then
        TIME_PER_ITERATION="$(awk "BEGIN{printf \"%.6g\", ${NUM_CELLS_MILLION} / ${MIUPS}}")"
        echo "NOTE: no transcript gives the mesh's own cell count (one positive integer on the" \
             "\"Cell count = N\" lines of a transcript that prints the MIUPS used), so the time per" \
             "iteration is num_cells_million / MIUPS, on the case's nominal size" \
             "(${NUM_CELLS_MILLION} million cells)." >&2
    fi
fi

# Fluent total solve time = per-iteration x iterations, when total not given directly. The iterations are the ones
# the harness timed when the caller gives them (--char timed_iterations=N, the last given): a transient case's time
# steps run several iterations each, so --num-iterations, the time steps asked for, is not the count the time per
# iteration was taken over. Without it, --num-iterations as before. A timed count that is not a positive whole number
# is not used, with a WARN.
if [ -z "$TIME_TO_SOLUTION" ] && is_number "${TIME_PER_ITERATION:-}"; then
    _timed_iterations=""
    for _pair in "${EXTRA_CHARS[@]:-}"; do
        case "$_pair" in timed_iterations=*) _timed_iterations="${_pair#timed_iterations=}";; esac
    done
    if [ -n "$_timed_iterations" ] && ! ( LC_ALL=C; [[ "$_timed_iterations" =~ ^[1-9][0-9]*$ ]] ); then
        echo "WARN: timed_iterations: '${_timed_iterations}' is not a positive whole number; the time uses --num-iterations." >&2
        _timed_iterations=""
    fi
    _iterations="${_timed_iterations:-${NUM_ITERATIONS:-}}"
    if is_number "$_iterations"; then
        TIME_TO_SOLUTION="$(awk "BEGIN{printf \"%.6g\", ${TIME_PER_ITERATION} * ${_iterations}}")"
    fi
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

[ -n "$BENCHMARK_CASE" ]    || echo "NOTE: no --case given; the case/dataset name strongly improves model accuracy." >&2
[ -n "$TIME_TO_SOLUTION" ]  || echo "NOTE: no total solve time; pass --time-to-solution OR --time-per-iteration + --num-iterations." >&2
[ -n "$NUM_CELLS_MILLION" ] || echo "NOTE: no --num-cells-million given; mesh size is a key driver of runtime." >&2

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
[ -n "$ENGINE_VERSION" ]     && LIBS+=("fluent:${ENGINE_VERSION}")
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
add_n "time_per_iteration_seconds" "$TIME_PER_ITERATION"
add_n "solver_rating"        "$SOLVER_RATING"
add_n "solver_speed"         "$SOLVER_SPEED"
add_n "miups"                "$MIUPS"
add_n "case_read_seconds"    "$CASE_READ_SECONDS"
add_n "data_read_seconds"    "$DATA_READ_SECONDS"
for pair in "${EXTRA_METRICS[@]:-}"; do [ -n "$pair" ] && add_kv add_n "$pair"; done
# Dataset characteristics
add_s "discipline"           "$DISCIPLINE"
add_n "num_cells_million"    "$NUM_CELLS_MILLION"
add_n "mesh_cells"           "$MESH_CELLS"
add_n "num_iterations"       "$NUM_ITERATIONS"
add_s "turbulence_model"     "$TURBULENCE_MODEL"
add_s "solver_type"          "$SOLVER_TYPE"
add_s "analysis_type"        "$ANALYSIS_TYPE"
add_s "cell_type"            "$CELL_TYPE"
add_s "benchmark_method"     "$BENCHMARK_METHOD"
add_s "solver_mode"          "$SOLVER_MODE"
for pair in "${EXTRA_CHARS[@]:-}"; do [ -n "$pair" ] && add_kv add_char "$pair"; done
# Application-specific setting (Fluent version is an ingested extra attribute)
add_s "fluent_version"       "$ENGINE_VERSION"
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
