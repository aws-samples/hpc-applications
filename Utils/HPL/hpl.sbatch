#!/bin/bash
#SBATCH --job-name=hpl
#SBATCH --constraint=hpc8a.96xlarge
#SBATCH --partition=hpc8a
#SBATCH --nodes=2
#SBATCH --ntasks=384
#SBATCH --exclusive
#SBATCH --output=hpl-%j.out

#############################################################
# Parametric HPL launcher for hpc8a.96xlarge
#
# All parameters can be overridden via environment variables:
#
#   HPL_MPI=openmpi|openmpi5|intelmpi  (default: openmpi)
#   HPL_NB=384                         (default: 384)
#   HPL_MEM_FRACTION=0.78              (default: 0.78)
#   HPL_N=400000                       (override auto-calc)
#   HPL_P=12                           (override auto-calc)
#   HPL_Q=32                           (override auto-calc)
#   HPL_BCAST=1                        (default: 1 = 1ringM)
#   HPL_DEPTH=0                        (default: 0)
#   HPL_PFACT=2                        (default: 2 = Right)
#   HPL_RFACT=1                        (default: 1 = Crout)
#   HPL_NBMIN=4                        (default: 4)
#   HPL_SWAP=2                         (default: 2 = mix)
#
# Examples:
#   sbatch hpl.sbatch
#   HPL_MPI=intelmpi sbatch -N 4 -n 768 hpl.sbatch
#   HPL_NB=256 HPL_MEM_FRACTION=0.80 sbatch hpl.sbatch
#   HPL_P=12 HPL_Q=32 sbatch hpl.sbatch
#############################################################

############################################################
# Defaults
############################################################
: "${HPL_MPI:=openmpi}"
: "${HPL_NB:=384}"
: "${HPL_MEM_FRACTION:=0.78}"
: "${HPL_BCAST:=1}"
: "${HPL_DEPTH:=0}"
: "${HPL_PFACT:=2}"
: "${HPL_RFACT:=1}"
: "${HPL_NBMIN:=4}"
: "${HPL_SWAP:=2}"

############################################################
# MPI setup + EFA settings
# Intel MPI: exports must come before module loads so that
# libfabric-aws picks up I_MPI_OFI_LIBRARY_INTERNAL=0
# Open MPI: the module is loaded without a version, so the job takes the
# node's release of that series, and prints the module it loaded.
############################################################
loaded_module() {   # <name>: the loaded module <name> or <name>/<version>, or nothing
    local rest="${LOADEDMODULES:-}:" m found=""
    while [ -n "${rest}" ]; do
        m="${rest%%:*}"; rest="${rest#*:}"
        case "${m}" in "$1"|"$1"/*) found="${m}" ;; esac
    done
    printf '%s' "${found}"
}
case "${HPL_MPI}" in
    openmpi)
        module load openmpi
        module load libfabric-aws
        OMPI_LOADED="$(loaded_module openmpi)"
        echo "Open MPI module: ${OMPI_LOADED:-none loaded}"
        HPL_BIN="/fsx/HPL-OpenMPI/bin/Linux_AMD_OpenMPI/xhpl"
        ;;
    openmpi5)
        module load openmpi5
        module load libfabric-aws
        OMPI_LOADED="$(loaded_module openmpi5)"
        echo "Open MPI module: ${OMPI_LOADED:-none loaded}"
        HPL_BIN="/fsx/HPL-OpenMPI5/bin/Linux_AMD_OpenMPI5/xhpl"
        ;;
    intelmpi)
        export I_MPI_OFI_LIBRARY_INTERNAL=0
        module load intelmpi
        module load libfabric-aws
        export I_MPI_DEBUG=5
        export I_MPI_FABRICS=shm:ofi
        export I_MPI_OFI_PROVIDER=efa
        export I_MPI_MULTIRAIL=1
        export I_MPI_PIN=1
        export I_MPI_PIN_DOMAIN=core
        export I_MPI_PIN_ORDER=compact
        HPL_BIN="/fsx/HPL-IntelMPI/bin/Linux_AMD_IntelMPI/xhpl"
        ;;
    *)
        echo "ERROR: Unknown HPL_MPI=${HPL_MPI}. Use openmpi, openmpi5, or intelmpi."
        exit 1
        ;;
esac

############################################################
# Runtime libraries
############################################################
AOCC_DIR="/fsx/aocc/aocc-compiler-5.1.0"
AOCL_DIR="/fsx/aocl/5.1.0"
export LD_LIBRARY_PATH="${AOCC_DIR}/lib:${AOCL_DIR}/lib:${LD_LIBRARY_PATH}"

export BLIS_ARCH_TYPE=zen5
export BLIS_NUM_THREADS=1
export OMP_NUM_THREADS=1

############################################################
# System tuning
############################################################
sudo sysctl -w vm.nr_hugepages=40000 2>/dev/null || true
echo always | sudo tee /sys/kernel/mm/transparent_hugepage/enabled 2>/dev/null || true
echo always | sudo tee /sys/kernel/mm/transparent_hugepage/defrag 2>/dev/null || true

############################################################
# Compute parameters
############################################################
MEM_PER_NODE_GB=768
NB=${HPL_NB}
TOTAL_RANKS=${SLURM_NPROCS}
CORES_PER_NODE=$(((SLURM_NPROCS / SLURM_JOB_NUM_NODES) + (SLURM_NPROCS % SLURM_JOB_NUM_NODES > 0)))

# N
if [ -n "${HPL_N}" ]; then
    N=${HPL_N}
else
    N=$(awk -v nodes="$SLURM_JOB_NUM_NODES" -v mem_gb="$MEM_PER_NODE_GB" \
           -v nb="$NB" -v frac="$HPL_MEM_FRACTION" \
        'BEGIN { n=int(sqrt(frac*nodes*mem_gb*1024*1024*1024/8)/nb)*nb; print n }')
fi

# P x Q
if [ -n "${HPL_P}" ] && [ -n "${HPL_Q}" ]; then
    P=${HPL_P}
    Q=${HPL_Q}
else
    P=$(awk -v ranks="$TOTAL_RANKS" \
        'BEGIN { sq=int(sqrt(ranks)); p=1; for(i=sq;i>=1;i--) if(ranks%i==0){p=i;break}; print p }')
    Q=$((TOTAL_RANKS / P))
fi

############################################################
# Working directory on shared filesystem
############################################################
# The instance type, from the instance metadata (IMDSv2), for the run
# directory's name and the run's header line only. Each request gives up after
# 5 seconds (2 to connect), and -f turns an HTTP error into no answer. An
# answer cut off at that limit, or one that is not an instance type name
# (tested in the C locale: in some locales [a-z] leaves out i), a proxy's page
# for example, counts as none: the name then has no instance type, and the job
# goes on.
TOKEN=$(curl -fs --connect-timeout 2 --max-time 5 -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 21600") || TOKEN=""
instanceType=$(curl -fs --connect-timeout 2 --max-time 5 -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/instance-type) || instanceType=""
( LC_ALL=C; [[ "${instanceType}" =~ ^[a-z][a-z0-9-]*\.[a-z0-9-]+$ ]] ) || instanceType=""
WORK_DIR="/fsx/HPL-Run/${SLURM_JOB_NAME%.*}/${SLURM_JOB_ID}-${SLURM_JOB_NUM_NODES}x${instanceType}-${SLURM_NPROCS}-$(date '+%d-%m-%Y-%H-%M')"
mkdir -p "$WORK_DIR"
cp "$HPL_BIN" "$WORK_DIR/"
cd "$WORK_DIR"

############################################################
# Generate HPL.dat
############################################################
cat > HPL.dat <<EOF
HPLinpack benchmark input file
Innovative Computing Laboratory, University of Tennessee
HPL.out      output file name (if any)
6            device out (6=stdout,7=stderr,file)
1            # of problems sizes (N)
${N}         Ns
1            # of NBs
${NB}        NBs
0            PMAP process mapping (0=Row-,1=Column-major)
1            # of process grids (P x Q)
${P}         Ps
${Q}         Qs
16.0         threshold
1            # of panel fact
${HPL_PFACT}            PFACTs (0=left, 1=Crout, 2=Right)
1            # of recursive stopping criteria
${HPL_NBMIN}            NBMINs (>= 1)
1            # of panels in recursion
2            NDIVs
1            # of recursive panel fact.
${HPL_RFACT}            RFACTs (0=left, 1=Crout, 2=Right)
1            # of broadcast
${HPL_BCAST}            BCASTs (0=1rg,1=1rM,2=2rg,3=2rM,4=Lng,5=LnM)
1            # of lookahead depth
${HPL_DEPTH}            DEPTHs (>=0)
${HPL_SWAP}            SWAP (0=bin-exch,1=long,2=mix)
64           swapping threshold
0            L1 in (0=transposed,1=no-transposed) form
0            U  in (0=transposed,1=no-transposed) form
1            Equilibration (0=no,1=yes)
8            memory alignment in double (> 0)
EOF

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

############################################################
# Run
############################################################
echo "==> HPL | MPI=${HPL_MPI} | ${SLURM_JOB_NUM_NODES} x ${instanceType}"
echo "    N=${N} NB=${NB} P=${P} Q=${Q} ranks=${TOTAL_RANKS}"
echo "    BCAST=${HPL_BCAST} DEPTH=${HPL_DEPTH} PFACT=${HPL_PFACT} RFACT=${HPL_RFACT}"
echo "    WORK_DIR=${WORK_DIR}"

case "${HPL_MPI}" in
    openmpi|openmpi5)
        mpirun -np ${TOTAL_RANKS} \
            -npernode ${CORES_PER_NODE} \
            --map-by core \
            --bind-to core \
            -x LD_LIBRARY_PATH \
            -x BLIS_ARCH_TYPE \
            -x BLIS_NUM_THREADS \
            -x OMP_NUM_THREADS \
            ./xhpl
        ;;
    intelmpi)
        mpirun -np ${TOTAL_RANKS} -ppn ${CORES_PER_NODE} ./xhpl
        ;;
esac
