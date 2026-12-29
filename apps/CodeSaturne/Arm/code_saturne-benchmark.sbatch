#!/bin/bash
#SBATCH --job-name=code-saturne-bench-arm
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=192
#SBATCH --exclusive
#SBATCH --time=01:30:00
#SBATCH --output=/fsx/code_saturne/logs/%x-%j.out
#
# Run the public code_saturne tube-bundle benchmark BENCH_F128_02 on
# c9g.48xlarge (AWS Graviton5), one MPI rank per core (192 per node).
# Submit from apps/CodeSaturne, so that the job finds cs_step_time.py:
#
#   cd apps/CodeSaturne
#   sbatch -p c9g --constraint=c9g.48xlarge --nodes=N Arm/code_saturne-benchmark.sbatch
#
# The case comes from https://github.com/code-saturne/saturne-open-cases at the
# pinned commit CASE_COMMIT. The first job downloads it, compiles the case's
# user sources (BENCH_F128_02/SRC) and makes the 128-layer mesh with the case's
# own BENCH_F128_PREPROCESS step, under a lock in CASES_DIR
# (/fsx/code_saturne/<uname -m>/cases/<commit>); later jobs reuse them.
# The job stops unless the mesh has EXPECT_CELLS cells.
#
# Each job runs the case NRUNS times back to back, each run in
# RUN_ROOT/<job id>/BENCH_F128_02/RESU/run<N>/. The case takes its tube count
# (2 x 2) from that directory name, so keep it. Changes to the case's setup.xml,
# made here at run time: ITERATIONS time steps (42, so that steps 2-41 are all
# recorded), no checkpoint files (restart_rescue -2) and no post-processing
# output at the end. cs_step_time.py then writes results.csv: the average time
# step over time steps 2-41, and the setup time, per run.
#
# DEV_SETTINGS=1 (default) sets three environment variables that the case's own
# user sources read (getenv in SRC/cs_user_performance_tuning.cpp and
# SRC/cs_user_parameters.cpp): PT-Scotch partitioning and merging the coarsest
# multigrid level onto one rank.
#   CS_BENCH_PARTITION_TYPE=scotch
#   CS_BENCH_MG_MERGE_BOTTOM_MAX_RANKS=1 CS_BENCH_MG_MERGE_BOTTOM_MAX_ROW_FACTOR=1
# The job checks the logs for both (SCOTCH_dgraphPart, "Bottom rank merge
# parameters"). DEV_SETTINGS=0 runs the case's defaults (Morton partitioning).
#
# Launcher (LAUNCHER=auto): hpc7a (AMD EPYC 9R14) runs
#   srun --mpi=pmix --cpu-bind=verbose,map_cpu:0,1,...,191 --distribution=block:block
# and every other node runs Open MPI's own
#   $MPI_HOME/bin/mpirun --bind-to core --map-by core
# Both place ranks 0-191 on the cores of the first node in order, and so on.
#
# Settings (environment, e.g. DEV_SETTINGS=0 sbatch ...): CS_ENV, CASE_COMMIT, CASE_SHA256,
# CASES_DIR, RUN_ROOT, ITERATIONS, NRUNS, DEV_SETTINGS (1/0), LAUNCHER
# (auto/srun/mpirun), EXPECT_CELLS, RECORD_TOPOLOGY (1/0), PARSER.

set -eo pipefail   # no -u: /etc/profile on Ubuntu trips nounset
export HOME=${HOME:-/tmp}
source /etc/profile || true
module load openmpi5 libfabric-aws

CS_ENV=${CS_ENV:-/fsx/code_saturne/aarch64-neoverse-v3/9.2.0/env.sh}
CASE_COMMIT=${CASE_COMMIT:-84fee641365ecc854dcaaae288ea0d0f25e7d471}   # saturne-open-cases main, 2026-11-24
CASE_SHA256=${CASE_SHA256:-4b8a99067f39550b8d619547cef6e50c191555b7834ba61cc3a85c65919593a3}   # its GitHub archive
CASES_DIR=${CASES_DIR:-/fsx/code_saturne/$(uname -m)/cases}   # holds a compiled cs_solver: one per CPU architecture
RUN_ROOT=${RUN_ROOT:-/fsx/code_saturne/runs}
ITERATIONS=${ITERATIONS:-42}
NRUNS=${NRUNS:-2}
DEV_SETTINGS=${DEV_SETTINGS:-1}
LAUNCHER=${LAUNCHER:-auto}
EXPECT_CELLS=${EXPECT_CELLS:-51620640}
RECORD_TOPOLOGY=${RECORD_TOPOLOGY:-1}
PARSER=${PARSER:-${SLURM_SUBMIT_DIR:-.}/cs_step_time.py}

log() { echo "[$(date -u +%FT%TZ)] $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

[[ -f "$CS_ENV" ]] || die "no $CS_ENV: build first with Arm/build_code_saturne_9.2_arm.sbatch"
source "$CS_ENV"
# Open MPI's libraries: lib, or lib64 where lib holds no libmpi.so (as on Amazon Linux 2023)
MPI_LIB=$MPI_HOME/lib; [[ -e $MPI_LIB/libmpi.so ]] || MPI_LIB=$MPI_HOME/lib64
[[ "$ITERATIONS" =~ ^[0-9]+$ ]] && (( ITERATIONS >= 42 )) || die "ITERATIONS must be a whole number, 42 or more"
[[ "$NRUNS" =~ ^[1-9][0-9]*$ ]] || die "NRUNS must be a whole number, 1 or more"
[[ "$DEV_SETTINGS" == 0 || "$DEV_SETTINGS" == 1 ]] || die "DEV_SETTINGS must be 0 or 1"
"$MPI_HOME/bin/mpirun" --version 2>&1 | grep -q "Open MPI" || die "$MPI_HOME/bin/mpirun is not Open MPI"
export OMP_NUM_THREADS=1
NN=${SLURM_JOB_NUM_NODES:-1}
RPN=${SLURM_NTASKS_PER_NODE:-192}; RPN=${RPN%%(*}
# One rank per core of a whole node: the launchers bind rank i to core i, so another count would fill one
# socket and leave the other empty.
[[ "$RPN" == 192 ]] || die "$RPN ranks per node: this script supports 192 (sbatch --ntasks-per-node=192, the default)"
NP=$((RPN * NN))
CPU=$(lscpu | sed -n 's/^Model name:\s*//p' | head -1)
if [[ "$LAUNCHER" == auto ]]; then
  [[ "$CPU" == *9R14* ]] && LAUNCHER=srun || LAUNCHER=mpirun
fi
RD=$RUN_ROOT/${SLURM_JOB_ID:-$$}
mkdir -p "$RD/node"
log "code_saturne BENCH_F128_02: $NN node(s) x $RPN ranks, $CPU, launcher $LAUNCHER, dev settings $DEV_SETTINGS"

# Wait while systemd-logind closes this user's session. A job submitted with an sbatch --export list (any value but
# ALL or NIL, NONE included) starts with Slurm loading the user's login environment (su - <user>) on the job's first
# node. That opens and closes a systemd-logind session, and where logind removes a user's IPC objects once the
# user's last session has ended (RemoveIPC=yes, its default), it removes the user's files in /dev/shm about 10
# seconds later (UserStopDelaySec), the shared memory MPI creates for the ranks on a node among them. So while
# logind is closing this user, the job waits, at most 30 s, before MPI starts: logind is done with the user right
# after that clean-up. With no such session (a job submitted without an --export list, a user with an open session
# or lingering), loginctl answers at once and nothing waits.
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

# ---- the case: download, compile the user sources, make the mesh (once, under a lock)
CASE=$CASES_DIR/$CASE_COMMIT
mkdir -p "$CASES_DIR"
(
  flock 9 || { echo "flock failed on $CASES_DIR"; exit 1; }
  if [[ ! -f $CASE/.ready ]]; then
    log "preparing saturne-open-cases $CASE_COMMIT in $CASE"
    rm -rf "$CASE"            # remove a partial case left by an interrupted job
    rm -f "$CASE.tar.gz"      # a plain file
    curl -sSfL --retry 3 -o "$CASE.tar.gz" "https://github.com/code-saturne/saturne-open-cases/archive/$CASE_COMMIT.tar.gz"
    echo "$CASE_SHA256  $CASE.tar.gz" | sha256sum -c --quiet - || { echo "case archive sha256 mismatch"; exit 1; }
    mkdir -p "$CASE"
    tar -xzf "$CASE.tar.gz" -C "$CASE" --strip-components=1 --exclude='*/BUNDLE/REPORT' "saturne-open-cases-$CASE_COMMIT/BUNDLE"
    rm -f "$CASE.tar.gz"
    ( cd "$CASE/BUNDLE/BENCH_F128_02/SRC" && code_saturne compile > compile.log 2>&1 ) \
      || { tail -30 "$CASE/BUNDLE/BENCH_F128_02/SRC/compile.log"; exit 1; }
    [[ -x $CASE/BUNDLE/BENCH_F128_02/SRC/cs_solver ]] || exit 1
    ( cd "$CASE/BUNDLE/BENCH_F128_PREPROCESS/DATA" && code_saturne run --id extrude_128 -n 32 > run.log 2>&1 ) \
      || { tail -30 "$CASE/BUNDLE/BENCH_F128_PREPROCESS/DATA/run.log"; exit 1; }
    [[ -s $CASE/BUNDLE/BENCH_F128_PREPROCESS/RESU/extrude_128/mesh_output.csm ]] || exit 1
    sha256sum "$CASE/BUNDLE/BENCH_F128_PREPROCESS/RESU/extrude_128/mesh_output.csm" > "$CASE/.ready"
  fi
) 9> "$CASES_DIR/.lock" || die "case preparation failed"
CDIR=$CASE/BUNDLE/BENCH_F128_02
MESH=$CASE/BUNDLE/BENCH_F128_PREPROCESS/RESU/extrude_128/mesh_output.csm
ldd "$CDIR/SRC/cs_solver" > "$RD/ldd.txt"
grep -q "not found" "$RD/ldd.txt" && die "cs_solver has unresolved libraries (see $RD/ldd.txt)"
grep -q "$MPI_LIB/libmpi" "$RD/ldd.txt" || die "cs_solver does not link $MPI_HOME (see $RD/ldd.txt)"

# ---- versions, and facts from every node (instance, placement, network topology)
{
  echo "date_utc=$(date -u +%FT%TZ)"; echo "job_id=$SLURM_JOB_ID"; echo "nodes=$NN"; echo "ranks=$NP"; echo "cpu=$CPU"
  echo "code_saturne=$(code_saturne info --version | head -1)"; echo "case_commit=$CASE_COMMIT"
  echo "mesh_sha256=$(awk '{print $1}' "$CASE/.ready")"
  echo "open_mpi=$("$MPI_HOME/bin/ompi_info" --version | head -1 | awk '{print $NF}')"
  echo "libfabric=$(fi_info --version 2>/dev/null | head -1 | awk '{print $NF}')"
  echo "efa_installer=$(grep -m1 -o '[0-9][0-9.]*' /opt/amazon/efa_installed_packages 2>/dev/null || echo unknown)"
  echo "kernel=$(uname -r)"; echo "os=$(. /etc/os-release; echo "$PRETTY_NAME")"
  echo "launcher=$LAUNCHER"; echo "dev_settings=$DEV_SETTINGS"; echo "iterations=$ITERATIONS"; echo "nruns=$NRUNS"
} > "$RD/meta.env"
cat > "$RD/nodefacts.sh" << 'EOF'
#!/bin/bash
# Instance facts from the instance metadata (IMDSv2, needs no root). Each request gives up after 5 seconds (2 to
# connect), and -f turns an HTTP error into no answer. Every answer is checked in the C locale and blanked unless it
# is an instance ID, Region, zone of that Region or instance type name; a bad instance type is read from DMI instead.
TOKEN=$(curl -fs --connect-timeout 2 --max-time 5 -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 21600") || TOKEN=""
md() { curl -fs --connect-timeout 2 --max-time 5 -H "X-aws-ec2-metadata-token: $TOKEN" "http://169.254.169.254/latest/meta-data/$1"; }
IID=$(md instance-id) || IID=""
REGION=$(md placement/region) || REGION=""
AZ=$(md placement/availability-zone) || AZ=""
ITYPE=$(md instance-type) || ITYPE=""
ok() { ( LC_ALL=C; [[ $1 =~ $2 ]] ); }
TYPE_RE='^[a-z][a-z0-9-]*\.[a-z0-9-]+$'
ok "$IID" '^i-[0-9a-f]{8,17}$' || IID=""
ok "$REGION" '^[a-z]{2,4}(-[a-z]+)+-[0-9]+$' || REGION=""
[[ -n $REGION ]] && ok "${AZ#"$REGION"}" '^(-[a-z]+-[0-9]+)?[a-z]$' || AZ=""
ok "$ITYPE" "$TYPE_RE" || ITYPE=$(cat /sys/devices/virtual/dmi/id/product_name 2>/dev/null) || ITYPE=""
ok "$ITYPE" "$TYPE_RE" || ITYPE=""
D=$1/node/$(hostname); mkdir -p "$D"
echo "host=$(hostname) instance_id=$IID instance_type=$ITYPE region=$REGION az=$AZ cpu=$(lscpu | sed -n 's/^Model name:\s*//p' | head -1)" > "$D/node.env"
if [[ $2 == 1 && -n $IID && -n $REGION ]] && command -v aws > /dev/null; then
  aws ec2 describe-instance-topology --region "$REGION" --instance-ids "$IID" --output json > "$D/topology.json" 2> "$D/topology.err" \
    || { rm -f "$D/topology.json"; echo "describe-instance-topology failed (needs ec2:DescribeInstanceTopology)" >> "$D/topology.err"; }
fi
cat "$D/node.env"
EOF
# One task per node: --ntasks overrides the job's 192 tasks per node, which srun would otherwise inherit.
srun --ntasks="$NN" --ntasks-per-node=1 -N "$NN" --cpu-bind=none bash "$RD/nodefacts.sh" "$RD" "$RECORD_TOPOLOGY" | tee "$RD/nodefacts.txt"

# ---- launch line
ENVV=(OMP_NUM_THREADS=1)
[[ $DEV_SETTINGS == 1 ]] && ENVV+=(CS_BENCH_PARTITION_TYPE=scotch CS_BENCH_MG_MERGE_BOTTOM_MAX_RANKS=1 CS_BENCH_MG_MERGE_BOTTOM_MAX_ROW_FACTOR=1)
(( NN > 1 )) && ENVV+=(FI_PROVIDER=efa)
for kv in "${ENVV[@]}"; do export "$kv"; done
case "$LAUNCHER" in
  srun)   L=(srun --mpi=pmix -n "$NP" --cpu-bind=verbose,map_cpu:"$(seq -s, 0 $((RPN - 1)))" --distribution=block:block) ;;
  mpirun) L=("$MPI_HOME/bin/mpirun" -n "$NP" --bind-to core --map-by core --report-bindings)
          for kv in "${ENVV[@]}"; do L+=(-x "$kv"); done ;;
  *) die "LAUNCHER must be auto, srun or mpirun" ;;
esac
echo "launch=${L[*]} ./cs_solver --mpi" >> "$RD/meta.env"

# ---- setup.xml: iterations, no checkpoints, no output at the end
sed -e "s#<iterations>[0-9]*</iterations>#<iterations>$ITERATIONS</iterations>#" \
    -e 's#<output_at_end status="on"/>#<output_at_end status="off"/>#' \
    -e 's#<frozen_field status="off"/>#<frozen_field status="off"/>\n      <restart_rescue>-2</restart_rescue>#' \
    "$CDIR/DATA/setup.xml" > "$RD/setup.xml"
[[ $(grep -c '<restart_rescue>-2</restart_rescue>' "$RD/setup.xml") == 1 ]] || die "setup.xml: restart_rescue edit failed"
grep -q "<iterations>$ITERATIONS</iterations>" "$RD/setup.xml" || die "setup.xml: iterations edit failed"
grep -q '<output_at_end status="off"/>' "$RD/setup.xml" || die "setup.xml: output_at_end edit failed"

rc_all=0
for r in $(seq 1 "$NRUNS"); do
  W=$RD/BENCH_F128_02/RESU/run$r
  mkdir -p "$W"; cd "$W"
  ln -sf "$MESH" mesh_input.csm
  cp "$RD/setup.xml" setup.xml
  cp "$CDIR/DATA/cs_user_scripts.py" . 2>/dev/null || true
  ln -sf "$CDIR/SRC/cs_solver" cs_solver
  log "run $r: ${L[*]} ./cs_solver --mpi"
  set +e
  "${L[@]}" ./cs_solver --mpi > run.log 2> launch.err
  rc=$?
  set -e
  rm -rf checkpoint postprocessing
  cells=$(grep -a "Number of cells:" run_solver.log 2>/dev/null | awk '{print $NF}' | sort -u | xargs)
  bad=""
  (( rc == 0 )) || bad="exit code $rc"
  [[ -z "$bad" && "$cells" != "$EXPECT_CELLS" ]] && bad="mesh has '$cells' cells, expected $EXPECT_CELLS"
  if [[ $DEV_SETTINGS == 1 && -z "$bad" ]]; then
    grep -a -q "SCOTCH_dgraphPart" run_solver.log setup.log || bad="no PT-Scotch partitioning in the logs"
    grep -a -A3 "Bottom rank merge parameters" setup.log | grep -q "max ranks: *1$" || bad="no multigrid bottom merge in setup.log"
  fi
  if [[ -n "$bad" ]]; then
    log "run $r FAILED: $bad"; tail -20 run.log launch.err; rc_all=1
  else
    log "run $r done: $cells cells"
  fi
  cd "$RD"
done
if (( rc_all == 0 )) && [[ -f "$PARSER" ]]; then
  python3 "$PARSER" "$RD" --csv "$RD/results.csv" || rc_all=1
  cat "$RD/results.csv"
elif (( rc_all == 0 )); then
  log "no $PARSER: run python3 apps/CodeSaturne/cs_step_time.py $RD for the step times"
fi
echo "RESULT_DIR=$RD"
exit $rc_all
