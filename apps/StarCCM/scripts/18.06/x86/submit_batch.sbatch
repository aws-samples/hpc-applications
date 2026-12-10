#!/bin/bash
#SBATCH --nodes=2
#SBATCH --partition=hpc7a
#SBATCH --output=%x_%j.out
#SBATCH --exclusive

# =============================================================================
# STAR-CCM+ 18.06 — x86 Batch Submit Script (Intel MPI + EFA)
# =============================================================================
#
# Usage:
#   sbatch submit_batch.sbatch -s /fsx/simulations/model.sim
#   sbatch submit_batch.sbatch -v 18.06.007 -s model.sim -m macro.java
#   sbatch submit_batch.sbatch -v 18.06.007 -s model.sim -m "macro.java,mesh,run"
#
# Flags:
#   -v VERSION    STAR-CCM+ version (default: 18.06.007)
#   -s SIM_FILE   Simulation file path (default: /fsx/simulations/model.sim)
#   -m BATCH_CMD  -batch command(s): a .java macro, run, mesh, step, or a
#                 comma-separated combination (default: run — solves the sim)
#   -l PODKEY     PoD license key (default: $PODLIC env var)
#
# Tested on: hpc6a.48xlarge, hpc7a.96xlarge (Amazon Linux 2, AL2023)
# MPI: Intel MPI (bundled with STAR-CCM+) + system libfabric for EFA
# =============================================================================

APP_VERSION="18.06.007"
SIM_FILE="/fsx/simulations/model.sim"
BATCH_CMD="run"
PODKEY="${PODLIC}"

while getopts "v:s:m:l:" opt; do
    case ${opt} in
        v) APP_VERSION="${OPTARG}" ;;
        s) SIM_FILE="${OPTARG}" ;;
        m) BATCH_CMD="${OPTARG}" ;;
        l) PODKEY="${OPTARG}" ;;
        *) echo "Usage: sbatch $0 -v VERSION -s SIM_FILE [-m BATCH_CMD] [-l PODKEY]"; exit 1 ;;
    esac
done

module load intelmpi

# Intel MPI + EFA configuration
export I_MPI_OFI_LIBRARY_INTERNAL=0   # Use system libfabric (EFA-aware)
export I_MPI_FABRICS=shm:ofi          # Shared memory intra-node, OFI inter-node
export I_MPI_OFI_PROVIDER=efa         # Use EFA provider
export I_MPI_MULTIRAIL=1              # Enable multi-NIC (hpc7a has 2 ENIs)
export FI_EFA_FORK_SAFE=1             # Required for EFA with fork()

# STAR-CCM+ gets the sim file's path as -s gives it (a relative path is read from the submit
# directory, where the job starts). Its output goes to <sim name>.log in the submit directory.
SIM_BASENAME=$(basename "${SIM_FILE}")
# PoD key: -l, else $PODLIC. STAR-CCM+ gets it in LM_PROJECT, the variable its launcher sets from
# -podkey, so the key is not on STAR-CCM+'s command line, which STAR-CCM+ writes into its log (and
# -benchmark into its XML and HTML reports).
[ -n "${PODKEY}" ] && export LM_PROJECT="${PODKEY}"
LICENSEOPTS="-power -licpath 1999@flex.cd-adapco.com"

echo "STAR-CCM+ ${APP_VERSION} — x86 batch"
echo "Nodes: ${SLURM_JOB_NUM_NODES}, Sim: ${SIM_BASENAME}, Batch: ${BATCH_CMD}"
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
echo "Start: $(date)"
_rec_t0="$(date +%s)"

/fsx/Siemens/${APP_VERSION}/STAR-CCM+${APP_VERSION}/star/bin/starccm+ \
    -pio \
    -bs slurm \
    ${LICENSEOPTS} \
    -mpi intel \
    -xsystemlibfabric -ldlibpath /opt/amazon/efa/lib64 \
    -fabric OFI \
    -batch ${BATCH_CMD} \
    "${SIM_FILE}" > "${SIM_BASENAME%.*}.log" 2>&1
_rec_rc=$?

echo "Finish: $(date)"

# ---------------------------------------------------------------------------
# Record this benchmark to the AI-Powered HPC dataset (best-effort, non-fatal).
# The recorder self-collects host details from the environment; this launch
# script times the solve (wall clock) and passes it, so no arguments are
# needed. Only a SUCCESSFUL solve is recorded, and the job's exit status is
# preserved (a recorder problem never changes it). Point DYNAMODB_RECORDER at
# the script if it isn't found automatically; set SOURCE=<YourOrg> to tag your
# contributions. See apps/StarCCM/dynamodb/README.md and apps/BENCHMARK-RECORDERS.md.
# ---------------------------------------------------------------------------
_rec_secs=$(( $(date +%s) - ${_rec_t0:-$(date +%s)} ))
[ "${_rec_secs}" -gt 0 ] 2>/dev/null || _rec_secs=""
_recorder="${DYNAMODB_RECORDER:-}"
for _c in "${_recorder}" \
          "${SLURM_SUBMIT_DIR:-.}/../../../dynamodb/record-benchmark.sh" \
          "${SLURM_SUBMIT_DIR:-.}/dynamodb/record-benchmark.sh" \
          "${SLURM_SUBMIT_DIR:-.}/apps/StarCCM/dynamodb/record-benchmark.sh"; do
    if [ -n "${_c}" ] && [ -x "${_c}" ]; then _recorder="${_c}"; break; fi
done
if [ "${_rec_rc:-1}" -eq 0 ] && [ -n "${_recorder}" ] && [ -x "${_recorder}" ]; then
    STARCCM_VERSION="${APP_VERSION}" BENCHMARK_CASE="${SIM_BASENAME%.*}" \
    TIME_TO_SOLUTION="${_rec_secs}" RUN_DIR="${PWD}" "${_recorder}" \
        || echo "NOTE: benchmark recorder failed (non-fatal); the solve was unaffected." >&2
elif [ "${_rec_rc:-1}" -ne 0 ]; then
    echo "NOTE: solver exited ${_rec_rc:-?}; skipping benchmark recording." >&2
else
    echo "NOTE: benchmark recorder not found; set DYNAMODB_RECORDER=/path/to/record-benchmark.sh to record." >&2
fi
exit ${_rec_rc:-0}
