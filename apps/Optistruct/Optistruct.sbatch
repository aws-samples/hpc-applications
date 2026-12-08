#!/bin/bash
#SBATCH --exclusive
#SBATCH -t 12:00:00 # Run time (hh:mm:ss) 
#SBATCH --chdir=/fsx-shared/slurm-out
##SBATCH -L optistruct:1   #TODO: figure out how to limit by licence restraint
#SBATCH --constraint=hpc6id.32xlarge
#SBATCH --ntasks=64  # 1 node 

## Please note this script is a work in progress

export I_MPI_OFI_LIBRARY_INTERNAL=0
module load intelmpi
export I_MPI_FABRICS=shm:ofi
export I_MPI_OFI_PROVIDER=efa
export FI_EFA_FORK_SAFE=1
module load libfabric-aws
export I_MPI_DEBUG=5

export KMP_AFFINITY=verbose
export OMP_NUM_THREADS=${1:-32}  # 32 cores per socket in hpc6id
export I_MPI_PIN_DOMAIN=omp:compact

export INPUT_FILE=${2:-"/path/to/input.fem"}
export ALTAIR_HOME="/fsx-shared/altair/2022.1/altair"
export RADFLEX_PATH="${ALTAIR_HOME}/hwsolvers/common/bin/linux64"
export LD_LIBRARY_PATH=${LD_LIBRARY_PATH}:${RADFLEX_PATH}
export OPTISTRUCT_LIBS="${ALTAIR_HOME}/hwsolvers/optistruct/bin/linux64"
export LD_LIBRARY_PATH=${LD_LIBRARY_PATH}:${OPTISTRUCT_LIBS}
export ALTAIR_OPTISTRUCT_EXEC="${ALTAIR_HOME}/hwsolvers/optistruct/bin/linux64/optistruct_2022.1_linux64_impi"

export ALM_HHWU=T
export ALM_HHWU_TOKEN=$(aws secretsmanager get-secret-value --secret-id arn:xxx --query SecretString --output text --region xxx)
export ALM_HHWU_USE_WININET=1

export basedir="/fsx-shared"

## USE INTERNAL NVME DISK ONLY IF IT EXISTS, OTHERWISE USE THE SHARED DIR (FSx)
SCRATCH_BASE=$(mount | grep ephemeral | awk '{print $3}')
if [[ $? != 0 ]]; then
    echo "Scratch failed."
    exit 1
elif [[ $SCRATCH_BASE ]]; then
    export SCRATCH_DIR="${SCRATCH_BASE}/scratch-$SLURM_JOB_ID"
    mkdir -p "${SCRATCH_DIR}"
    export TMPDIR="${SCRATCH_DIR}"
else
    export SCRATCH_DIR="${basedir}/scratch/scratch-$SLURM_JOB_ID"
    mkdir -p "${SCRATCH_DIR}"
    export TMPDIR="${SCRATCH_DIR}"
fi

scontrol show nodes $SLURM_NODELIST | grep NodeHostName= | awk '{print $2}' | sed 's/NodeHostName=//' >hostfile

echo "Drop caches on all nodes"
mpirun -np $SLURM_JOB_NUM_NODES -ppn 1 /bin/bash -c "sync && echo 3 | sudo tee /proc/sys/vm/drop_caches"

#/fsx/Altair/2022.1/altair/scripts/optistruct -v 2022.1 $(basename "${INPUT_FILE}") -mpi i -mpipath $(dirname $(which mpirun)) -hostfile hostfile -core in -np $SLURM_NPROCS -nt "${1}" -ddm -checkel NO -tmpdir "${SCRATCH_DIR}" -out -outfile "${LOG_FILE}"

nprocs=$((SLURM_NTASKS / OMP_NUM_THREADS))
nprocspernode=$((nprocs / SLURM_JOB_NUM_NODES))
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
_rec_t0="$(date +%s)"
mpirun -np $nprocs -ppn $nprocspernode -genvall $ALTAIR_OPTISTRUCT_EXEC -core=in -nt=${OMP_NUM_THREADS} -ddmmode $(basename "${INPUT_FILE}") -tmpdir="${SCRATCH_DIR}" -checkel=NO -out -outfile="${LOG_FILE}"
# -genvall: export all environment variables to all procs
# -core=in: tell Optistruct to use as much memory as possible, then overflow to disk
# -ddmode: Domain Decomposition Method
# -checkel=NO: Element quality checks are not performed, but mathematical validity checks are performed.

# ---------------------------------------------------------------------------
# Record this benchmark to the AI-Powered HPC dataset (best-effort, non-fatal).
# The recorder self-collects host details from the environment; this launch
# script times the solve (wall clock) and passes it, so no arguments are
# needed. Only a SUCCESSFUL solve is recorded, and the job's exit status is
# preserved (a recorder problem never changes it). Point DYNAMODB_RECORDER at
# the script if it isn't found automatically; set SOURCE=<YourOrg> to tag your
# contributions. See apps/Optistruct/dynamodb/README.md and apps/BENCHMARK-RECORDERS.md.
# ---------------------------------------------------------------------------
_rec_rc=$?
_rec_secs=$(( $(date +%s) - ${_rec_t0:-$(date +%s)} ))
[ "${_rec_secs}" -gt 0 ] 2>/dev/null || _rec_secs=""
_osver="$(printf '%s' "${ALTAIR_OPTISTRUCT_EXEC:-}" | grep -oE '[0-9]{4}\.[0-9]+' | head -1)"
_recorder="${DYNAMODB_RECORDER:-}"
for _c in "${_recorder}" \
          "${SLURM_SUBMIT_DIR:-.}/dynamodb/record-benchmark.sh" \
          "${SLURM_SUBMIT_DIR:-.}/../dynamodb/record-benchmark.sh" \
          "${SLURM_SUBMIT_DIR:-.}/apps/Optistruct/dynamodb/record-benchmark.sh"; do
    if [ -n "${_c}" ] && [ -x "${_c}" ]; then _recorder="${_c}"; break; fi
done
if [ "${_rec_rc}" -eq 0 ] && [ -n "${_recorder}" ] && [ -x "${_recorder}" ]; then
    OPTISTRUCT_VERSION="${_osver}" BENCHMARK_CASE="$(basename "${INPUT_FILE%.*}")" \
    TIME_TO_SOLUTION="${_rec_secs}" RUN_DIR="${PWD}" "${_recorder}" \
        || echo "NOTE: benchmark recorder failed (non-fatal); the solve was unaffected." >&2
elif [ "${_rec_rc}" -ne 0 ]; then
    echo "NOTE: solver exited ${_rec_rc}; skipping benchmark recording." >&2
else
    echo "NOTE: benchmark recorder not found; set DYNAMODB_RECORDER=/path/to/record-benchmark.sh to record." >&2
fi
exit ${_rec_rc}
