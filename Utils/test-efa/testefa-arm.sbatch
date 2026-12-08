#!/bin/sh
#SBATCH --job-name=hello-world-job
#SBATCH --ntasks=4
#SBATCH --output=%x_%j.out

#######################
## EFA / MPI SETTINGS ##
########################

module load openmpi5
module load libfabric-aws
export FI_LOG_LEVEL=debug
export OMPI_MCA_mtl_ofi_verbose=100

########################
## EFA / MPI SETTINGS ##
########################

# The run's MPI, libfabric, EFA and Slurm settings, to compare runs: only these, since the job's environment
# is the submitting shell's, which can hold credentials (SLURM_JWT is a credential too).
env | grep -E '^((FI|I_MPI|INTELMPI|MPI|OMPI|PMIX|UCX|SLURM|SLURMD)_[A-Za-z0-9_]*|PATH|LD_LIBRARY_PATH|LOADEDMODULES)=' \
    | grep -v '^SLURM_JWT=' > env.txt

echo "recv_bytes before the mpi job:"
cat /sys/class/infiniband/*/ports/1/hw_counters/recv_bytes

mpirun ./ring.exe

echo "recv_bytes after the mpi job:"
cat /sys/class/infiniband/*/ports/1/hw_counters/recv_bytes


