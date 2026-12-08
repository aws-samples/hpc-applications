#!/bin/bash
#SBATCH --exclusive
#SBATCH --nodes=1
#SBATCH --ntasks=24
#SBATCH --constraint=hpc8a.96xlarge
#SBATCH --partition=hpc8a

######################## OpenMPI/EFA settings ######################## 
module load openmpi
module load libfabric-aws
#export FI_LOG_LEVEL=warn 
#export OMPI_MCA_mtl_ofi_verbose=100

#--bind-to cpu-list:ordered --cpu-list "0,1,2,4,5,6,8,9,10,12,13,14,16,17,18,20,21,22,24,25,26,28,29,30,32,33,34,36,37,38,40,41,42,44,45,46,48,49,50,52,53,54,56,57,58,60,61,62,64,65,66,68,69,70,72,73,74,76,77,78,80,81,82,84,85,86,88,89,90,92,93,94" --report-bindings

cores_x_node=$(((SLURM_NPROCS / SLURM_JOB_NUM_NODES ) + ( SLURM_NPROCS % SLURM_JOB_NUM_NODES > 0 )))

# Set OPEN_MPI_PROCESSOR_LIST based on cores_x_node
case $cores_x_node in
    24)
        # 24 cores x node
        OPEN_MPI_PROCESSOR_LIST="0,8,16,24,32,40,48,56,64,72,80,88,96,104,112,120,128,136,144,152,160,168,176,184"
        ;;
    48)
        # 48 cores x node
        OPEN_MPI_PROCESSOR_LIST="0,4,8,12,16,20,24,28,32,36,40,44,48,52,56,60,64,68,72,76,80,84,88,92,96,100,104,108,112,116,120,124,128,132,136,140,144,148,152,156,160,164,168,172,176,180,184,188"
        ;;
    72)
        # 72 cores x node
        OPEN_MPI_PROCESSOR_LIST="0,1,2,8,9,10,16,17,18,24,25,26,32,33,34,40,41,42,48,49,50,56,57,58,64,65,66,72,73,74,80,81,82,88,89,90,96,97,98,104,105,106,112,113,114,120,121,122,128,129,130,136,137,138,144,145,146,152,153,154,160,161,162,168,169,170,176,177,178,184,185,186"
        ;;
    96)
        # 96 cores x node
        OPEN_MPI_PROCESSOR_LIST="0,2,4,6,8,10,12,14,16,18,20,22,24,26,28,30,32,34,36,38,40,42,44,46,48,50,52,54,56,58,60,62,64,66,68,70,72,74,76,78,80,82,84,86,88,90,92,94,96,98,100,102,104,106,108,110,112,114,116,118,120,122,124,126,128,130,132,134,136,138,140,142,144,146,148,150,152,154,156,158,160,162,164,166,168,170,172,174,176,178,180,182,184,186,188,190"
        ;;
    120)
        # 120 cores x node
        OPEN_MPI_PROCESSOR_LIST="0,1,2,3,4,8,9,10,11,12,16,17,18,19,20,24,25,26,27,28,32,33,34,35,36,40,41,42,43,44,48,49,50,51,52,56,57,58,59,60,64,65,66,67,68,72,73,74,75,76,80,81,82,83,84,88,89,90,91,92,96,97,98,99,100,104,105,106,107,108,112,113,114,115,116,120,121,122,123,124,128,129,130,131,132,136,137,138,139,140,144,145,146,147,148,152,153,154,155,156,160,161,162,163,164,168,169,170,171,172,176,177,178,179,180,184,185,186,187,188"
        ;;
    144)
        # 144 cores x node
        OPEN_MPI_PROCESSOR_LIST="0,1,2,3,4,5,8,9,10,11,12,13,16,17,18,19,20,21,24,25,26,27,28,29,32,33,34,35,36,37,40,41,42,43,44,45,48,49,50,51,52,53,56,57,58,59,60,61,64,65,66,67,68,69,72,73,74,75,76,77,80,81,82,83,84,85,88,89,90,91,92,93,96,97,98,99,100,101,104,105,106,107,108,109,112,113,114,115,116,117,120,121,122,123,124,125,128,129,130,131,132,133,136,137,138,139,140,141,144,145,146,147,148,149,152,153,154,155,156,157,160,161,162,163,164,165,168,169,170,171,172,173,176,177,178,179,180,181,184,185,186,187,188,189"
        ;;
    168)
        # 168 cores x node
        OPEN_MPI_PROCESSOR_LIST="0,1,2,3,4,5,6,8,9,10,11,12,13,14,16,17,18,19,20,21,22,24,25,26,27,28,29,30,32,33,34,35,36,37,38,40,41,42,43,44,45,46,48,49,50,51,52,53,54,56,57,58,59,60,61,62,64,65,66,67,68,69,70,72,73,74,75,76,77,78,80,81,82,83,84,85,86,88,89,90,91,92,93,94,96,97,98,99,100,101,102,104,105,106,107,108,109,110,112,113,114,115,116,117,118,120,121,122,123,124,125,126,128,129,130,131,132,133,134,136,137,138,139,140,141,142,144,145,146,147,148,149,150,152,153,154,155,156,157,158,160,161,162,163,164,165,166,168,169,170,171,172,173,174,176,177,178,179,180,181,182,184,185,186,187,188,189,190"
        ;;
    192)
        # 192 cores x node (all physical cores; SMT is disabled)
        OPEN_MPI_PROCESSOR_LIST="0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47,48,49,50,51,52,53,54,55,56,57,58,59,60,61,62,63,64,65,66,67,68,69,70,71,72,73,74,75,76,77,78,79,80,81,82,83,84,85,86,87,88,89,90,91,92,93,94,95,96,97,98,99,100,101,102,103,104,105,106,107,108,109,110,111,112,113,114,115,116,117,118,119,120,121,122,123,124,125,126,127,128,129,130,131,132,133,134,135,136,137,138,139,140,141,142,143,144,145,146,147,148,149,150,151,152,153,154,155,156,157,158,159,160,161,162,163,164,165,166,167,168,169,170,171,172,173,174,175,176,177,178,179,180,181,182,183,184,185,186,187,188,189,190,191"
        ;;
    *)
        echo "Warning: Unsupported cores_x_node value: $cores_x_node"
        echo "Supported values: 24, 48, 72, 96, 120, 144, 168, 192"
        ;;
esac

echo "Using $cores_x_node cores per node"
echo "OPEN_MPI_PROCESSOR_LIST: $OPEN_MPI_PROCESSOR_LIST"

######################## OpenMPI/EFA settings ######################## 

cd /fsx/hello-world

mpicc hello-cpu.c -o hello-cpu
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
mpirun -np ${SLURM_NPROCS} --bind-to cpu-list:ordered --cpu-list "${OPEN_MPI_PROCESSOR_LIST}" ./hello-cpu
