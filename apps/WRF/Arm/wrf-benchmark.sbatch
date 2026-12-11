#!/bin/bash
# WRF CONUS benchmark launcher for AWS Graviton (Arm)
# Works for hpc7g (Graviton3E) and m8g / r8g (Graviton4). Select the build
# via WRF_ENV and the benchmark case via BENCHMARK (12km or 2.5km).
#
# The env script pointed to by WRF_ENV knows which OpenMPI to load — this
# script is MPI-version agnostic. For Graviton4 use the -ompi5 env script
# (Graviton4 at 192 ranks per node needs OpenMPI 5).
#
# Examples:
#   # Graviton3E, CONUS 12km (default), OpenMPI 4
#   WRF_ENV=/fsx/wrf/aarch64-graviton3/wrf-4.6.1-env.sh \
#       sbatch -p hpc7g -N 4 --ntasks-per-node=64 wrf-benchmark.sbatch
#
#   # Graviton4, CONUS 2.5km, OpenMPI 5
#   WRF_ENV=/fsx/wrf/aarch64-graviton4-ompi5/wrf-4.6.1-ompi5-env.sh BENCHMARK=2.5km \
#       sbatch -p m8g -N 4 --ntasks-per-node=192 wrf-benchmark.sbatch

#SBATCH --job-name=wrf-arm
#SBATCH -p hpc7g
#SBATCH --nodes=4
#SBATCH --ntasks-per-node=64
#SBATCH --time=04:00:00
#SBATCH --exclusive

set -euo pipefail

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
WRF_ENV="${WRF_ENV:-/fsx/wrf/aarch64-graviton3/wrf-4.6.1-env.sh}"
BENCHMARK="${BENCHMARK:-12km}"   # 12km | 2.5km
basedir="${BASE_DIR:-/fsx/wrf}"
TOTAL_CORES=$(( SLURM_JOB_NUM_NODES * SLURM_NTASKS_PER_NODE ))

case "$BENCHMARK" in
    12km)  CONUS_DIR="${CONUS_DIR:-/fsx/wrf/conus_12km}";  GRID="425x300";  DT="60s"  ;;
    2.5km) CONUS_DIR="${CONUS_DIR:-/fsx/wrf/conus_2.5km}"; GRID="1501x1201"; DT="15s" ;;
    *) echo "ERROR: BENCHMARK must be 12km or 2.5km (got: $BENCHMARK)"; exit 1 ;;
esac

# ---------------------------------------------------------------------------
# Working directory
# ---------------------------------------------------------------------------
# The instance type, from the instance metadata (IMDSv2), for the run
# directory's name, the job log and the report only. Each request gives up
# after 5 seconds (2 to connect), and -f turns an HTTP error into no answer. An
# answer that is not an instance type name (tested in the C locale: in some
# locales [a-z] leaves out i) counts as none, so it never names the run
# directory. With no instance type the job goes on.
TOKEN=$(curl -fs --connect-timeout 2 --max-time 5 -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 21600") || TOKEN=""
instanceType=$(curl -fs --connect-timeout 2 --max-time 5 -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/instance-type) || instanceType=""
( LC_ALL=C; [[ "${instanceType}" =~ ^[a-z][a-z0-9-]*\.[a-z0-9-]+$ ]] ) || instanceType=""
workdir="${basedir}/Run/${SLURM_JOB_NAME%.*}/${SLURM_CLUSTER_NAME}/${SLURM_JOB_ID}-${SLURM_JOB_NUM_NODES}x${instanceType}-${TOTAL_CORES}-$(date "+%d-%m-%Y-%H-%M")"

echo "=== WRF CONUS ${BENCHMARK} Benchmark (Arm, grid ${GRID}, dt ${DT}) ==="
echo "Nodes: ${SLURM_JOB_NUM_NODES}, Cores/node: ${SLURM_NTASKS_PER_NODE}, Total: ${TOTAL_CORES}"
echo "Instance: ${instanceType}"
echo "WRF_ENV:  ${WRF_ENV}"
echo "CONUS_DIR: ${CONUS_DIR}"
echo "Run dir:  ${workdir}"
mkdir -p "${workdir}" && cd "${workdir}"

cp "$0" .

# ---------------------------------------------------------------------------
# Environment — source WRF env script (it handles MPI selection + PATH),
# then load libfabric-aws for the EFA provider libraries.
# ---------------------------------------------------------------------------
set +euo pipefail
source /etc/profile.d/modules.sh 2>/dev/null || . /usr/share/Modules/init/bash 2>/dev/null || true
source "$WRF_ENV"
module load libfabric-aws 2>/dev/null || true
set -euo pipefail

which mpirun
mpirun --version 2>&1 | head -1

# ---------------------------------------------------------------------------
# EFA / OFI tuning
# ---------------------------------------------------------------------------
export FI_PROVIDER=efa
export FI_EFA_USE_DEVICE_RDMA=1
export RDMAV_FORK_SAFE=1

# WRF was built as dm+sm (hybrid MPI+OpenMP). We run it pure-MPI here — one
# MPI rank per core with OMP_NUM_THREADS=1 — which is the configuration that
# gets the best performance on Graviton, and the one the README's Graviton
# results used.
export OMP_NUM_THREADS=1

# Use SSH bootstrap for OpenMPI rather than Slurm/prterun: mpirun starts the
# ranks over ssh on the hosts of the hostfile below, as the Fluent Arm launcher
# does.
# NOTE: no `--bind-to core`: for hpc7g (Graviton3E), and on Graviton4 too,
# OpenMPI's default binding policy places the ranks.
#        OMPI5 rejects duplicate --map-by flags — put --map-by only on
# solver mpirun calls, not on MPI_FLAGS (so ppr:1:node prep calls can override).
MPI_FLAGS="--mca plm_rsh_agent ssh --mca pml cm --mca mtl ofi --mca btl ^tcp,openib"
MPI_FLAGS="$MPI_FLAGS -x PATH -x LD_LIBRARY_PATH -x WRF_DIR -x OMP_NUM_THREADS"
MPI_FLAGS="$MPI_FLAGS -x FI_PROVIDER -x FI_EFA_USE_DEVICE_RDMA -x RDMAV_FORK_SAFE"

# ---------------------------------------------------------------------------
# Prepare case
# ---------------------------------------------------------------------------
echo "=== Preparing CONUS ${BENCHMARK} case ==="
if [ ! -f "$CONUS_DIR/wrfinput_d01" ]; then
    echo "ERROR: CONUS ${BENCHMARK} data not found at $CONUS_DIR"
    if [ "$BENCHMARK" = "2.5km" ]; then
        echo "Download manually from NCAR:"
        echo "  mkdir -p $CONUS_DIR && cd $CONUS_DIR"
        echo "  curl -LO https://www2.mmm.ucar.edu/wrf/users/benchmark/v44/v4.4_bench_conus2.5km.tar.gz"
        echo "  tar xzf v4.4_bench_conus2.5km.tar.gz && mv v4.4_bench_conus2.5km/* . && rmdir v4.4_bench_conus2.5km"
    else
        echo "Run the build script first (it downloads the 12km benchmark data)."
    fi
    exit 1
fi

ln -sf "$CONUS_DIR"/wrfinput_d01 .
ln -sf "$CONUS_DIR"/wrfbdy_d01 .
cp "$CONUS_DIR"/namelist.input .

# Link WRF run files
ln -sf "$WRF_DIR"/test/em_real/RRTMG_* . 2>/dev/null || true
ln -sf "$WRF_DIR"/test/em_real/*.TBL . 2>/dev/null || true
ln -sf "$WRF_DIR"/test/em_real/ozone* . 2>/dev/null || true
ln -sf "$WRF_DIR"/test/em_real/CAMtr_volume_mixing_ratio* . 2>/dev/null || true
# Thompson microphysics data files (only present in 2.5km benchmark tarball)
for f in "$CONUS_DIR"/*.dat; do
    [ -f "$f" ] && ln -sf "$f" .
done

wrf_exe="$WRF_DIR/test/em_real/wrf.exe"
[ -x "$wrf_exe" ] || wrf_exe="$WRF_DIR/run/wrf.exe"
echo "WRF executable: $wrf_exe"

# ---------------------------------------------------------------------------
# Build hostfile
# ---------------------------------------------------------------------------
# Build hostfile with slots per node (required for SSH bootstrap)
scontrol show nodes $SLURM_NODELIST | grep NodeHostName= | awk '{print $2}' | sed 's/NodeHostName=//' | \
    awk -v n="$SLURM_NTASKS_PER_NODE" '{print $0" slots="n}' > hostfile
echo "Hostfile:"
cat hostfile

# ---------------------------------------------------------------------------
# System prep
# ---------------------------------------------------------------------------
echo "=== Drop caches and enable THP ==="
# Once per node, with passwordless sudo (sudo -n never waits for a password). Without it the
# run goes on without these two settings, and the NOTE below says so.
mpirun -np $SLURM_JOB_NUM_NODES --map-by ppr:1:node --hostfile hostfile $MPI_FLAGS /bin/bash -c \
    "sync && echo 3 | sudo -n tee /proc/sys/vm/drop_caches >/dev/null && \
     echo always | sudo -n tee /sys/kernel/mm/transparent_hugepage/enabled >/dev/null" \
    || echo "NOTE: could not drop the page cache or enable transparent huge pages (this needs passwordless sudo); the run goes on without them." >&2

ulimit -s unlimited

get_timestamp() { date +%s.%N; }
elapsed_seconds() { echo "$2 $1" | awk '{printf "%.2f", $1 - $2}'; }

# Wait while systemd-logind closes this user's session, before WRF starts:
# lib/wrf-logind-wait.sh, whose header says why. Point WRF_LOGIND_WAIT_LIB at
# it if it isn't found automatically.
_wait_lib="${WRF_LOGIND_WAIT_LIB:-}"
for _c in "${_wait_lib}" \
          "${SLURM_SUBMIT_DIR:-.}/../lib/wrf-logind-wait.sh" \
          "${SLURM_SUBMIT_DIR:-.}/lib/wrf-logind-wait.sh" \
          "${SLURM_SUBMIT_DIR:-.}/apps/WRF/lib/wrf-logind-wait.sh"; do
    if [ -n "${_c}" ] && [ -r "${_c}" ]; then _wait_lib="${_c}"; break; fi
done
# shellcheck source=../lib/wrf-logind-wait.sh
if [ -n "${_wait_lib}" ] && [ -r "${_wait_lib}" ] && . "${_wait_lib}" \
        && declare -F wrf_wait_logind > /dev/null; then
    wrf_wait_logind
else
    echo "NOTE: lib/wrf-logind-wait.sh not found, so no wait while systemd-logind closes this user's session; set WRF_LOGIND_WAIT_LIB=/path/to/apps/WRF/lib/wrf-logind-wait.sh." >&2
fi

# ---------------------------------------------------------------------------
# Run WRF
# ---------------------------------------------------------------------------
echo "=== Running WRF ==="
T_START=$(get_timestamp)

mpirun -np "$TOTAL_CORES" --map-by slot --hostfile hostfile $MPI_FLAGS "$wrf_exe" 2>&1 | tee log.wrf

T_END=$(get_timestamp)
WRF_TIME=$(elapsed_seconds "$T_START" "$T_END")

# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------
echo "=== Checking results ==="
AVG_STEP="N/A"
MEDIAN_STEP="N/A"
STEADY_STEP="N/A"
if [ -f rsl.error.0000 ]; then
    if grep -q "SUCCESS COMPLETE WRF" rsl.error.0000; then
        echo "SUCCESS: WRF completed"
    else
        echo "WARNING: WRF may not have completed successfully"
    fi
    grep "Timing for main" rsl.error.0000 | tail -5
    # Each step's time is the number before "elapsed seconds", $(NF-2). It is $9
    # only with a fixed time step: an adaptive one labels the step "main (dt= ...)".
    AVG_STEP=$(grep "Timing for main" rsl.error.0000 | awk '{sum+=$(NF-2); n++} END {if(n>0) printf "%.2f", sum/n; else print "N/A"}')
    # WRF counts each output write and boundary read in the step that makes it,
    # so the average includes I/O that does not get faster in proportion to the
    # node count. To see how the time steps scale with the node count, use the
    # median or the steady step instead, from lib/wrf-step-timing.sh (its header
    # gives the rule).
    _step_lib="${WRF_STEP_TIMING_LIB:-}"
    for _c in "${_step_lib}" \
              "${SLURM_SUBMIT_DIR:-.}/../lib/wrf-step-timing.sh" \
              "${SLURM_SUBMIT_DIR:-.}/lib/wrf-step-timing.sh" \
              "${SLURM_SUBMIT_DIR:-.}/apps/WRF/lib/wrf-step-timing.sh"; do
        if [ -n "${_c}" ] && [ -r "${_c}" ]; then _step_lib="${_c}"; break; fi
    done
    if [ -n "${_step_lib}" ] && [ -r "${_step_lib}" ] && . "${_step_lib}"; then
        MEDIAN_STEP=$(wrf_median_step rsl.error.0000) || MEDIAN_STEP="N/A"
        STEADY_STEP=$(wrf_steady_step rsl.error.0000) || STEADY_STEP="N/A"
    else
        echo "NOTE: lib/wrf-step-timing.sh not found, so no median or steady step; set WRF_STEP_TIMING_LIB=/path/to/apps/WRF/lib/wrf-step-timing.sh." >&2
    fi
fi

cat << REPORT

================================================================================
WRF CONUS ${BENCHMARK} — Arm Benchmark Results
================================================================================
Date:             $(date)
SLURM Job ID:     ${SLURM_JOB_ID}
Cluster:          ${SLURM_CLUSTER_NAME}
Nodes:            ${SLURM_JOB_NUM_NODES}
Cores per node:   ${SLURM_NTASKS_PER_NODE}
Total cores:      ${TOTAL_CORES}
Instance type:    ${instanceType}
MPI:              OpenMPI (EFA)
WRF_ENV:          ${WRF_ENV}
Benchmark:        CONUS ${BENCHMARK} (grid ${GRID}, dt ${DT})
Working dir:      ${workdir}

Total WRF time:   ${WRF_TIME}s
Avg timestep:     ${AVG_STEP}s
Median timestep:  ${MEDIAN_STEP}s
Steady timestep:  ${STEADY_STEP}s
================================================================================
REPORT

# ---------------------------------------------------------------------------
# Record this benchmark to the AI-Powered HPC dataset (best-effort, non-fatal).
# The recorder self-collects host details from the environment and can also
# parse WRF's rsl.error.0000 in this run dir, so no arguments are needed. A
# recorder problem NEVER fails a good solve (the `|| echo` keeps it non-fatal,
# even under `set -e`). Point DYNAMODB_RECORDER at the script if it isn't found
# automatically, and set SOURCE=<YourOrg> to tag your contributions.
# See apps/WRF/dynamodb/README.md and apps/BENCHMARK-RECORDERS.md.
# ---------------------------------------------------------------------------
# Record only a run that completed and wrote its output: lib/wrf-run-check.sh
# checks that rsl.error.0000 says SUCCESS COMPLETE WRF and that every history
# and restart file WRF wrote is in the run directory and not empty. Point
# WRF_RUN_CHECK_LIB at it if it isn't found automatically.
_check_lib="${WRF_RUN_CHECK_LIB:-}"
for _c in "${_check_lib}" \
          "${SLURM_SUBMIT_DIR:-.}/../lib/wrf-run-check.sh" \
          "${SLURM_SUBMIT_DIR:-.}/lib/wrf-run-check.sh" \
          "${SLURM_SUBMIT_DIR:-.}/apps/WRF/lib/wrf-run-check.sh"; do
    if [ -n "${_c}" ] && [ -r "${_c}" ]; then _check_lib="${_c}"; break; fi
done
_run_ok=0
_run_problems="lib/wrf-run-check.sh not found; set WRF_RUN_CHECK_LIB=/path/to/apps/WRF/lib/wrf-run-check.sh"
# shellcheck source=../lib/wrf-run-check.sh
if [ -n "${_check_lib}" ] && [ -r "${_check_lib}" ] && . "${_check_lib}" \
        && declare -F wrf_run_check > /dev/null; then
    if _run_problems="$(wrf_run_check "${workdir}")"; then _run_ok=1; fi
fi
_wrf_version="$(basename "${WRF_ENV}" 2>/dev/null | grep -oE '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -1 || true)"
# What makes runs comparable goes into the record too: the grid size, the
# simulated minutes, the number of time steps and the history output's io_form,
# which lib/wrf-run-info.sh reads from this run's namelist.input and
# rsl.error.0000. Point WRF_RUN_INFO_LIB at it if it isn't found automatically.
_info_lib="${WRF_RUN_INFO_LIB:-}"
for _c in "${_info_lib}" \
          "${SLURM_SUBMIT_DIR:-.}/../lib/wrf-run-info.sh" \
          "${SLURM_SUBMIT_DIR:-.}/lib/wrf-run-info.sh" \
          "${SLURM_SUBMIT_DIR:-.}/apps/WRF/lib/wrf-run-info.sh"; do
    if [ -n "${_c}" ] && [ -r "${_c}" ]; then _info_lib="${_c}"; break; fi
done
_run_info=()
# shellcheck source=../lib/wrf-run-info.sh
if [ -n "${_info_lib}" ] && [ -r "${_info_lib}" ] && . "${_info_lib}" \
        && declare -F wrf_run_info > /dev/null; then
    while IFS='=' read -r _k _v; do
        case "${_k}" in
            num_cells_million) _run_info+=(--num-cells-million "${_v}") ;;
            simulated_minutes|num_timesteps|io_form) _run_info+=(--char "${_k}=${_v}") ;;
        esac
    done < <(wrf_run_info "${workdir}")
else
    echo "NOTE: lib/wrf-run-info.sh not found, so the record has no grid size, run length or io_form; set WRF_RUN_INFO_LIB=/path/to/apps/WRF/lib/wrf-run-info.sh." >&2
fi
_recorder="${DYNAMODB_RECORDER:-}"
for _c in "${_recorder}" \
          "${SLURM_SUBMIT_DIR:-.}/../dynamodb/record-benchmark.sh" \
          "${SLURM_SUBMIT_DIR:-.}/dynamodb/record-benchmark.sh" \
          "${SLURM_SUBMIT_DIR:-.}/apps/WRF/dynamodb/record-benchmark.sh"; do
    if [ -n "${_c}" ] && [ -x "${_c}" ]; then _recorder="${_c}"; break; fi
done
if [ "${_run_ok}" -ne 1 ]; then
    echo "NOTE: not recording this run: ${_run_problems//$'\n'/; }" >&2
elif [ -n "${_recorder}" ] && [ -x "${_recorder}" ]; then
    WRF_VERSION="${_wrf_version}" BENCHMARK_CASE="CONUS-${BENCHMARK}" ANALYSIS_TYPE="forecast" \
    TIME_TO_SOLUTION="${WRF_TIME}" RUN_DIR="${workdir}" "${_recorder}" \
        --metric "avg_timestep_seconds=${AVG_STEP}" \
        --metric "median_timestep_seconds=${MEDIAN_STEP}" \
        --metric "steady_timestep_seconds=${STEADY_STEP}" \
        ${_run_info[@]+"${_run_info[@]}"} \
        || echo "NOTE: benchmark recorder failed (non-fatal); the solve was unaffected." >&2
else
    echo "NOTE: benchmark recorder not found; set DYNAMODB_RECORDER=/path/to/record-benchmark.sh to record." >&2
fi
