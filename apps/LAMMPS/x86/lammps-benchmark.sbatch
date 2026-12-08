#!/bin/bash
# Run a LAMMPS standard benchmark (LJ melt, Rhodopsin, or EAM Cu) on
# x86_64 nodes (hpc8a / hpc7a) using OpenMPI + EFA.
#
# Optional: a commented-out block at the end of this script can record
# each run to a DynamoDB table for cross-run aggregation. It is disabled
# by default so customers don't need to provision DynamoDB. To enable,
# follow the instructions in apps/LAMMPS/dynamodb/README.md and uncomment
# the marked block at the bottom of this file.
#
# LAMMPS is a single-binary MD code. Each benchmark consists of an input
# script (in.<model>) and, for some models, a data file. The bench/
# directory of the LAMMPS source repository defines three standard
# benchmarks that have been used for years to compare MD performance:
#   - lj    : 32k Lennard-Jones particles, pair potential only
#   - rhodo : 32k atom rhodopsin protein in water (PPPM long-range, SHAKE)
#   - eam   : 32k Cu atoms with EAM many-body potential
# in.lj and in.eam accept lattice replication via -var x N -var y N -var z N,
# which scales the atom count by N^3 — useful for weak scaling. in.rhodo
# has no replicate command; MODEL=rhodo_scaled (in.rhodo.scaled) is the
# same model, replicated the same way.
#
# Every deck ends with "run 100". The run directory gets a copy of the deck
# with that line made "run ${nsteps}", and LAMMPS gets -var nsteps, so the
# run length is TIMESTEPS (the cached deck is never edited).
#
# Override in the job's environment (VAR=value sbatch ...) rather than in an
# sbatch --export list (apps/LAMMPS/README.md, "Passing settings"):
#   LAMMPS_ENV         path to env script (default: latest x86_64 build)
#   MODEL              lj (default) | rhodo | rhodo_scaled | eam
#   SCALE              lattice replication factor (default per model:
#                      lj 8, rhodo_scaled 4, eam 4; rhodo ignores it)
#                      atom count scales as SCALE^3
#   TIMESTEPS          timesteps to run, 1 to 10000000 (default per model:
#                      lj 15000, rhodo and rhodo_scaled 6000, eam 30000)
#   THREADS_PER_RANK   OpenMP threads per MPI rank (default: 1 = pure MPI)
#   BASE_DIR           run output root (default: /fsx/lammps)
#
# Usage:
#   sbatch --nodes=1 lammps-benchmark.sbatch                    # LJ, 1N
#   MODEL=rhodo_scaled sbatch --nodes=4 lammps-benchmark.sbatch
#   # EAM on 4 hpc7a nodes, 8x the default atoms and 1/8 of its timesteps:
#   MODEL=eam SCALE=8 TIMESTEPS=3750 sbatch -p hpc7a --nodes=4 lammps-benchmark.sbatch

#SBATCH --job-name=lammps
#SBATCH -p hpc8a
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=192
#SBATCH --time=02:00:00
#SBATCH --exclusive
#SBATCH --output=/fsx/lammps/logs/slurm-%x-%j.out

set -euo pipefail

LAMMPS_ENV="${LAMMPS_ENV:-/fsx/lammps/x86_64/lammps-stable_2Aug2023_update3-env.sh}"
MODEL="${MODEL:-lj}"
THREADS_PER_RANK="${THREADS_PER_RANK:-1}"
BASE_DIR="${BASE_DIR:-/fsx/lammps}"

# ---------------------------------------------------------------------------
# Per-model config: input file, default scale and run length, extra files
# needed. All input scripts come from the LAMMPS bench/ directory and are
# tiny (~1 KB) — we cache them on FSx so a single download covers every
# job submitted on either cluster.
#
# The defaults run long enough for the timestep loop to dominate LAMMPS's
# own "Total wall time": on 1 to 8 full nodes of hpc8a.96xlarge and
# hpc7a.96xlarge the loop was 97-100% of it for lj, rhodo_scaled and eam.
# ---------------------------------------------------------------------------
case "${MODEL}" in
    lj)
        DECK_FILE="in.lj"
        DEFAULT_SCALE=8
        DEFAULT_TIMESTEPS=15000
        EXTRA_FILES=()
        ;;
    rhodo)
        # in.rhodo has no replicate command: 32,000 atoms whatever SCALE is.
        DECK_FILE="in.rhodo"
        DEFAULT_SCALE=1
        DEFAULT_TIMESTEPS=6000
        EXTRA_FILES=("data.rhodo")
        ;;
    rhodo_scaled)
        # in.rhodo.scaled is the same Rhodopsin protein in water as
        # in.rhodo, but the input deck replicates the box via -var x/y/z
        # so the atom count grows as 32000 * x*y*z instead of 32000 * x^3
        # (LJ-style). A published configuration ran it with
        # -var x 16 -var y 16 -var z 16 -> ~131M atoms.
        DECK_FILE="in.rhodo.scaled"
        DEFAULT_SCALE=4
        DEFAULT_TIMESTEPS=6000
        EXTRA_FILES=("data.rhodo")
        ;;
    eam)
        DECK_FILE="in.eam"
        DEFAULT_SCALE=4
        DEFAULT_TIMESTEPS=30000
        EXTRA_FILES=("Cu_u3.eam")
        ;;
    *)
        echo "ERROR: Unknown MODEL: ${MODEL} (expected: lj | rhodo | rhodo_scaled | eam)" >&2
        exit 1
        ;;
esac

SCALE="${SCALE:-${DEFAULT_SCALE}}"
# in.rhodo reads no scale, so a SCALE override would only mislabel the run:
# its directory name, its results and its record would give a scale it did not
# run at. Such a run is labelled with the scale it has, 1, and a NOTE says so.
if [ "${MODEL}" = rhodo ] && [ "${SCALE}" != 1 ]; then
    echo "NOTE: MODEL=rhodo runs in.rhodo's 32,000 atoms whatever SCALE is, so SCALE=${SCALE} is replaced by 1; to scale the rhodopsin model, use MODEL=rhodo_scaled." >&2
    SCALE=1
fi
TIMESTEPS="${TIMESTEPS:-${DEFAULT_TIMESTEPS}}"
# At most 8 digits before the arithmetic test, so a long value cannot overflow it.
if ! [[ "${TIMESTEPS}" =~ ^[1-9][0-9]{0,7}$ ]] || (( TIMESTEPS > 10000000 )); then
    echo "ERROR: TIMESTEPS must be a whole number from 1 to 10000000, such as 15000 (got '${TIMESTEPS}')" >&2
    exit 1
fi

NPROC_TOTAL=$(( SLURM_JOB_NUM_NODES * SLURM_NTASKS_PER_NODE ))
if (( THREADS_PER_RANK > 1 )); then
    NRANK_TOTAL=$(( NPROC_TOTAL / THREADS_PER_RANK ))
else
    NRANK_TOTAL=${NPROC_TOTAL}
fi
NRANK_PER_NODE=$(( SLURM_NTASKS_PER_NODE / THREADS_PER_RANK ))

# ---------------------------------------------------------------------------
# Instance metadata (IMDSv2), for the run directory's name and the
# cores-per-node check below. Each call gives up after a few seconds, and an
# answer that is not an instance type name (an error page, for example; the
# name is tested in the C locale) counts as none: INSTANCE_TYPE is then empty,
# and the job goes on.
# ---------------------------------------------------------------------------
IMDS_CURL=(curl -fs --connect-timeout 2 --max-time 5)
TOKEN=$("${IMDS_CURL[@]}" -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 21600") || TOKEN=""
INSTANCE_TYPE=$("${IMDS_CURL[@]}" -H "X-aws-ec2-metadata-token: ${TOKEN}" http://169.254.169.254/latest/meta-data/instance-type) || INSTANCE_TYPE=""
( LC_ALL=C; [[ "${INSTANCE_TYPE}" =~ ^[a-z][a-z0-9-]*\.[a-z0-9-]+$ ]] ) || INSTANCE_TYPE=""
# REGION is referenced by the optional DynamoDB recorder block at the
# bottom of this file (commented out by default).
# shellcheck disable=SC2034
REGION=$("${IMDS_CURL[@]}" -H "X-aws-ec2-metadata-token: ${TOKEN}" http://169.254.169.254/latest/meta-data/placement/region) || REGION=""

# ---------------------------------------------------------------------------
# Cores per node on hpc8a.96xlarge and hpc7a.96xlarge: 192 cores in 24 CCDs
# of 8, one L3 per CCD. Only 24, 48, 72, 96, 120, 144, 168 or 192 cores per
# node give every CCD the same number of cores (Utils/flexible-cores/), so
# any other count stops the job here, before the run directory is made.
# Other instance types and sizes get no flexible-cores list and no check.
# When the instance type could not be read, a node whose CPU lscpu shows as
# AMD with 192 cores (sockets x cores per socket) could be one of those two
# types, so it gets their check and lists; any other node runs without
# them, with a NOTE. lscpu is asked, and a NOTE printed, only where the type
# would change what the job does: a count outside the list, or a pure-MPI
# count below 192, which the lists pin. No run is refused only because IMDS
# did not answer.
# ---------------------------------------------------------------------------
amd_192_cores() {
    local info vendor sockets per_socket
    info="$(LC_ALL=C lscpu 2>/dev/null)" || return 1
    vendor="$(awk -F: '/^[[:space:]]*Vendor ID:/ { gsub(/[[:space:]]/, "", $2); print $2; exit }' <<< "${info}")"
    sockets="$(awk -F: '/^[[:space:]]*Socket\(s\):/ { gsub(/[[:space:]]/, "", $2); print $2; exit }' <<< "${info}")"
    per_socket="$(awk -F: '/^[[:space:]]*Core\(s\) per socket:/ { gsub(/[[:space:]]/, "", $2); print $2; exit }' <<< "${info}")"
    [ "${vendor}" = AuthenticAMD ] && [[ "${sockets}" =~ ^[1-9][0-9]{0,2}$ ]] \
        && [[ "${per_socket}" =~ ^[1-9][0-9]{0,3}$ ]] && (( sockets * per_socket == 192 ))
}
FLEX_CORES_TYPE=0
FLEX_NODE="${INSTANCE_TYPE}"
FLEX_ON="this type"
case "${SLURM_NTASKS_PER_NODE}" in
    192) TYPE_MATTERS=0 ;;   # a full node: no list on any type
    24|48|72|96|120|144|168) TYPE_MATTERS=$(( THREADS_PER_RANK == 1 ? 1 : 0 )) ;;   # pinned with a list
    *) TYPE_MATTERS=1 ;;     # refused on those two types
esac
case "${INSTANCE_TYPE}" in
    hpc8a.96xlarge|hpc7a.96xlarge)
        FLEX_CORES_TYPE=1 ;;
    "")
        if (( TYPE_MATTERS == 0 )); then
            :
        elif amd_192_cores; then
            FLEX_CORES_TYPE=1
            FLEX_NODE="this 192-core AMD node"
            FLEX_ON="this node"
            echo "NOTE: the instance type could not be read from the instance metadata, and lscpu shows a 192-core AMD CPU, as on hpc8a.96xlarge and hpc7a.96xlarge, so their flexible-cores check and lists apply" >&2
        else
            echo "NOTE: the instance type could not be read from the instance metadata and lscpu shows no 192-core AMD CPU, so the flexible-cores check for hpc8a.96xlarge and hpc7a.96xlarge is skipped" >&2
        fi ;;
esac
if (( FLEX_CORES_TYPE == 1 )); then
    case "${SLURM_NTASKS_PER_NODE}" in
        24|48|72|96|120|144|168|192) ;;
        *)
            echo "ERROR: ${SLURM_NTASKS_PER_NODE} cores per node would load the 24 CCDs of ${FLEX_NODE} unevenly; on ${FLEX_ON} use 24, 48, 72, 96, 120, 144, 168 or 192 (--ntasks-per-node; see Utils/flexible-cores/)" >&2
            exit 1 ;;
    esac
fi

# ---------------------------------------------------------------------------
# Workdir under BASE_DIR/Run/...
# ---------------------------------------------------------------------------
WORKDIR="${BASE_DIR}/Run/${SLURM_JOB_NAME}/${MODEL}/${SLURM_CLUSTER_NAME:-cluster}/${SLURM_JOB_ID}-${SLURM_JOB_NUM_NODES}x${INSTANCE_TYPE}-${NRANK_TOTAL}x${THREADS_PER_RANK}-s${SCALE}-$(date '+%d-%m-%Y-%H-%M')"

mkdir -p "${WORKDIR}"
cd "${WORKDIR}"
cp "$0" .

echo "=== LAMMPS benchmark ==="
echo "Date:          $(date)"
echo "SLURM Job ID:  ${SLURM_JOB_ID}"
echo "Model:         ${MODEL} (${DECK_FILE})"
echo "Nodes:         ${SLURM_JOB_NUM_NODES} x ${INSTANCE_TYPE}"
echo "MPI ranks:     ${NRANK_TOTAL} total (${NRANK_PER_NODE}/node)"
echo "OMP threads:   ${THREADS_PER_RANK}/rank -> ${NPROC_TOTAL} cores total"
echo "Scale factor:  ${SCALE} (atom count scales as SCALE^3)"
echo "Timesteps:     ${TIMESTEPS}"
echo "Workdir:       ${WORKDIR}"

# ---------------------------------------------------------------------------
# Source LAMMPS env (loads modules, sets PATH/LD_LIBRARY_PATH).
# ---------------------------------------------------------------------------
if [ ! -f "${LAMMPS_ENV}" ]; then
    echo "ERROR: LAMMPS env script not found: ${LAMMPS_ENV}" >&2
    echo "Set LAMMPS_ENV=/path/to/lammps-<tag>-env.sh" >&2
    exit 1
fi
set +u
# shellcheck source=/dev/null
source "${LAMMPS_ENV}"
set -u
LMP_BIN="$(command -v lmp || true)"
if [ -z "${LMP_BIN}" ]; then
    echo "ERROR: lmp binary not in PATH; check ${LAMMPS_ENV}" >&2
    exit 1
fi
echo "lmp binary:    ${LMP_BIN}"
echo "LAMMPS tag:    ${LAMMPS_TAG:-unknown}"

# ---------------------------------------------------------------------------
# MPI / EFA sanity check (printed once at job start so the run log has
# evidence of the EFA path).
# ---------------------------------------------------------------------------
echo "=== MPI / EFA sanity ==="
echo "mpirun:          $(command -v mpirun)"
mpirun --version 2>&1 | head -2 | sed 's/^/  /'
echo "libfabric (fi_info -l):"
fi_info -l 2>&1 | sed 's/^/  /' | head -6
echo "libfabric EFA provider (fi_info -p efa -t FI_EP_RDM):"
fi_info -p efa -t FI_EP_RDM 2>&1 | grep -E "provider|fabric|domain|nic|version" | sed 's/^/  /' | head -10 || true
echo "lmp libfabric/openmpi linkage:"
ldd "${LMP_BIN}" 2>/dev/null | grep -E "libmpi|libfabric|libopen-" | sed 's/^/  /' || true
echo

# ---------------------------------------------------------------------------
# Stage benchmark input files. The bench/ scripts and data files come from
# the upstream LAMMPS repo and are tiny — we cache them once on FSx and
# reuse forever.
# ---------------------------------------------------------------------------
BENCH_CACHE="${BASE_DIR}/benchmarks/${MODEL}"
mkdir -p "${BENCH_CACHE}"
RAW_BASE="https://raw.githubusercontent.com/lammps/lammps/${LAMMPS_TAG:-stable_2Aug2023_update3}/bench"

fetch_if_missing() {
    local name="$1"
    local dest="${BENCH_CACHE}/${name}"
    if [ ! -s "${dest}" ]; then
        echo "Downloading ${name} from ${RAW_BASE}/${name}"
        if ! curl -fsSL "${RAW_BASE}/${name}" -o "${dest}"; then
            echo "ERROR: failed to download ${name} from ${RAW_BASE}/${name}" >&2
            rm -f "${dest}"
            return 1
        fi
    fi
    cp "${dest}" .
}

fetch_if_missing "${DECK_FILE}"
for extra in "${EXTRA_FILES[@]}"; do
    fetch_if_missing "${extra}"
done

# ---------------------------------------------------------------------------
# Run length. Each bench deck ends with one "run 100" line and reads no
# step-count variable, so a -var alone cannot change it. The run directory's
# copy of the deck gets that line as "run ${nsteps}", and LAMMPS gets
# -var nsteps TIMESTEPS (below). A deck without exactly one plain
# "run <steps>" line stops the job here, before any rank starts.
# ---------------------------------------------------------------------------
set_run_length() {
    local deck="$1" runs
    runs="$(grep -cE '^[[:space:]]*run[[:space:]]' "${deck}" || true)"
    if [ "${runs}" != 1 ]; then
        echo "ERROR: ${deck} has ${runs} run lines; exactly one plain 'run <steps>' line is needed to set the run length" >&2
        return 1
    fi
    if ! grep -qE '^[[:space:]]*run[[:space:]]+[0-9]+[[:space:]]*$' "${deck}"; then
        echo "ERROR: ${deck}: its run line is '$(grep -E '^[[:space:]]*run[[:space:]]' "${deck}")'; a plain 'run <steps>' line is needed to set the run length" >&2
        return 1
    fi
    # shellcheck disable=SC2016  # ${nsteps} is LAMMPS's variable, not the shell's
    sed -i -E 's/^([[:space:]]*run[[:space:]]+)[0-9]+([[:space:]]*)$/\1${nsteps}\2/' "${deck}"
}
set_run_length "${DECK_FILE}" || exit 1
echo "Run length:    ${TIMESTEPS} timesteps (${DECK_FILE} runs \${nsteps})"

# ---------------------------------------------------------------------------
# Hostfile + system tuning
# ---------------------------------------------------------------------------
echo "=== Building hostfile and tuning nodes ==="
scontrol show nodes "${SLURM_NODELIST}" \
    | grep NodeHostName= | awk '{print $2}' | sed 's/NodeHostName=//' > hostfile

srun --ntasks="${SLURM_JOB_NUM_NODES}" --ntasks-per-node=1 /bin/bash -c \
    "sync && echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null && \
     echo always | sudo tee /sys/kernel/mm/transparent_hugepage/enabled >/dev/null" \
    || true

# ---------------------------------------------------------------------------
# OpenMP + EFA tuning
# ---------------------------------------------------------------------------
export OMP_NUM_THREADS="${THREADS_PER_RANK}"
export OMP_PLACES=cores
export OMP_PROC_BIND=close

export FI_PROVIDER=efa
export FI_EFA_USE_DEVICE_RDMA=1
export RDMAV_FORK_SAFE=1

MCA_FLAGS="--mca plm_rsh_agent ssh --mca pml cm --mca mtl ofi --mca btl ^tcp,openib"
if [ "${EFA_VERBOSE:-0}" = "1" ]; then
    MCA_FLAGS="${MCA_FLAGS} --mca mtl_base_verbose 5 --mca pml_base_verbose 5"
fi

# ---------------------------------------------------------------------------
# Rank placement.
#
# Three regimes:
#   1. Hybrid MPI + OpenMP                  -> map-by ppr:rpn:node:PE=t
#   2. Pure MPI on hpc8a.96xlarge or hpc7a.96xlarge (or, when the type
#      could not be read, a 192-core AMD node: see above) with fewer
#      than 192 ranks/node ("flex-cores" subset
#      benchmarking)                        -> --bind-to cpu-list:ordered
#                                              with a hand-tuned list that
#                                              spreads ranks symmetrically
#                                              across all 24 CCDs and both
#                                              sockets, exposing the full L3
#                                              cache to a smaller rank set.
#                                              See Utils/flexible-cores/.
#   3. Any other pure MPI run (a full node,
#      or another instance type)            -> map-by slot
#
# The flex-cores rank-per-node values (mirroring
# Utils/flexible-cores/hello-cpu.openmpi.explicit.sbatch):
#     24, 48, 72, 96, 120, 144, 168, 192
# are the only counts these two types accept (checked above).
# ---------------------------------------------------------------------------
FLEX_CPU_LIST=""
if (( THREADS_PER_RANK == 1 )) && (( FLEX_CORES_TYPE == 1 )); then
    case ${NRANK_PER_NODE} in
        24)
            FLEX_CPU_LIST="0,8,16,24,32,40,48,56,64,72,80,88,96,104,112,120,128,136,144,152,160,168,176,184" ;;
        48)
            FLEX_CPU_LIST="0,4,8,12,16,20,24,28,32,36,40,44,48,52,56,60,64,68,72,76,80,84,88,92,96,100,104,108,112,116,120,124,128,132,136,140,144,148,152,156,160,164,168,172,176,180,184,188" ;;
        72)
            FLEX_CPU_LIST="0,1,2,8,9,10,16,17,18,24,25,26,32,33,34,40,41,42,48,49,50,56,57,58,64,65,66,72,73,74,80,81,82,88,89,90,96,97,98,104,105,106,112,113,114,120,121,122,128,129,130,136,137,138,144,145,146,152,153,154,160,161,162,168,169,170,176,177,178,184,185,186" ;;
        96)
            FLEX_CPU_LIST="0,2,4,6,8,10,12,14,16,18,20,22,24,26,28,30,32,34,36,38,40,42,44,46,48,50,52,54,56,58,60,62,64,66,68,70,72,74,76,78,80,82,84,86,88,90,92,94,96,98,100,102,104,106,108,110,112,114,116,118,120,122,124,126,128,130,132,134,136,138,140,142,144,146,148,150,152,154,156,158,160,162,164,166,168,170,172,174,176,178,180,182,184,186,188,190" ;;
        120)
            FLEX_CPU_LIST="0,1,2,3,4,8,9,10,11,12,16,17,18,19,20,24,25,26,27,28,32,33,34,35,36,40,41,42,43,44,48,49,50,51,52,56,57,58,59,60,64,65,66,67,68,72,73,74,75,76,80,81,82,83,84,88,89,90,91,92,96,97,98,99,100,104,105,106,107,108,112,113,114,115,116,120,121,122,123,124,128,129,130,131,132,136,137,138,139,140,144,145,146,147,148,152,153,154,155,156,160,161,162,163,164,168,169,170,171,172,176,177,178,179,180,184,185,186,187,188" ;;
        144)
            FLEX_CPU_LIST="0,1,2,3,4,5,8,9,10,11,12,13,16,17,18,19,20,21,24,25,26,27,28,29,32,33,34,35,36,37,40,41,42,43,44,45,48,49,50,51,52,53,56,57,58,59,60,61,64,65,66,67,68,69,72,73,74,75,76,77,80,81,82,83,84,85,88,89,90,91,92,93,96,97,98,99,100,101,104,105,106,107,108,109,112,113,114,115,116,117,120,121,122,123,124,125,128,129,130,131,132,133,136,137,138,139,140,141,144,145,146,147,148,149,152,153,154,155,156,157,160,161,162,163,164,165,168,169,170,171,172,173,176,177,178,179,180,181,184,185,186,187,188,189" ;;
        168)
            FLEX_CPU_LIST="0,1,2,3,4,5,6,8,9,10,11,12,13,14,16,17,18,19,20,21,22,24,25,26,27,28,29,30,32,33,34,35,36,37,38,40,41,42,43,44,45,46,48,49,50,51,52,53,54,56,57,58,59,60,61,62,64,65,66,67,68,69,70,72,73,74,75,76,77,78,80,81,82,83,84,85,86,88,89,90,91,92,93,94,96,97,98,99,100,101,102,104,105,106,107,108,109,110,112,113,114,115,116,117,118,120,121,122,123,124,125,126,128,129,130,131,132,133,134,136,137,138,139,140,141,142,144,145,146,147,148,149,150,152,153,154,155,156,157,158,160,161,162,163,164,165,166,168,169,170,171,172,173,174,176,177,178,179,180,181,182,184,185,186,187,188,189,190" ;;
        *)
            : ;;  # 192: a full node, map-by slot
    esac
fi

if (( THREADS_PER_RANK > 1 )); then
    BIND_FLAGS="--bind-to core --map-by ppr:${NRANK_PER_NODE}:node:PE=${THREADS_PER_RANK}"
elif [ -n "${FLEX_CPU_LIST}" ]; then
    BIND_FLAGS="--bind-to cpu-list:ordered --cpu-list ${FLEX_CPU_LIST}"
    echo "Flex-cores: pinning ${NRANK_PER_NODE} ranks/node via cpu-list (see Utils/flexible-cores/)"
else
    BIND_FLAGS="--bind-to core --map-by slot"
fi
echo "BIND_FLAGS:    ${BIND_FLAGS}"
X_ENV="-x OMP_NUM_THREADS -x OMP_PLACES -x OMP_PROC_BIND -x FI_PROVIDER -x FI_EFA_USE_DEVICE_RDMA -x RDMAV_FORK_SAFE -x PATH -x LD_LIBRARY_PATH"

# ---------------------------------------------------------------------------
# Build LAMMPS command line. The bench/ decks read -var x/y/z for lattice
# replication (in.rhodo reads none of them), and the run directory's copy of
# the deck reads -var nsteps for its run length (set_run_length above).
# ---------------------------------------------------------------------------
LMP_ARGS=(-in "${DECK_FILE}" -var x "${SCALE}" -var y "${SCALE}" -var z "${SCALE}"
          -var nsteps "${TIMESTEPS}")

# Wait while systemd-logind closes this user's session. A job submitted with an
# sbatch --export list (any value but ALL or NIL, NONE included) starts with
# Slurm loading the user's login environment (su - <user>) on the job's first
# node. That opens and closes a systemd-logind session, and where logind removes
# a user's IPC objects once the user's last session has ended (RemoveIPC=yes,
# its default), it removes the user's files in /dev/shm about 10 seconds later
# (UserStopDelaySec), the shared memory MPI creates for the ranks on a node
# among them. So while logind is closing this user, the job waits, at most 30 s,
# before MPI starts: logind is done with the user right after that clean-up.
# With no such session (a job submitted without an --export list, a user with an
# open session or lingering), loginctl answers at once and nothing waits.
LOGIND_WAITED=0
if command -v loginctl >/dev/null 2>&1; then
    while [ "$(loginctl show-user "$(id -u)" -p State --value 2>/dev/null)" = closing ] && (( LOGIND_WAITED < 60 )); do
        sleep 0.5
        LOGIND_WAITED=$(( LOGIND_WAITED + 1 ))
    done
    if (( LOGIND_WAITED > 0 )); then
        echo "==> waited $(( LOGIND_WAITED / 2 )).$(( LOGIND_WAITED % 2 * 5 )) s while systemd-logind closed this user's session, before starting MPI"
    fi
fi

# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------
echo ""
echo "=== Running LAMMPS (${NRANK_TOTAL} ranks x ${THREADS_PER_RANK} threads) ==="
T_START=$(date +%s.%N)
# We capture stdout to log.run because LAMMPS itself writes log.lammps in
# the cwd (the file used to extract Loop time / atoms etc.).
# shellcheck disable=SC2086
mpirun -np "${NRANK_TOTAL}" --hostfile hostfile \
    ${BIND_FLAGS} ${MCA_FLAGS} ${X_ENV} \
    "${LMP_BIN}" "${LMP_ARGS[@]}" \
    2>&1 | tee log.run
T_END=$(date +%s.%N)
WALL_TIME=$(awk "BEGIN{printf \"%.2f\", ${T_END} - ${T_START}}")

# ---------------------------------------------------------------------------
# Extract performance metrics. LAMMPS prints, near the end of the run:
#   Loop time of <float> on <int> procs for <int> steps with <int> atoms
# We pull each value with a single awk pass and tolerate missing data so a
# crashed run still produces a well-formed results block.
# ---------------------------------------------------------------------------
LOOP_LINE="$(grep -E '^Loop time of' log.lammps | tail -1 || true)"
if [ -n "${LOOP_LINE}" ]; then
    LOOP_TIME=$(echo "${LOOP_LINE}" | awk '{print $4}')
    LOOP_STEPS=$(echo "${LOOP_LINE}" | awk '{print $9}')
    ATOMS=$(echo "${LOOP_LINE}" | awk '{print $12}')
else
    echo "WARNING: 'Loop time of ...' line not found in log.lammps" >&2
    LOOP_TIME=0
    LOOP_STEPS=0
    ATOMS=0
fi

if awk "BEGIN { exit !(${LOOP_TIME} > 0) }"; then
    TIMESTEPS_PER_SEC=$(awk "BEGIN{printf \"%.4f\", ${LOOP_STEPS} / ${LOOP_TIME}}")
    ATOM_STEPS_PER_SEC=$(awk "BEGIN{printf \"%.0f\", ${ATOMS} * ${LOOP_STEPS} / ${LOOP_TIME}}")
else
    TIMESTEPS_PER_SEC=0
    ATOM_STEPS_PER_SEC=0
fi

# ---------------------------------------------------------------------------
# Results block
# ---------------------------------------------------------------------------
cat <<REPORT

================================================================================
LAMMPS benchmark results
================================================================================
Date:             $(date)
SLURM Job ID:     ${SLURM_JOB_ID}
Model:            ${MODEL}
Nodes:            ${SLURM_JOB_NUM_NODES} x ${INSTANCE_TYPE}
MPI ranks:        ${NRANK_TOTAL} (${NRANK_PER_NODE}/node)
OMP threads:      ${THREADS_PER_RANK}/rank  (total cores: ${NPROC_TOTAL})
Scale factor:     ${SCALE}
Atoms:            ${ATOMS}
Timesteps run:    ${LOOP_STEPS}
Workdir:          ${WORKDIR}

Loop time:        ${LOOP_TIME}s
Timesteps/sec:    ${TIMESTEPS_PER_SEC}
Atom-steps/sec:   ${ATOM_STEPS_PER_SEC}
Wall time:        ${WALL_TIME}s
================================================================================
REPORT

# ---------------------------------------------------------------------------
# The success gate, for both recorders below: record only a run that LAMMPS
# ended normally (log.lammps has its closing "Total wall time:" line) after the
# timesteps asked for (its "Loop time of ..." line reports TIMESTEPS steps).
# mpirun exited 0 to get here (set -e and pipefail). Otherwise neither records
# it, a NOTE says why, and the job's exit status and the results block above
# are as they were.
# ---------------------------------------------------------------------------
_not_recorded=""
if [ -z "${LOOP_LINE}" ]; then
    _not_recorded="log.lammps has no 'Loop time of ...' line"
elif [ "${LOOP_STEPS}" != "${TIMESTEPS}" ]; then
    _not_recorded="LAMMPS ran ${LOOP_STEPS} timesteps, not the ${TIMESTEPS} requested"
elif ! grep -qE '^Total wall time:' log.lammps; then
    _not_recorded="log.lammps has no 'Total wall time:' line, so LAMMPS did not end normally"
fi

# ---------------------------------------------------------------------------
# Optional: record the result to DynamoDB.
#
# Disabled by default so customers who only want to run LAMMPS aren't
# forced to provision a DynamoDB table or grant dynamodb:PutItem to their
# compute role. To enable cross-run aggregation, deploy
# apps/LAMMPS/dynamodb/record_to_dynamodb.sh on shared storage (default
# path /fsx/lammps/scripts/dynamodb/record_to_dynamodb.sh), grant the IAM
# permission described in apps/LAMMPS/dynamodb/README.md, and uncomment
# the block below by removing the leading '# ' from each line.
# ---------------------------------------------------------------------------
# if [[ "${LD_LIBRARY_PATH:-}" == *"openmpi5"* ]]; then
#     MPI_STACK="openmpi-5"
# else
#     MPI_STACK="openmpi-4"
# fi
# DYNAMODB_RECORDER="${DYNAMODB_RECORDER:-/fsx/lammps/scripts/dynamodb/record_to_dynamodb.sh}"
# if [ -n "${_not_recorded}" ]; then
#     :   # not recorded: the NOTE below says why
# elif [ -x "${DYNAMODB_RECORDER}" ]; then
#     export SLURM_JOB_ID SLURM_JOB_NUM_NODES SLURM_CLUSTER_NAME
#     export MODEL SCALE
#     export NRANK_TOTAL NRANK_PER_NODE THREADS_PER_RANK
#     export INSTANCE_TYPE REGION LAMMPS_TAG MPI_STACK
#     export ATOMS LOOP_STEPS LOOP_TIME
#     export TIMESTEPS_PER_SEC ATOM_STEPS_PER_SEC WALL_TIME
#     export WORKDIR
#     "${DYNAMODB_RECORDER}" || true
# else
#     echo "DynamoDB recorder not found at ${DYNAMODB_RECORDER} — skipping result persistence"
# fi

# ---------------------------------------------------------------------------
# Contribute this benchmark to the shared AI-Powered HPC dataset (best-effort,
# non-fatal). This uses the *contribution* recorder
# (apps/LAMMPS/dynamodb/record-benchmark.sh), SEPARATE from the optional
# internal record_to_dynamodb.sh block above. It self-collects host details
# from the environment and parses log.lammps in this run dir, so it needs no
# arguments. A recorder problem NEVER fails a good solve (`|| echo` keeps it
# non-fatal, even under `set -e`). Override the recorder path with
# CONTRIB_RECORDER (NOT DYNAMODB_RECORDER, used by the internal block), and
# set SOURCE=<YourOrg> to tag your contributions.
# See apps/LAMMPS/dynamodb/README.md and apps/BENCHMARK-RECORDERS.md.
# ---------------------------------------------------------------------------
_lt="${LOOP_TIME:-}";           [ "${_lt}" != "0" ]  || _lt=""
_tps="${TIMESTEPS_PER_SEC:-}";  [ "${_tps}" != "0" ] || _tps=""
_asp="${ATOM_STEPS_PER_SEC:-}"; [ "${_asp}" != "0" ] || _asp=""
# The run length, so that records of runs of different lengths stay apart.
_steps="${LOOP_STEPS:-}";       [ "${_steps}" != "0" ] || _steps=""
_atoms_m=""
if [ -n "${ATOMS:-}" ] && [ "${ATOMS}" != "0" ]; then
    _atoms_m="$(awk -v x="${ATOMS}" 'BEGIN{if (x+0>0) printf "%.6g", x/1000000}' 2>/dev/null || true)"
fi
_contrib_recorder="${CONTRIB_RECORDER:-}"
for _c in "${_contrib_recorder}" \
          "${SLURM_SUBMIT_DIR:-.}/../dynamodb/record-benchmark.sh" \
          "${SLURM_SUBMIT_DIR:-.}/dynamodb/record-benchmark.sh" \
          "${SLURM_SUBMIT_DIR:-.}/apps/LAMMPS/dynamodb/record-benchmark.sh"; do
    if [ -n "${_c}" ] && [ -x "${_c}" ]; then _contrib_recorder="${_c}"; break; fi
done
if [ -n "${_not_recorded}" ]; then
    echo "NOTE: not recorded: ${_not_recorded}" >&2
elif [ -n "${_contrib_recorder}" ] && [ -x "${_contrib_recorder}" ]; then
    LAMMPS_VERSION="${LAMMPS_TAG:-}" BENCHMARK_CASE="${MODEL}" \
    TIME_TO_SOLUTION="${_lt}" TIMESTEPS_PER_SEC="${_tps}" ATOMS_MILLION="${_atoms_m}" \
    ANALYSIS_TYPE="md" RUN_DIR="${WORKDIR}" "${_contrib_recorder}" \
        --char "scale=${SCALE}" --char "timesteps=${_steps}" --metric "atom_steps_per_sec=${_asp}" \
        || echo "NOTE: benchmark recorder failed (non-fatal); the solve was unaffected." >&2
else
    echo "NOTE: contribution recorder not found; set CONTRIB_RECORDER=/path/to/record-benchmark.sh to record." >&2
fi
