#!/bin/bash
# Run the PyFR 3.1 Taylor-Green vortex benchmark with the OpenMP backend on 1 or more x86_64 nodes (hpc7a.96xlarge,
# hpc8a.96xlarge), MPI over EFA (Open MPI 5, libfabric efa provider).
#
# The case is the 3D Taylor-Green vortex of PyFR-Test-Cases (order 3 hexes, single precision, rk34 with the PI
# controller). Its ini is downloaded from a pinned commit and checked by sha256; this repository does not carry it.
# Meshes are periodic boxes made by ../tgv/gen_box.py (gen_box.py 128 128 128 is the 128^3 cube), imported with
# `pyfr import` and partitioned with METIS for each rank count, once, under $MESH_DIR (shared by all nodes).
#
# Layout: RANKS_PER_NODE MPI ranks per node, each with (cores / RANKS_PER_NODE) OpenMP threads, ranks bound to
# cores (`--map-by ppr:R:node:pe=T`); one rank per node is left unbound and its threads are placed by
# OMP_PLACES=cores, OMP_PROC_BIND=close. The defaults come from an earlier layout study on hpc7a,
# outside the results in README.md: on one node 1 rank x 192 threads, and on more nodes 96 ranks x 2 threads per
# node (each rank's two cores inside one L3 domain of 8 cores).
# `--ntasks-per-node=192` keeps Slurm off the smaller sizes of a mixed queue (an hpc7a queue of the PCS template
# also holds hpc7a.12xlarge to 48xlarge nodes), and the script stops if a node is not of a type in REQUIRE_TYPES.
#
# Timing: each case is one plain `pyfr run` of the published ini (its integrate and dtstats plugins on), with the
# end time and the writer's output interval set so that the solver writes at t = 0, TOUT and 2 TOUT, about
# INTERVAL_STEPS steps apart (TOUT is estimated from the element size). Each solution file holds PyFR's own stats:
# the integrator's wall time and its count of RHS evaluations, rejected step attempts included. The rate is taken
# between the two outputs, so start-up is excluded:
#   ms/RHS = (wall time 2 - wall time 1) / (RHS evaluations 2 - 1);  GDoF/s = DoF x RHS evaluations / wall time / 1e9
# Setup is the wall time in the t = 0 output (the solver built); the job also records the whole run around mpirun.
# The writer writes a small region only (WRITER_REGION), so that the solution files stay small.

# Override in the job's environment (VAR=value sbatch ...):
#   CASES           meshes, NX[xNYxNZ] (default: "128"); run on all nodes of the job. Weak scaling: one
#                   96x96x(192 x nodes) box, for example "96x96x384" on 2 nodes.
#   PASSES          run labels; every case runs once per label (default: "run1 run2 run3 run4")
#   RANKS_PER_NODE  MPI ranks per node (default: 1 rank x all cores on one node, 96 ranks x 2 threads on more)
#   REQUIRE_TYPES   allowed instance types (default: "hpc7a.96xlarge hpc8a.96xlarge")
#   BASE_DIR        root of the build, meshes and results (default: /fsx/pyfr)
#   PYFR_ENV        env script (default: $BASE_DIR/<family>/3.1/pyfr-3.1-omp-env.sh from build_pyfr_x86.sbatch)
#   MESH_DIR        mesh cache on a file system every node sees (default: $BASE_DIR/meshes)
#   RESULTS_DIR     output directory (default: $BASE_DIR/results/x86-<job id>)
#   RUN_TIMEOUT     seconds per run (default: 3600)
#   INTERVAL_STEPS  steps between the two timed outputs, roughly (default: 400)
#   WRITER_REGION   region the writer writes (default: "box((0, 0, 0), (0.2, 0.2, 0.2))")
#
# Usage:
#   sbatch -p hpc7a --nodes=1 x86/pyfr-benchmark.sbatch
#   CASES=128 sbatch -p hpc7a --nodes=4 x86/pyfr-benchmark.sbatch                 # strong scaling point
#   CASES=96x96x768 sbatch -p hpc8a --nodes=4 x86/pyfr-benchmark.sbatch           # weak scaling point

#SBATCH --job-name=pyfr-x86
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=192
#SBATCH --exclusive
#SBATCH --output=pyfr-x86-%j.out

set -Eeo pipefail
log() { echo "[pyfr] $(date -u +%FT%TZ) $*" | tee -a "$RESULTS_DIR/progress.log"; }
HERE=${PYFR_APP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
[ -n "$SLURM_SUBMIT_DIR" ] && [ -f "$SLURM_SUBMIT_DIR/tgv/pyfr_rate.py" ] && HERE=$SLURM_SUBMIT_DIR
[ -n "$SLURM_SUBMIT_DIR" ] && [ -f "$SLURM_SUBMIT_DIR/../tgv/pyfr_rate.py" ] && HERE=$(cd "$SLURM_SUBMIT_DIR/.." && pwd)
[ -f "$HERE/tgv/pyfr_rate.py" ] || { echo "set PYFR_APP_DIR to the apps/PyFR directory"; exit 2; }

BASE_DIR=${BASE_DIR:-/fsx/pyfr}
IMDS=http://169.254.169.254/latest
TOK=$(curl -s -m 3 -X PUT "$IMDS/api/token" -H 'X-aws-ec2-metadata-token-ttl-seconds: 300' || true)
md() { curl -s -m 3 -H "X-aws-ec2-metadata-token: $TOK" "$IMDS/meta-data/$1" || true; }
ITYPE=$(md instance-type); FAMILY=${ITYPE%%.*}
PYFR_ENV=${PYFR_ENV:-$BASE_DIR/$FAMILY/3.1/pyfr-3.1-omp-env.sh}
MESH_DIR=${MESH_DIR:-$BASE_DIR/meshes}
RESULTS_DIR=${RESULTS_DIR:-$BASE_DIR/results/x86-${SLURM_JOB_ID:-$$}}
CASES=${CASES:-128}
PASSES=${PASSES:-"run1 run2 run3 run4"}
NN=${SLURM_JOB_NUM_NODES:-1}
if [ "$NN" = 1 ]; then RPN=${RANKS_PER_NODE:-1}; else RPN=${RANKS_PER_NODE:-96}; fi
REQUIRE_TYPES=${REQUIRE_TYPES:-"hpc7a.96xlarge hpc8a.96xlarge"}
RUN_TIMEOUT=${RUN_TIMEOUT:-3600}
INTERVAL_STEPS=${INTERVAL_STEPS:-400}
WRITER_REGION=${WRITER_REGION:-"box((0, 0, 0), (0.2, 0.2, 0.2))"}
mkdir -p "$RESULTS_DIR" "$MESH_DIR"
[ -f "$PYFR_ENV" ] || { echo "no $PYFR_ENV: run x86/build_pyfr_x86.sbatch on this partition first"; exit 2; }
# shellcheck disable=SC1090
. "$PYFR_ENV"
CORES=$(lscpu -p=CORE | grep -v '^#' | sort -u | wc -l)
THR=$(( CORES / RPN ))
[ "$THR" -ge 1 ] && [ $(( THR * RPN )) -eq "$CORES" ] || { echo "RANKS_PER_NODE=$RPN does not divide $CORES cores"; exit 2; }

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

# ---- every node: type check, record, network topology ------------------------------------------------------------
cat > "$RESULTS_DIR/node.sh" <<'EOF'
#!/bin/bash
IMDS=http://169.254.169.254/latest
TOK=$(curl -s -m 3 -X PUT "$IMDS/api/token" -H 'X-aws-ec2-metadata-token-ttl-seconds: 300')
md() { curl -s -m 3 -H "X-aws-ec2-metadata-token: $TOK" "$IMDS/meta-data/$1"; }
IID=$(md instance-id); T=$(md instance-type)
{ echo "host=$(hostname) iid=$IID type=$T az=$(md placement/availability-zone) azid=$(md placement/availability-zone-id) lifecycle=$(md instance-life-cycle) ami=$(md ami-id) kernel=$(uname -r) date=$(date -u +%FT%TZ)"
  . /etc/os-release; echo "os=$PRETTY_NAME"
  echo "cpu=$(lscpu | sed -n 's/^Model name: *//p') sockets=$(lscpu | sed -n 's/^Socket(s): *//p') numa=$(lscpu | sed -n 's/^NUMA node(s): *//p') mem=$(free -g | awk '/Mem:/{print $2}')G"
  echo "gcc=$(gcc --version | head -1)"; echo "mpi=$(mpirun --version 2>&1 | head -1) libfabric=$(fi_info --version 2>/dev/null | head -1)"
  head -3 /opt/amazon/efa_installed_packages 2>/dev/null; fi_info -p efa 2>/dev/null | grep -E 'domain' | sort -u
} > "$1/node-$(hostname).txt" 2>&1
command -v aws > /dev/null && aws ec2 describe-instance-topology --region "$(md placement/region)" --instance-ids "$IID" \
  > "$1/topology-$(hostname).json" 2>&1
case " $2 " in *" $T "*) exit 0 ;; *) echo "node $(hostname) is $T, not one of: $2" >&2; exit 3 ;; esac
EOF
chmod +x "$RESULTS_DIR/node.sh"
srun --ntasks-per-node=1 --ntasks="$NN" "$RESULTS_DIR/node.sh" "$RESULTS_DIR" "$REQUIRE_TYPES" \
  || { echo "node check failed"; exit 3; }
cat "$RESULTS_DIR"/node-*.txt
"$PY" -m pyfr --version > "$RESULTS_DIR/versions.txt" 2>&1
"$PY" -c "import gimmik, numpy, h5py, mpi4py; from mpi4py import MPI; print('gimmik', gimmik.__version__, 'numpy', numpy.__version__, 'h5py', h5py.__version__, 'mpi4py', mpi4py.__version__); print(MPI.Get_library_version().splitlines()[0])" >> "$RESULTS_DIR/versions.txt" 2>&1

# ---- case input: the published Taylor-Green ini, pinned and checked ------------------------------------------------
TC=https://raw.githubusercontent.com/PyFR/PyFR-Test-Cases/10e42880081b65b4a11736ffccb385a0b50bfe79/3d-taylor-green
mkdir -p "$BASE_DIR/case"
[ -f "$BASE_DIR/case/taylor-green.ini" ] || curl -sSfL --retry 4 -o "$BASE_DIR/case/taylor-green.ini" "$TC/taylor-green.ini"
echo "edc825b90d5fe5274f9e9d115eba92db96785df5265ee729e65154e570201041  $BASE_DIR/case/taylor-green.ini" | sha256sum -c -
# Edits for the benchmark, nothing else: memory-model = large, the end time and the writer's interval and region.
# Written per case by run_ini.
run_ini() {  # <NX> <out.ini>: TOUT = INTERVAL_STEPS x a time step of about 5.7e-4 x 32 / NX (the 32^3 case's mean)
  "$PY" - "$BASE_DIR/case/taylor-green.ini" "$2" "$(awk -v n="$INTERVAL_STEPS" -v nx="$1" 'BEGIN{printf "%.6g", n*5.7e-4*32/nx}')" "$WRITER_REGION" <<'PYINI'
import configparser, sys
src, dst, tout, region = sys.argv[1:5]
c = configparser.ConfigParser(interpolation=None); c.optionxform = str
c.read(src)
c['backend']['memory-model'] = 'large'
c['solver-time-integrator']['tend'] = repr(2 * float(tout))
c['soln-plugin-writer']['dt-out'] = tout
c['soln-plugin-writer']['basename'] = 'tgv-{t:.6f}'
c['soln-plugin-writer']['region'] = region
with open(dst, 'w') as f:
    c.write(f)
PYINI
}

# ---- meshes --------------------------------------------------------------------------------------------------------
# mesh-uuid of each mesh the published results used (gen_box.py, then pyfr import, PyFR 3.1)
declare -A UUID=([32x32x32]=ab40d420-fbcb-7ec8-b72a-f1d997e0e7a5 [96x96x96]=35c904d9-8bc5-2794-20a2-583851a04c12
  [128x128x128]=4888221f-7de2-5b70-f044-2a900eec4e45 [192x192x192]=85d23486-2793-2dc2-f949-bbfc5f23283b
  [256x256x256]=601850ac-d08e-87d0-45c4-833803dbe31c [96x96x192]=6fa13769-b301-b639-be05-d975d50a802a
  [96x96x384]=797f7dda-18e1-d47a-a622-344b4c7cc2dc [96x96x768]=cef90cbc-c3a4-6a0b-84b3-b4fb94d6d6c1
  [96x96x1536]=f8ccda5d-910d-9800-0faa-8dff2d4ee31e)
dims() { case $1 in *x*x*) echo "$1" ;; *) echo "$1x$1x$1" ;; esac; }
mesh() {  # <NXxNYxNZ> <nparts>: make (once) and print the path of the mesh file holding a partitioning for <nparts>
  local d=$1 np=$2 f="$MESH_DIR/tgv-$1.pyfrm" u
  (
    flock 9
    if [ ! -f "$f" ]; then
      "$PY" "$HERE/tgv/gen_box.py" ${d//x/ } "$f.msh"
      echo "mesh $d msh_sha256=$(sha256sum "$f.msh" | cut -d' ' -f1)" >> "$MESH_DIR/meshes.txt"
      "$PY" -m pyfr import "$f.msh" "$f.tmp" > /dev/null && mv "$f.tmp" "$f"; rm -f "$f.msh"
    fi
  ) 9> "$MESH_DIR/.lock-$d" >&2
  # a partitioning for np ranks: in the imported file if it has one, else in a copy made once (files that runs may be
  # reading are never written)
  if [ "$np" -gt 1 ] && ! "$PY" -m pyfr partition list "$f" 2> /dev/null | awk '{print $1}' | grep -x "$np" > /dev/null; then
    f="$MESH_DIR/tgv-$d-p$np.pyfrm"
    (
      flock 9
      if [ ! -f "$f" ]; then
        cp "$MESH_DIR/tgv-$d.pyfrm" "$f.tmp"
        "$PY" -m pyfr partition add -p metis "$f.tmp" "$np" > /dev/null && mv "$f.tmp" "$f"
      fi
    ) 9> "$MESH_DIR/.lock-$d-p$np" >&2
    [ -f "$f" ] || return 1
  fi
  u=$("$PY" -c "import h5py, sys; print(h5py.File(sys.argv[1], 'r')['mesh-uuid'][()].decode())" "$f")
  echo "mesh $d nparts=$np uuid=$u published=${UUID[$d]:-none} $([ "$u" = "${UUID[$d]:-}" ] && echo match)" >&2
  echo "$f"
}

# ---- MPI ------------------------------------------------------------------------------------------------------------
export FI_PROVIDER=efa
MPIX=(-x FI_PROVIDER -x PATH -x LD_LIBRARY_PATH -x PYTHONUNBUFFERED -x PYFR_XSMM_LIBRARY_PATH -x PYFR_METIS_LIBRARY_PATH
      -x XDG_CACHE_HOME=/tmp/pyfr-cache-${SLURM_JOB_ID:-$$} -x OMP_NUM_THREADS=$THR -x OMP_PLACES=cores
      -x OMP_PROC_BIND=close)
if [ "$RPN" = 1 ]; then MAP=(--map-by ppr:1:node --bind-to none)   # one rank spans both sockets: threads placed by OMP_PLACES
else MAP=(--map-by "ppr:$RPN:node:pe=$THR" --bind-to core); fi

# transport check: Open MPI's PML / MTL selection, one rank per node
mpirun -n "$NN" --map-by ppr:1:node "${MPIX[@]}" --mca pml_base_verbose 10 --mca mtl_base_verbose 10 \
  "$PY" -c "from mpi4py import MPI; MPI.COMM_WORLD.Barrier()" > "$RESULTS_DIR/mpi-select.txt" 2>&1 || true
log "nodes=$NN ranks/node=$RPN threads/rank=$THR $(grep -o -E 'select: component [a-z0-9_]+ selected|Selected component \[[a-z0-9]+\]' "$RESULTS_DIR/mpi-select.txt" | sort -u | paste -sd';')"

# ---- runs -----------------------------------------------------------------------------------------------------------
NP=$(( NN * RPN ))
declare -A OK
FIRST=${PASSES%% *}
for P in $PASSES; do
  for c in $CASES; do
    d=$(dims "$c"); tag=$d-n$NN-r$RPN
    [ "$P" != "$FIRST" ] && [ "${OK[$tag]:-0}" != 1 ] && { log "SKIP $P $tag (failed $FIRST)"; continue; }
    f=$(mesh "$d" "$NP" 2>> "$MESH_DIR/meshes.txt") || { log "FAIL mesh $d"; continue; }
    grep "mesh $d nparts=$NP " "$MESH_DIR/meshes.txt" | tail -1 >> "$RESULTS_DIR/meshes.txt"
    rd=$RESULTS_DIR/$tag-$P; mkdir -p "$rd"; run_ini "${d%%x*}" "$rd/run.ini"
    log "RUN $P $tag ranks=$NP threads=$THR tend=$(sed -n 's/^tend = //p' "$rd/run.ini")"
    t0=$(date +%s.%N); rc=0
    ( cd "$rd" && timeout "$RUN_TIMEOUT" mpirun -n "$NP" "${MAP[@]}" --report-bindings "${MPIX[@]}" \
        "$PY" -m pyfr run -b openmp "$f" run.ini ) > "$rd/pyfr.out" 2>&1 || rc=$?
    whole=$(awk -v a="$t0" -v b="$(date +%s.%N)" 'BEGIN{printf "%.3f", b-a}')
    out=($(ls "$rd"/tgv-*.pyfrs 2> /dev/null | sort | tail -2 || true)); f0=$(ls "$rd"/tgv-0.000000.pyfrs 2> /dev/null || true)
    if [ $rc = 0 ] && [ ${#out[@]} = 2 ]; then
      "$PY" "$HERE/tgv/pyfr_rate.py" "${out[0]}" "${out[1]}" "$whole" --elements $(( ${d//x/*} )) ${f0:+--initial "$f0"} --json "$rd/rate.json" > "$rd/rate.out" 2>&1 || rc=$?
    elif [ $rc = 0 ]; then rc=9; fi   # 9: the run ended without two outputs
    log "END $P $tag rc=$rc whole_s=${whole%.*} $(grep -a -o 'PYFRRATE.*' "$rd/rate.out" 2>/dev/null || tail -3 "$rd/pyfr.out")"
    [ "$P" = "$FIRST" ] && [ $rc = 0 ] && OK[$tag]=1
  done
done
log "DONE results in $RESULTS_DIR"
