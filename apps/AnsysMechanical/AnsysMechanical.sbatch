#!/bin/bash
#SBATCH --exclusive
#SBATCH --nodes=2
#SBATCH --ntasks=128
#SBATCH --constraint=hpc6id.32xlarge
#SBATCH --partition=hpc6id
#SBATCH --chdir=/fsx/slurm-out/mechanical

# ---------------------------------------------------------------------------
# Ansys Mechanical (MAPDL) launcher — distributed-memory parallel (DMP).
#
# Usage:
#   sbatch AnsysMechanical.sbatch [mechanical_version] [input_file]
#     mechanical_version  Ansys version dir under ${BASE_DIR}/ansys_inc (def v261)
#     input_file          MAPDL input deck (.dat). Any file it resumes (e.g. the
#                         matching <case>geom.db) must sit next to it.
#   Env knobs:
#     BASE_DIR          install/base root (default /fsx)
#     SCRATCH_MODE      auto | nvme | shared   (default auto)
#                       nvme/auto run the solve from node-local instance-store
#                       NVMe (SCRATCH_ROOT, mounted by ParallelCluster) when
#                       ALL nodes pass the scratch check below - faster for
#                       out-of-core solves and keeps heavy scratch I/O off the
#                       shared filesystem. shared never checks.
#     SCRATCH_ROOT      instance-store mount point (default /scratch).
#     SCRATCH_MIN_FREE_GIB  free space SCRATCH_ROOT needs on every node for the
#                       solve to run there, in GiB (default 300; 1 to 9999999).
#     ANSYS_COMPAT_DIR  dir with the legacy libs AL2023 lacks (see Readme.md);
#                       default ${BASE_DIR}/ansys_compat, used when it exists.
#     MAPDL_PERF        on | off (default on). on passes MAPDL's -perf on, as
#                       the command line runBench.py prints does: MAPDL then
#                       prints the S O L V E R   S T A T I S T I C S section of
#                       its closing statistics, whose Memory Option: line gives
#                       the memory mode the run is recorded with. off leaves it
#                       out, and the memory mode is unknown.
#     ANSYSLMD_LICENSE_FILE  the Ansys licence server, as <port>@<host>: set it
#                       in the shell you submit from (Readme.md, "Running under
#                       a job scheduler"). The default is only a placeholder.
#     SOURCE, DYNAMODB_RECORDER    see recorder section.
#     SOLVER_TYPE       solver family the recorder stores with the run, e.g.
#                       sparse-direct-symmetric or pcg-iterative. Set it on
#                       the submission, SOLVER_TYPE=pcg-iterative sbatch ...,
#                       so it does not carry over to the next model (Readme.md,
#                       "Recording results").
#
# IMPORTANT: submit as a regular user, NEVER root. The -ssh start method
# authenticates with the submitting user's inter-node SSH identity, and on
# ParallelCluster only the default user (ec2-user) has one - root has no key to
# offer, so the remote ranks never start. Least privilege applies regardless: a
# solver has no need for root.
# ---------------------------------------------------------------------------
if [ "$(id -u)" -eq 0 ]; then
    echo "ERROR: run this job as a regular user, not root." >&2
    echo "       The -ssh start method authenticates with the submitting user's inter-node" >&2
    echo "       SSH identity, and on ParallelCluster only the default user (ec2-user)" >&2
    echo "       has one; root has no key to offer, so the remote ranks never start." >&2
    echo "       Running a solver as root also violates least privilege for no benefit." >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# Solve-verdict library. Sourced rather than inlined so the success/failure
# boundary is unit-tested: see tests/test-mapdl-verdict.sh (no Slurm or licensed
# solver needed). Located early so a missing library fails BEFORE burning
# solver time and licence tokens. It also holds mapdl_wait_logind, the wait
# before MAPDL starts.
# ---------------------------------------------------------------------------
_verdict_lib="${MAPDL_VERDICT_LIB:-}"
_self_dir="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" 2>/dev/null && pwd)"
for _c in "${_verdict_lib}" \
          "${_self_dir}/lib/mapdl-verdict.sh" \
          "${SLURM_SUBMIT_DIR:-.}/lib/mapdl-verdict.sh" \
          "${SLURM_SUBMIT_DIR:-.}/apps/AnsysMechanical/lib/mapdl-verdict.sh"; do
    if [ -n "${_c}" ] && [ -r "${_c}" ]; then _verdict_lib="${_c}"; break; fi
done
if [ -z "${_verdict_lib}" ] || [ ! -r "${_verdict_lib}" ]; then
    echo "ERROR: cannot find lib/mapdl-verdict.sh, which decides whether the solve" >&2
    echo "       succeeded. Keep it next to this script (apps/AnsysMechanical/lib/)" >&2
    echo "       or point MAPDL_VERDICT_LIB at it. Refusing to run: without it this" >&2
    echo "       job cannot tell a completed benchmark from a failed one." >&2
    exit 1
fi
# shellcheck source=lib/mapdl-verdict.sh
. "${_verdict_lib}"

######################## EFA settings ########################
# `module` is undefined in non-login shells (cron/SSM/automation) - source it.
command -v module >/dev/null 2>&1 || source /etc/profile.d/modules.sh
export I_MPI_OFI_LIBRARY_INTERNAL=0
module load intelmpi
export I_MPI_DEBUG=5
export I_MPI_FABRICS=shm:ofi
# Pinning the provider makes EFA selection FAIL-CLOSED: if EFA is unavailable the
# job errors out instead of quietly falling back to TCP and reporting a slower
# result as if it were an EFA number. Remove this line and the fallback becomes
# silent again - keep it for benchmarking.
export I_MPI_OFI_PROVIDER=efa
export I_MPI_MULTIRAIL=1
#export FI_EFA_RECVWIN_SIZE=65536
export FI_EFA_FORK_SAFE=1
module load libfabric-aws
export INTELMPI_ROOT="$(dirname $(dirname $(which mpirun)))"
######################## EFA settings ########################

# The Ansys licence server, as <port>@<host>: set ANSYSLMD_LICENSE_FILE in the
# shell you submit from (Readme.md, "Running under a job scheduler"); sbatch
# passes it on to the job. The default is only a placeholder.
export ANSYSLMD_LICENSE_FILE=${ANSYSLMD_LICENSE_FILE:-"1055@<license-server>"}

mechanicalversion=${1:-"v261"}
input_file=${2:-"/fsx/.../your_file.dat"}
basedir=${BASE_DIR:-"/fsx"}
scratch_mode=${SCRATCH_MODE:-"auto"}
# Where node-local instance-store NVMe is mounted. ParallelCluster uses /scratch;
# override for clusters that mount it elsewhere.
scratch_root=${SCRATCH_ROOT:-"/scratch"}
# Free space, in GiB, SCRATCH_ROOT must have on EVERY node for the solve to run
# there (see the scratch check below). The default holds the whole of an in-core
# V26 Cluster solve on one node (MAPDL reported at most 231 GiB of disk space used)
# with room to spare. Out-of-core solves write several times more (0.5-1.2 TB for
# those models), and a node that runs out of scratch mid-solve fails the run, so
# for an out-of-core model set it to what the model writes on a node.
scratch_min_free_gib=${SCRATCH_MIN_FREE_GIB:-"300"}
# A whole number from 1 to 9999999: at most 7 digits keeps the comparison far
# inside the shell's integers, and 0 would let any free space pass.
case "${scratch_min_free_gib}" in
    *[!0-9]*|0|00|000|0000|00000|000000|0000000|????????*)
        echo "ERROR: SCRATCH_MIN_FREE_GIB='${scratch_min_free_gib}' is not a whole number of GiB" >&2
        echo "       from 1 to 9999999. It is the free space SCRATCH_ROOT needs on every node" >&2
        echo "       for the solve to use node-local NVMe scratch. Refusing to run rather" >&2
        echo "       than guess at it." >&2
        exit 1 ;;
esac

# MAPDL's -perf on, as in the command line runBench.py prints. Only with it does
# MAPDL 2026 R1 print the S O L V E R   S T A T I S T I C S section of its closing
# statistics, which holds the Memory Option: line the memory mode is read from
# (lib/mapdl-verdict.sh); without it the memory mode is recorded as unknown.
mapdl_perf=${MAPDL_PERF:-"on"}
case "${mapdl_perf}" in
    on)  mapdl_perf_args=( -perf on ) ;;
    off) mapdl_perf_args=() ;;
    *)
        echo "ERROR: MAPDL_PERF='${mapdl_perf}' is neither on nor off. on, the default, passes" >&2
        echo "       MAPDL's -perf on, whose solver statistics give the memory mode the run is" >&2
        echo "       recorded with; off leaves it out. Refusing to run rather than guess at it." >&2
        exit 1 ;;
esac

APP_BIN_PATH="${basedir}/ansys_inc/${mechanicalversion}/ansys/bin/mapdl"

# ---------------------------------------------------------------------------
# MAPDL needs a writable HOME, and with -dis/-ssh it must be the REAL home: the
# remote launch reads the user's ~/.ssh identity from it. An empty scratch HOME
# would satisfy "writable" and then break multi-node startup with a confusing
# authentication error, so recover the account's actual home and only fall back
# to a temporary one for a genuinely single-node run.
# ---------------------------------------------------------------------------
if [ -z "${HOME:-}" ] || [ ! -w "${HOME}" ]; then
    _real_home="$(getent passwd "$(id -un)" 2>/dev/null | cut -d: -f6)"
    if [ -n "${_real_home}" ] && [ -w "${_real_home}" ]; then
        export HOME="${_real_home}"
        echo "NOTE: HOME was unset/unwritable; recovered ${HOME} from the passwd database."
    elif [ "${SLURM_JOB_NUM_NODES:-1}" -gt 1 ]; then
        echo "ERROR: HOME is unset or not writable and the real home ('${_real_home:-unknown}')" >&2
        echo "       is unavailable. A multi-node -ssh launch needs the user's ~/.ssh identity" >&2
        echo "       from their real home, so a temporary HOME cannot work here." >&2
        echo "       Fix: submit as the cluster's default user with their home mounted, or" >&2
        echo "       export HOME=/path/to/that/home before sbatch." >&2
        exit 1
    else
        export HOME="$(mktemp -d)"
        echo "NOTE: HOME was unset/unwritable and the real home is unavailable; using the"
        echo "      temporary ${HOME}. This is only safe because this is a single-node run"
        echo "      (no ~/.ssh identity is needed)."
    fi
fi

# Legacy X11/Motif libraries Amazon Linux 2023 does not ship (see Readme.md for
# the one-time setup). Only prepended when the directory exists.
ANSYS_COMPAT_DIR=${ANSYS_COMPAT_DIR:-"${basedir}/ansys_compat"}
if [ -d "${ANSYS_COMPAT_DIR}" ]; then
    export LD_LIBRARY_PATH="${ANSYS_COMPAT_DIR}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi

# The instance type, from the instance metadata (IMDSv2). Each request gives up
# after 5 seconds (2 to connect), and -f turns an HTTP error into no answer. An
# answer cut off at that limit, or one that is not an instance type name (tested
# in the C locale: in some locales [a-z] leaves out i), a proxy's page for
# example, counts as none, so it never names the run directory or the NVMe
# scratch directory.
TOKEN=$(curl -fs --connect-timeout 2 --max-time 5 -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 21600") || TOKEN=""
instanceType=$(curl -fs --connect-timeout 2 --max-time 5 -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/instance-type) || instanceType=""
( LC_ALL=C; [[ "${instanceType}" =~ ^[a-z][a-z0-9-]*\.[a-z0-9-]+$ ]] ) || instanceType=""

# ---------------------------------------------------------------------------
# Cores per node on hpc8a.96xlarge and hpc7a.96xlarge. Their 192 cores sit in
# 24 CCDs of 8, one L3 cache each, and 24, 48, 72, 96, 120, 144, 168 and 192
# cores per node are the counts at which the flexible-cores lists spread the
# ranks evenly over the 24 CCDs (pin the ranks with those lists,
# I_MPI_PIN_PROCESSOR_LIST; this script sets none). When the instance metadata
# names one of those two types, any other count stops the job here, before the
# run directory, the scratch check and the solve. Each node's count is the one
# Slurm placed (SLURM_TASKS_PER_NODE, as for -machines below, which also fails
# the job when Slurm's placement cannot be read). Other instance types and
# sizes get no list and no check.
# When the metadata gives no instance type (no answer within those 5 seconds,
# an HTTP error, an answer cut off at that limit, or an answer that is not an
# instance type name) and a node's count is outside the set, lscpu decides: a
# node with 192 AMD cores (sockets x cores per socket) could be one of those
# two types, so the count is refused there too, and the refusal names both
# types and says why. Any other node runs it, with a one-line NOTE that the
# check was skipped: no run is refused only because the metadata did not
# answer.
# ---------------------------------------------------------------------------
_fc_types=""; _fc_by_lscpu=0; _fc_off=0
case "${instanceType}" in
    hpc8a.96xlarge|hpc7a.96xlarge) _fc_types="${instanceType}" ;;
esac
for _n in ${SLURM_TASKS_PER_NODE//,/ }; do   # a count outside the set ("abc": the -machines check's)
    case "${_n%%(*}" in 24|48|72|96|120|144|168|192|''|*[!0-9]*) ;; *) _fc_off=1 ;; esac
done
if [ "${_fc_off}" -eq 1 ] && [ -z "${instanceType}" ]; then
    _fc_amd192="$(LC_ALL=C lscpu 2>/dev/null | awk -F: '
        { k = $1; sub(/^[[:space:]]+/, "", k); v = $2; gsub(/^[[:space:]]+|[[:space:]]+$/, "", v) }
        k == "Vendor ID" { vendor = v }
        k == "Socket(s)" { sockets = v }
        k == "Core(s) per socket" { cores = v }
        END { if (vendor == "AuthenticAMD" && sockets ~ /^[0-9]+$/ && cores ~ /^[0-9]+$/ &&
                  sockets * cores == 192) print "yes" }')"
    if [ "${_fc_amd192}" = yes ]; then
        _fc_types="hpc8a.96xlarge or hpc7a.96xlarge"; _fc_by_lscpu=1
    else
        echo "NOTE: the instance metadata did not name the instance type, and lscpu does not show the" \
             "192 AMD cores of hpc8a.96xlarge and hpc7a.96xlarge, so their cores-per-node check" \
             "(Utils/flexible-cores) is skipped." >&2
    fi
fi
if [ -n "${_fc_types}" ]; then
    for _n in ${SLURM_TASKS_PER_NODE//,/ }; do
        _n="${_n%%(*}"   # "96(x2)" -> 96
        case "${_n}" in
            24|48|72|96|120|144|168|192) ;;
            ''|*[!0-9]*) ;;   # not a count: left to the -machines check below
            *)
                if [ "${_n}" -gt 192 ]; then
                    echo "ERROR: ${_n} tasks per node exceed the 192 cores of ${_fc_types}" >&2
                else
                    echo "ERROR: ${_n} cores per node load the 24 CCDs of ${_fc_types} unevenly" >&2
                fi
                if [ "${_fc_by_lscpu}" -eq 1 ]; then
                    echo "       (the instance metadata did not name the instance type, and this node has" >&2
                    echo "       192 AMD cores, as those two do; SLURM_TASKS_PER_NODE=${SLURM_TASKS_PER_NODE})." \
                         "On hpc8a.96xlarge and" >&2
                else
                    echo "       (SLURM_TASKS_PER_NODE=${SLURM_TASKS_PER_NODE}). On hpc8a.96xlarge and" >&2
                fi
                echo "       hpc7a.96xlarge run 24, 48, 72, 96, 120, 144, 168 or 192 cores per node," >&2
                echo "       the counts at which the flexible-cores lists spread the ranks evenly" >&2
                echo "       over the 24 CCDs (pin the ranks with those lists, I_MPI_PIN_PROCESSOR_LIST;" >&2
                echo "       Utils/flexible-cores). Set --ntasks to the node count times one of them," >&2
                echo "       e.g. --nodes=2 --ntasks=192 --ntasks-per-node=96: with --ntasks set, Slurm" >&2
                echo "       takes --ntasks-per-node only as a maximum. Refusing to run before the solve." >&2
                exit 1 ;;
        esac
    done
fi

# ---------------------------------------------------------------------------
# -machines host:cores list.
#
# Take the per-host task counts from Slurm itself (SLURM_TASKS_PER_NODE, e.g.
# "64(x2)" or "43,42") instead of dividing --ntasks by --nodes. A plain division
# only agrees with the real placement when the allocation is homogeneous and
# divisible; ceiling division would hand MAPDL MORE cores than were allocated
# (oversubscribing the nodes and over-drawing HPC licence tokens), while floor
# division would silently drop ranks. The recommended layouts in Readme.md are
# all homogeneous and divisible, so this normally reproduces the simple result -
# it just stays correct when they are not.
#
# This runs before the run directory and the scratch check, so a placement it
# refuses leaves neither behind.
# ---------------------------------------------------------------------------
expand_tasks_per_node() {   # "64(x2),32" -> "64 64 32"
    local spec="$1" part count reps r out=""
    [ -n "${spec}" ] || return 1
    local IFS=','
    for part in ${spec}; do
        if   [[ "${part}" =~ ^([0-9]+)\(x([0-9]+)\)$ ]]; then
            count="${BASH_REMATCH[1]}"; reps="${BASH_REMATCH[2]}"
        elif [[ "${part}" =~ ^([0-9]+)$ ]]; then
            count="${part}"; reps=1
        else
            return 1
        fi
        for (( r = 0; r < reps; r++ )); do out="${out} ${count}"; done
    done
    printf '%s\n' "${out# }"
}

mapfile -t _hosts < <(scontrol show hostnames="${SLURM_JOB_NODELIST}")
read -r -a _tpn <<< "$(expand_tasks_per_node "${SLURM_TASKS_PER_NODE:-}" || true)"

# FAIL CLOSED if Slurm's placement cannot be read. Redistributing the tasks
# ourselves would INVENT a placement rather than learn it, and guessing wrong means
# oversubscribed nodes and over-drawn licence tokens.
if [ "${#_tpn[@]}" -ne "${#_hosts[@]}" ]; then
    echo "ERROR: cannot determine the per-host task placement from Slurm." >&2
    echo "       SLURM_TASKS_PER_NODE='${SLURM_TASKS_PER_NODE:-unset}' expands to ${#_tpn[@]} entry/entries" >&2
    echo "       but SLURM_JOB_NODELIST='${SLURM_JOB_NODELIST:-unset}' has ${#_hosts[@]} host(s)." >&2
    echo "       Refusing to guess: an invented -machines list oversubscribes nodes and" >&2
    echo "       over-draws HPC licence tokens. Submit with an explicit homogeneous layout" >&2
    echo "       (--nodes=N --ntasks-per-node=C) so Slurm reports the placement, or query" >&2
    echo "       it authoritatively (e.g. scontrol show job \"\$SLURM_JOB_ID\")." >&2
    exit 1
fi

machines=""; _tpn_sum=0; _tpn_uniform=1
for _i in "${!_hosts[@]}"; do
    machines="${machines}:${_hosts[$_i]}:${_tpn[$_i]}"
    _tpn_sum=$(( _tpn_sum + _tpn[_i] ))
    [ "${_tpn[$_i]}" = "${_tpn[0]}" ] || _tpn_uniform=0
done
machines="${machines:1}"

if [ "${_tpn_sum}" -ne "${SLURM_NPROCS}" ]; then
    echo "ERROR: -machines totals ${_tpn_sum} cores but Slurm allocated ${SLURM_NPROCS}." >&2
    echo "       Refusing to run rather than over- or under-subscribing the allocation." >&2
    exit 1
fi
# Per-node count, meaningful ONLY when the allocation is homogeneous. Left empty
# for a heterogeneous layout so nothing downstream records one node's share as if
# it applied to all of them.
if [ "${_tpn_uniform}" -eq 1 ]; then
    export cores_x_node="${_tpn[0]}"
else
    export cores_x_node=""
    echo "NOTE: heterogeneous task placement (${machines}); cores_per_node is not a single value."
fi
echo "Task placement: ${machines} (total ${_tpn_sum} cores over ${#_hosts[@]} node(s); uniform=${_tpn_uniform})"

run_tag="${SLURM_JOB_ID}-${SLURM_JOB_NUM_NODES}x${instanceType}-${SLURM_NPROCS}-$(date "+%d-%m-%Y-%H-%M")"
shared_dir="$(readlink -m "${basedir}/${SLURM_JOB_NAME%.*}")/Run/${run_tag}"
if ! mkdir -p "${shared_dir}"; then
    echo "ERROR: cannot create the shared run directory '${shared_dir}'." >&2
    echo "       Check that ${basedir} is mounted and writable. Refusing to run: the" >&2
    echo "       solver log would have nowhere durable to land." >&2
    exit 1
fi

# --- working directory: node-local NVMe when available ----------------------
# MAPDL writes its scratch to the working directory, and in DMP every rank
# resolves the same PATH locally on its own node. Running from /scratch
# (ParallelCluster mounts the instance-store there, e.g. 4x3.8TB on Hpc6id)
# keeps out-of-core I/O local: measurably faster and no shared-FS contention.
# Verified single-node and multi-node; each node needs the dir created, and
# each node's scratch must be reclaimed afterwards (warm nodes are reused).
#
# A writable SCRATCH_ROOT is not enough: on a type without instance store it can
# be a plain directory on the root volume, and the solve would then write its
# scratch to EBS. So every node runs nvme_scratch_probe (one srun task per node):
# SCRATCH_ROOT must be a mount point, every disk under it local NVMe instance
# storage (ParallelCluster stripes the drives into one LVM volume; lsblk reports
# each one's model as "Amazon EC2 NVMe Instance Storage"), writable by the job
# user, with at least SCRATCH_MIN_FREE_GIB free. NVMe is used only when the number
# of DISTINCT host names that passed equals the node count: a node that printed
# nothing, or a second answer from the same host, cannot stand in for a node.
# Anything else runs from the shared run directory, as SCRATCH_MODE=shared does.
# shellcheck disable=SC2317  # runs on each node through srun (declare -f), not here
nvme_scratch_probe() {   # <root> <min_free_gib> -> "<host> ok: ..." or "<host> no: <why>"
    local root="$1" need="$2" host src disks free_kib free_gib
    host="$(hostname)"
    if [ ! -d "${root}" ]; then echo "${host} no: ${root} does not exist"; return 0; fi
    # The last mount listed at that point is the one on top: the one a path there reaches.
    src="$(findmnt -n -o SOURCE --mountpoint "${root}" 2>/dev/null | tail -n 1)"
    if [ -z "${src}" ]; then
        echo "${host} no: ${root} is not a mount point (a directory on another filesystem)"; return 0
    fi
    disks="$(lsblk -n -s -P -o TYPE,MODEL "${src}" 2>/dev/null | grep 'TYPE="disk"')"
    if [ -z "${disks}" ]; then echo "${host} no: ${root} (${src}) is on no local disk"; return 0; fi
    if grep -qv 'MODEL="Amazon EC2 NVMe Instance Storage' <<< "${disks}"; then
        echo "${host} no: ${root} (${src}) has a disk that is not local NVMe instance storage"; return 0
    fi
    if [ ! -w "${root}" ]; then echo "${host} no: ${root} is not writable by $(id -un)"; return 0; fi
    free_kib="$(df -Pk "${root}" 2>/dev/null | awk 'NR == 2 { print $4 }')"
    # 18 digits at most, so the arithmetic below cannot overflow; 10# reads it as decimal
    case "${free_kib}" in
        ''|*[!0-9]*|???????????????????*) echo "${host} no: cannot read the free space of ${root}"; return 0 ;;
    esac
    free_gib=$(( 10#${free_kib} / 1048576 ))
    # "ok" only when the test holds: a comparison the shell cannot evaluate answers no.
    if [ "${free_gib}" -ge "${need}" ] 2>/dev/null; then
        echo "${host} ok: ${root} on local NVMe instance storage (${src}), ${free_gib} GiB free"
    elif [ "${free_gib}" -lt "${need}" ] 2>/dev/null; then
        echo "${host} no: ${root} has ${free_gib} GiB free, under ${need} GiB"
    else
        echo "${host} no: cannot compare the ${free_gib} GiB free on ${root} with ${need} GiB"
    fi
}
workdir="${shared_dir}"
if [ "${scratch_mode}" != "shared" ]; then
    echo "NVMe scratch check (SCRATCH_MODE=${scratch_mode}): ${scratch_root} on each of the" \
         "${SLURM_JOB_NUM_NODES} node(s) must be a mount point on local NVMe instance storage," \
         "writable, with at least ${scratch_min_free_gib} GiB free"
    _probe="$(srun --ntasks=${SLURM_JOB_NUM_NODES} --ntasks-per-node=1 /bin/bash -c \
                "$(declare -f nvme_scratch_probe); nvme_scratch_probe \"\$@\"" nvme-scratch-probe \
                "${scratch_root}" "${scratch_min_free_gib}" 2>&1)"
    [ -n "${_probe}" ] && printf '%s\n' "${_probe}" | sed 's/^/  /'
    _passed="$(printf '%s\n' "${_probe}" | awk '$2 == "ok:" && !seen[$1]++ { n++ } END { print n + 0 }')"
    if [ "${_passed}" = "${SLURM_JOB_NUM_NODES}" ]; then
        workdir="${scratch_root}/mapdl-${run_tag}"
        srun --ntasks=${SLURM_JOB_NUM_NODES} --ntasks-per-node=1 mkdir -p "${workdir}"
        scratch_mode="nvme"
        echo "Using node-local NVMe scratch on all ${SLURM_JOB_NUM_NODES} node(s): ${workdir}"
    else
        echo "${_passed} of ${SLURM_JOB_NUM_NODES} node(s) passed the NVMe scratch check; using the shared filesystem."
        if [ "${scratch_mode}" = "nvme" ]; then
            echo "WARNING: SCRATCH_MODE=nvme requested but '${scratch_root}' is unavailable on some node; using shared filesystem." >&2
        fi
        scratch_mode="shared"
    fi
fi
echo "Execution directory is: ${workdir} (scratch: ${scratch_mode}; logs: ${shared_dir})"
cd "${workdir}"

cp "$0" "${shared_dir}/" 2>/dev/null
# inputs are read only by the master rank; symlinks into the workdir suffice
ln -sf "${input_file}" .
for aux in "$(dirname "${input_file}")"/*.db "$(dirname "${input_file}")"/checkver.mac; do
    [ -e "${aux}" ] && ln -sf "${aux}" .
done

echo "Drop caches on all nodes"
mpirun -np $SLURM_JOB_NUM_NODES -ppn 1 /bin/bash -c "sync && echo 3 | sudo tee /proc/sys/vm/drop_caches"

echo "Enabling Transparent Huge Pages (THP)"
mpirun -np $SLURM_JOB_NUM_NODES -ppn 1 /bin/bash -c "echo always | sudo tee /sys/kernel/mm/transparent_hugepage/enabled"

echo "Install missing lib (dnf on AL2023, yum on AL2)"
mpirun -np $SLURM_JOB_NUM_NODES -ppn 1 /bin/bash -c \
  "[ -e /usr/lib64/libGLU.so.1 ] || sudo dnf -y install mesa-libGLU 2>/dev/null || sudo yum -y install mesa-libGLU"

output_file="output-${SLURM_JOB_ID}.log"

# Wait while systemd-logind closes this user's session, before MAPDL starts
# (lib/mapdl-verdict.sh, mapdl_wait_logind, says why).
mapdl_wait_logind

# Ansys Mechanical gets the total number of cores from hostlist not from -np
_rec_t0="$(date +%s)"
"${APP_BIN_PATH}" -b "${mapdl_perf_args[@]}" -dis -mpi intelmpi -ssh -machines $machines -i $(basename ${input_file}) -o "${output_file}"
_rec_rc=$?
_rec_secs=$(( $(date +%s) - _rec_t0 ))

# ---------------------------------------------------------------------------
# Success detection — the OUTPUT decides, not the exit code. Several official
# benchmark decks stop at a fixed iteration count, making MAPDL print
# "*** ERROR *** The number of iterations exceeds N ... terminated at the
# user's request" and exit NON-ZERO after a perfectly good run; a killed or
# truncated run can conversely leave a zero status. Ansys's own runBench.py
# judges the output, and so do we. The rules and their edge cases live in
# lib/mapdl-verdict.sh and are covered by tests/test-mapdl-verdict.sh.
# ---------------------------------------------------------------------------
mapdl_solve_verdict "${output_file}" "${_rec_rc}"
mapdl_elapsed="${MAPDL_ELAPSED}"
memory_mode="$(mapdl_memory_mode "${output_file}")"
solve_ok="${MAPDL_SOLVE_OK}"
final_rc="${MAPDL_FINAL_RC}"
echo "rc=${_rec_rc} wall=${_rec_secs}s memory_mode=${memory_mode} $(mapdl_verdict_summary)"
if [ "${MAPDL_UNEXPECTED}" -gt 0 ]; then
    echo "Unexpected MAPDL error block(s) — first lines:" >&2
    mapdl_error_blocks "${output_file}" | grep -viE "${MAPDL_BENIGN_ERROR_RE}" | head -5 >&2
fi

# ---------------------------------------------------------------------------
# MAPDL's error logs on node-local scratch. Every MAPDL process writes its own
# file<N>.err in the working directory of the node it runs on, and the reclaim
# below deletes that directory. So, first, each node copies its own into
# <shared_dir>/<host>/ (the scratch check passed only distinct host names); then a
# name only one node holds moves up to <shared_dir>/, where a run on the shared
# filesystem has it, and a name more than one node holds stays under each <host>/,
# so no node's copy replaces another's. Best effort: a copy that fails prints a
# WARNING, and neither the reclaim nor the job's exit status changes.
# ---------------------------------------------------------------------------
keep_mapdl_error_logs() {   # <node-local workdir> <shared run dir>
    local src="$1" dest="$2" f same apart=0
    # shellcheck disable=SC2016  # the script is expanded by the bash on each node
    srun --ntasks="${SLURM_JOB_NUM_NODES}" --ntasks-per-node=1 /bin/bash -c '
        host="$(hostname)" copied=0 failed=0
        for f in "$1"/file*.err; do
            [ -f "${f}" ] || continue
            if mkdir -p "$2/${host}" && cp -p -- "${f}" "$2/${host}/"; then
                copied=$(( copied + 1 ))
            else
                failed=$(( failed + 1 ))
            fi
        done
        echo "${host}: ${copied} MAPDL error log(s) (file*.err) copied to $2"
        if [ "${failed}" -gt 0 ]; then
            echo "WARNING: ${host}: ${failed} MAPDL error log(s) (file*.err) not copied" >&2; exit 1
        fi' mapdl-error-logs "${src}" "${dest}" \
        || echo "WARNING: not every MAPDL error log (file*.err) was copied off the nodes' NVMe scratch; the reclaim deletes the rest." >&2
    for f in "${dest}"/*/file*.err; do
        [ -f "${f}" ] || continue
        same=( "${dest}"/*/"${f##*/}" )
        if [ "${#same[@]}" -eq 1 ] && [ ! -e "${dest}/${f##*/}" ]; then
            mv -- "${f}" "${dest}/"
        else
            apart=$(( apart + 1 ))
        fi
    done
    rmdir "${dest}"/*/ 2>/dev/null
    if [ "${apart}" -gt 0 ]; then
        echo "MAPDL error logs: ${apart} file(s) whose name another node also holds kept under ${dest}/<host>/"
    fi
    return 0
}

# ---------------------------------------------------------------------------
# Durable stage-out BEFORE reclaiming node-local scratch. When the solve ran on
# /scratch, the copy on the shared filesystem is the ONLY lasting record of it,
# so a failed copy must never be followed by `rm -rf`: keep the scratch, say
# exactly where it is, and fail the job.
# ---------------------------------------------------------------------------
if mapdl_stage_out "${output_file}" "${shared_dir}"; then
    if [ "${scratch_mode}" = "nvme" ]; then
        cd "${shared_dir}"
        keep_mapdl_error_logs "${workdir}" "${shared_dir}"
        srun --ntasks=${SLURM_JOB_NUM_NODES} --ntasks-per-node=1 \
          /bin/bash -c "rm -rf '${workdir}' && echo \"\$(hostname): local scratch reclaimed\""
    fi
else
    echo "ERROR: stage-out to '${shared_dir}' failed; NOT reclaiming node-local scratch." >&2
    echo "ERROR: the only copy of the solver output is on node $(hostname) at:" >&2
    echo "ERROR:   ${workdir}/${output_file}" >&2
    echo "ERROR: recover it before that node is reused or terminated, then replay the" >&2
    echo "ERROR: recorder with --run-dir <recovered dir>. Marking this job failed." >&2
    solve_ok=0
    [ "${final_rc}" -ne 0 ] || final_rc=4
fi

# ---------------------------------------------------------------------------
# The run's time is MAPDL's own Elapsed Time (sec): the time Ansys publishes, and
# the one to compare runs on. The wall clock around the mapdl command also counts
# the time outside MAPDL's clock, which is not constant (Readme.md, "Which time to
# compare"), so it is kept beside it, not instead of it. Only a run accepted
# overall gets a time - verified output, a final status of zero and a durable
# stage-out, the gate the recorder uses below - because a rejected solve can still
# print a positive Elapsed Time (a disk-full abort does).
# ---------------------------------------------------------------------------
if [ "${final_rc}" -eq 0 ] && [ "${solve_ok}" -eq 1 ]; then
    echo "Time to solution: ${mapdl_elapsed} s (MAPDL Elapsed Time); wall clock around mapdl: ${_rec_secs} s"
else
    echo "Time to solution: none (run not accepted, final_rc=${final_rc}); wall clock around mapdl: ${_rec_secs} s"
fi

# ---------------------------------------------------------------------------
# Record this benchmark to the AI-Powered HPC dataset (best-effort, non-fatal).
# Recording is gated on the OUTPUT-based success test above, not the exit code
# (which discards valid fixed-iteration benchmark runs). See
# apps/AnsysMechanical/dynamodb/README.md and apps/BENCHMARK-RECORDERS.md.
# ---------------------------------------------------------------------------
_recorder="${DYNAMODB_RECORDER:-}"
for _c in "${_recorder}" \
          "${SLURM_SUBMIT_DIR:-.}/dynamodb/record-benchmark.sh" \
          "${SLURM_SUBMIT_DIR:-.}/../dynamodb/record-benchmark.sh" \
          "${SLURM_SUBMIT_DIR:-.}/apps/AnsysMechanical/dynamodb/record-benchmark.sh"; do
    if [ -n "${_c}" ] && [ -x "${_c}" ]; then _recorder="${_c}"; break; fi
done
# Recorder eligibility means the run was ACCEPTED OVERALL, not merely that the
# output looked complete: verified output AND a final status of zero AND a durable
# stage-out. A job the scheduler reports as failed must never contribute a
# benchmark row, otherwise a failure silently becomes training data.
if [ "${final_rc}" -eq 0 ] && [ "${solve_ok}" -eq 1 ] \
   && [ -n "${_recorder}" ] && [ -x "${_recorder}" ]; then
    _rec_args=( --char memory_mode="${memory_mode}" --char scratch_mode="${scratch_mode}" )
    # The recorded time_to_solution_seconds is MAPDL's own Elapsed Time (sec); the
    # verdict above guarantees it is positive when solve_ok=1. It is also stored as
    # mapdl_elapsed_seconds, and the wall clock around the mapdl command beside it
    # as wall_clock_seconds.
    [ -n "${mapdl_elapsed}" ] && _rec_args+=( --metric mapdl_elapsed_seconds="${mapdl_elapsed}" )
    _rec_args+=( --metric wall_clock_seconds="${_rec_secs}" )
    # cores_per_node is only meaningful when EVERY node got the same count.
    # Recording one node's share as if it were uniform would misdescribe a
    # heterogeneous allocation, so record the real layout instead.
    if [ "${_tpn_uniform}" -eq 1 ] && [ -n "${cores_x_node:-}" ]; then
        _rec_args+=( --cores-per-node "${cores_x_node}" )
    else
        _rec_args+=( --char task_placement="${machines}" )
        echo "NOTE: heterogeneous task placement; recording task_placement instead of cores_per_node." >&2
    fi
    MECHANICAL_VERSION="${mechanicalversion}" BENCHMARK_CASE="$(basename "${input_file%.*}")" \
    TIME_TO_SOLUTION="${mapdl_elapsed}" RUN_DIR="${shared_dir}" "${_recorder}" "${_rec_args[@]}" \
        || echo "NOTE: benchmark recorder failed (non-fatal); the solve was unaffected." >&2
elif [ "${final_rc}" -ne 0 ]; then
    echo "NOTE: run not accepted (solver rc=${_rec_rc}, final rc=${final_rc}); skipping benchmark recording." >&2
elif [ "${solve_ok}" -ne 1 ]; then
    echo "NOTE: solve not verified (rc=${_rec_rc}); skipping benchmark recording." >&2
else
    echo "NOTE: benchmark recorder not found; set DYNAMODB_RECORDER=/path/to/record-benchmark.sh to record." >&2
fi

# Exit with the verdict's status: a verified-complete run is a success even when
# MAPDL's exit code is non-zero (fixed-iteration decks), an unverified run is a
# failure even when MAPDL returned 0, and an unrelated non-zero status is passed
# through untouched. See lib/mapdl-verdict.sh for the full table.
exit "${final_rc}"
