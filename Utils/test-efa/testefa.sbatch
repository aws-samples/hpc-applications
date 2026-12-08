#!/bin/bash
#SBATCH --job-name=hello-world-job
#SBATCH --ntasks=4
#SBATCH --output=%x_%j.out

#######################
## EFA / MPI SETTINGS ##
########################

export I_MPI_OFI_LIBRARY_INTERNAL=0
export FI_EFA_SHM_AV_SIZE=256
export FI_MR_CACHE_MONITOR=memhooks
export I_MPI_FABRICS=shm:ofi
export I_MPI_OFI_PROVIDER=efa
numNICs=$(lspci | grep 'efa' | wc -l)
if [[ "$numNICs" -ge "2" ]]; then
  export I_MPI_MULTIRAIL=1
    export FI_EFA_FORK_SAFE=1
    fi
    module load intelmpi

    module load libfabric-aws
    export INTELMPI_ROOT="$(dirname $(dirname $(which mpirun)))"
    export I_MPI_DEBUG=5

########################
## EFA / MPI SETTINGS ##
########################

# The run's MPI, libfabric, EFA and Slurm settings, to compare runs: only these, since the job's environment
# is the submitting shell's, which can hold credentials (SLURM_JWT is a credential too).
env | grep -E '^((FI|I_MPI|INTELMPI|MPI|OMPI|PMIX|UCX|SLURM|SLURMD)_[A-Za-z0-9_]*|PATH|LD_LIBRARY_PATH|LOADEDMODULES)=' \
    | grep -v '^SLURM_JWT=' > env.txt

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

echo "recv_bytes before the mpi job:"
cat /sys/class/infiniband/*/ports/1/hw_counters/recv_bytes

mpirun ./ring.exe

echo "recv_bytes after the mpi job:"
cat /sys/class/infiniband/*/ports/1/hw_counters/recv_bytes


