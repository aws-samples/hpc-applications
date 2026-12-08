#!/bin/bash
#SBATCH --exclusive
#SBATCH -t 99:00:00
#SBATCH --nodes=2
#SBATCH --ntasks=128
#SBATCH --constraint=hpc6id.32xlarge
#SBATCH --partition=hpc6id

input_file=${1:-"/fsx/abaqus/s4e/Model/s4e.inp"}
abaqus_version=${2:-"2022"}
basedir=${BASE_DIR:-"/fsx"}
abaqus_bin=${ABAQUS_BIN:-"${basedir}/SIMULIA/EstProducts/${abaqus_version}/linux_a64/code/bin/SMALauncher"}
mp_host_split=${MP_HOST_SPLIT:-""}
threads_mpi=${THREADS_MPI:-""}
verbose=${VERBOSE:-""}
dsls_license=${DSLS_LICENSE:-"/fsx/SIMULIA/EstProducts/2022/linux_a64/SMA/site/DSLicSrv.txt"}

module load intelmpi
export I_MPI_FABRICS=shm:ofi
export I_MPI_OFI_PROVIDER=efa
export I_MPI_MULTIRAIL=1
module load libfabric-aws

# The instance type, from the instance metadata (IMDSv2), for the run
# directory's name only. Each request gives up after 5 seconds (2 to connect),
# and -f turns an HTTP error into no answer. An answer cut off at that limit,
# or one that is not an instance type name (tested in the C locale: in some
# locales [a-z] leaves out i), a proxy's page for example, counts as none, so
# it never names the run directory; the name then has no instance type, and
# the job goes on.
TOKEN=$(curl -fs --connect-timeout 2 --max-time 5 -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 21600") || TOKEN=""
instanceType=$(curl -fs --connect-timeout 2 --max-time 5 -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/instance-type) || instanceType=""
( LC_ALL=C; [[ "${instanceType}" =~ ^[a-z][a-z0-9-]*\.[a-z0-9-]+$ ]] ) || instanceType=""
workdir="$(readlink -m "${basedir}/${SLURM_JOB_NAME%.*}")/$(basename ${input_file%.*})/${SLURM_JOB_ID}-${SLURM_JOB_NUM_NODES}x${instanceType}-${SLURM_NPROCS}-$(date "+%d-%m-%Y-%H-%M")"

echo "Execution directory is: ${workdir}"
mkdir -p "${workdir}" && cd "${workdir}"

export cores_x_node=$(((SLURM_NPROCS / SLURM_JOB_NUM_NODES ) + ( SLURM_NPROCS % SLURM_JOB_NUM_NODES > 0 )))

SCRATCH_BASE=$(mount | grep ephemeral | awk '{print $3}')
if [[ $? != 0 ]]; then
    echo "Scratch failed."
    exit 1
elif [[ $SCRATCH_BASE ]]; then
    export SCRATCH_DIR="${SCRATCH_BASE}/scratch-$SLURM_JOB_ID"
    mkdir -p "${SCRATCH_DIR}"
    export TMPDIR="${SCRATCH_DIR}"
else
    export SCRATCH_DIR="${workdir}/scratch-$SLURM_JOB_ID"
    mkdir -p "${SCRATCH_DIR}"
    export TMPDIR="${SCRATCH_DIR}"
fi

cp $0 .
ln -s "${input_file}" .

echo "Drop caches on all nodes"
mpirun -np $SLURM_JOB_NUM_NODES -ppn 1 /bin/bash -c "sync && echo 3 | sudo tee /proc/sys/vm/drop_caches"

echo "Enabling Transparent Huge Pages (THP)"
mpirun -np $SLURM_JOB_NUM_NODES -ppn 1 /bin/bash -c "echo always | sudo tee /sys/kernel/mm/transparent_hugepage/enabled"


    cat > abaqus_v6.env << EOF
# System-Wide ABAQUS Environment File
dsls_license_config="${dsls_license}"
mp_rsh_command='ssh -n -l %U %H %C'
mp_host_list=$(scontrol show nodes $SLURM_NODELIST | grep NodeHostName= | awk -v cores="$cores_x_node" -F" |=" 'BEGIN { printf "["; out="" } { out=out"[\x27"$7"\x27,"cores"]," } END { t=length(out); printf substr(out,0,t-1); print "]"; }')
EOF

[ -z "$mp_host_split" ] || echo "mp_host_split=$mp_host_split" >> abaqus_v6.env
[ -z "$threads_mpi" ] || echo "threads_per_mpi_process=$threads_mpi" >> abaqus_v6.env
[ -z "$verbose" ] || echo "verbose=$verbose" >> abaqus_v6.env
[ -z "$SCRATCH_DIR" ] || echo "scratch=\"${SCRATCH_DIR}\"" >> abaqus_v6.env

cat >> abaqus_v6.env << EOF
mp_mpi_implementation = IMPI
cpus=${SLURM_NPROCS}
mp_mpirun_path = {IMPI: "$(which mpirun)"}
mp_mpirun_options='-bootstrap ssh'
mp_mode = MPI
standard_parallel = ALL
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

"${abaqus_bin}" input=$(basename ${input_file}) interactive -job $(basename ${input_file%.*}) | tee $(basename ${input_file%.*}).log

rm -rf "${SCRATCH_DIR}"                                