#!/bin/bash
# Run the PyFR 3.1 Taylor-Green vortex benchmark on the GPUs of one node (p5 / H100, p6-b200 / B200, g7e / RTX PRO
# 6000 Blackwell), one MPI rank per GPU.
#
# The case is the 3D Taylor-Green vortex of PyFR-Test-Cases (order 3 hexes, single precision, rk34 with the PI
# controller). Its ini is downloaded from a pinned commit and checked by sha256; this repository does not carry it.
# Meshes are periodic boxes made by ../tgv/gen_box.py (gen_box.py 96 96 96 is the 96^3 cube), imported with
# `pyfr import` and partitioned with METIS for each GPU count, once, under $MESH_DIR. Each mesh's mesh-uuid (PyFR's
# digest of the mesh content) is printed and compared with the value the published results used.
#
# MPI transport per instance family (read from instance metadata), override with MPI_TYPE:
#   p5, p6-b200  mpi-type = cuda-aware: device buffers go straight to Open MPI 5 (pml cm, mtl ofi, EFA provider),
#        which moves them between GPUs over NVLink.
#   g7e  mpi-type = standard: PyFR copies each halo to pinned host memory and exchanges host buffers (pml ob1,
#        btl sm). With cuda-aware, PyFR 3.1 posts each receive straight into a device buffer, and can post it while a
#        kernel still queued on the stream has to read that buffer's previous halo (pyfr/backends/cuda/types.py,
#        CUDAGraph.run); on g7e such runs did not repeat bit for bit, so standard is the default there.
# The selected PML and MTL/BTL are printed before the first case. Each rank is bound (numactl) to the NUMA node of
# its GPU, found from the GPU's PCI bus id as nvidia-smi reports it.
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
#   CASES       list of <mesh>:<GPUs>, mesh = NX[xNYxNZ] (default: strong 128^3 on 1/2/4/8 GPUs and weak 96^3 per GPU
#               on 1/2/4/8 GPUs: "128:1 128:2 128:4 128:8 96x96x96:1 96x96x192:2 96x96x384:4 96x96x768:8")
#   PASSES      run labels; every case runs once per label, all cases of a label before the next label, and a case
#               that fails its first label is skipped after it (default: "run1 run2 run3 run4")
#   MPI_TYPE    cuda-aware | standard (default: from the instance family as above)
#   BASE_DIR    root of the build, meshes and results (default: /fsx/pyfr)
#   PYFR_ENV    env script (default: $BASE_DIR/<family>-cuda/3.1/pyfr-3.1-cuda-env.sh from build_pyfr_gpu.sbatch)
#   MESH_DIR    mesh cache (default: $BASE_DIR/meshes)
#   RESULTS_DIR output directory (default: $BASE_DIR/results/gpu-<job id>)
#   RUN_TIMEOUT seconds per run (default: 3600)
#   MESH_ONLY   1: make the meshes and partitions of CASES under MESH_DIR and stop (runs on a CPU node too)
#   INTERVAL_STEPS  steps between the two timed outputs, roughly (default: 400)
#   WRITER_REGION   region the writer writes (default: "box((0, 0, 0), (0.2, 0.2, 0.2))")
#
# Usage:
#   sbatch -p p5 GPU/pyfr-benchmark.sbatch
#   CASES="256:8" sbatch -p p5 GPU/pyfr-benchmark.sbatch
#   CASES="128:8" PASSES=run1 sbatch -p g7e GPU/pyfr-benchmark.sbatch

#SBATCH --job-name=pyfr-gpu
#SBATCH --nodes=1
#SBATCH --exclusive
#SBATCH --output=pyfr-gpu-%j.out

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
PYFR_ENV=${PYFR_ENV:-$BASE_DIR/$FAMILY-cuda/3.1/pyfr-3.1-cuda-env.sh}
MESH_DIR=${MESH_DIR:-$BASE_DIR/meshes}
RESULTS_DIR=${RESULTS_DIR:-$BASE_DIR/results/gpu-${SLURM_JOB_ID:-$$}}
CASES=${CASES:-"128:1 128:2 128:4 128:8 96x96x96:1 96x96x192:2 96x96x384:4 96x96x768:8"}
PASSES=${PASSES:-"run1 run2 run3 run4"}
RUN_TIMEOUT=${RUN_TIMEOUT:-3600}
INTERVAL_STEPS=${INTERVAL_STEPS:-400}
WRITER_REGION=${WRITER_REGION:-"box((0, 0, 0), (0.2, 0.2, 0.2))"}
case ${MPI_TYPE:-auto} in
  auto) case $FAMILY in p5|p5e|p5en|p6-b200) MPI_TYPE=cuda-aware ;; *) MPI_TYPE=standard ;; esac ;;
  cuda-aware|standard) ;;
  *) echo "MPI_TYPE must be cuda-aware or standard"; exit 2 ;;
esac
mkdir -p "$RESULTS_DIR" "$MESH_DIR"
[ -f "$PYFR_ENV" ] || { echo "no $PYFR_ENV: run GPU/build_pyfr_gpu.sbatch on this partition first"; exit 2; }
# shellcheck disable=SC1090
. "$PYFR_ENV"
export XDG_CACHE_HOME=${XDG_CACHE_HOME:-/tmp/pyfr-cache-${SLURM_JOB_ID:-$$}}
NGPU=$(nvidia-smi -L 2> /dev/null | grep -c '^GPU ' || true)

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

# ---- node record -------------------------------------------------------------------------------------------------
IID=$(md instance-id)
{
  echo "job=${SLURM_JOB_ID:-} host=$(hostname) iid=$IID type=$ITYPE az=$(md placement/availability-zone) azid=$(md placement/availability-zone-id) lifecycle=$(md instance-life-cycle) ami=$(md ami-id) kernel=$(uname -r) date=$(date -u +%FT%TZ)"
  echo "os=$(. /etc/os-release; echo "$PRETTY_NAME")"
  echo "cpu=$(lscpu | sed -n 's/^Model name: *//p') cores=$(nproc) mem=$(free -g | awk '/Mem:/{print $2}')G numa=$(lscpu | sed -n 's/^NUMA node(s): *//p')"
  nvidia-smi --query-gpu=index,name,pci.bus_id,driver_version,memory.total,clocks.max.sm --format=csv,noheader | sed 's/^/gpu=/' || true
  echo "mpi=$(mpirun --version 2>&1 | head -1) libfabric=$(fi_info --version 2>/dev/null | head -1)"
  head -3 /opt/amazon/efa_installed_packages 2>/dev/null || true
  "$PY" -m pyfr --version
  "$PY" -c "import gimmik, numpy, h5py, mpi4py, ctypes, os; l = ctypes.CDLL(os.environ['PYFR_NVRTC_LIBRARY_PATH']); a, b = ctypes.c_int(), ctypes.c_int(); l.nvrtcVersion(ctypes.byref(a), ctypes.byref(b)); print('gimmik', gimmik.__version__, 'numpy', numpy.__version__, 'h5py', h5py.__version__, 'mpi4py', mpi4py.__version__, f'nvrtc {a.value}.{b.value}')"
  echo "mpi_type=$MPI_TYPE"
} > "$RESULTS_DIR/node.txt" 2>&1
cat "$RESULTS_DIR/node.txt"
nvidia-smi topo -m > "$RESULTS_DIR/gpu-topo.txt" 2>&1 || true
if command -v aws > /dev/null && [ -n "$IID" ]; then
  aws ec2 describe-instance-topology --region "$(md placement/region)" --instance-ids "$IID" \
    > "$RESULTS_DIR/topology.json" 2>&1 || true
fi

# GPU -> NUMA node, from the PCI bus id nvidia-smi reports
nvidia-smi --query-gpu=index,pci.bus_id --format=csv,noheader | while IFS=', ' read -r i b; do
  b=$(echo "$b" | tr 'A-F' 'a-f' | sed 's/^0000\(....:\)/\1/')
  n=$(cat "/sys/bus/pci/devices/$b/numa_node" 2>/dev/null || echo 0); [ "$n" -lt 0 ] 2>/dev/null && n=0
  echo "$i $n"
done > "$RESULTS_DIR/gpu-numa.txt" || [ "${MESH_ONLY:-0}" = 1 ]
cat > "$RESULTS_DIR/bind.sh" <<'EOF'
#!/bin/bash
# one rank per GPU: rank r uses GPU r (device-id = local-rank) and the CPUs and memory of that GPU's NUMA node
lr=${OMPI_COMM_WORLD_LOCAL_RANK:-0}
n=$(awk -v g="$lr" '$1==g{print $2}' "$GPU_NUMA")
exec numactl --cpunodebind="$n" --membind="$n" "$@"
EOF
chmod +x "$RESULTS_DIR/bind.sh"
export GPU_NUMA=$RESULTS_DIR/gpu-numa.txt

# ---- case input: the published Taylor-Green ini, pinned and checked ------------------------------------------------
TC=https://raw.githubusercontent.com/PyFR/PyFR-Test-Cases/10e42880081b65b4a11736ffccb385a0b50bfe79/3d-taylor-green
mkdir -p "$BASE_DIR/case"
[ -f "$BASE_DIR/case/taylor-green.ini" ] || curl -sSfL --retry 4 -o "$BASE_DIR/case/taylor-green.ini" "$TC/taylor-green.ini"
echo "edc825b90d5fe5274f9e9d115eba92db96785df5265ee729e65154e570201041  $BASE_DIR/case/taylor-green.ini" | sha256sum -c -
# Edits for the benchmark, nothing else: memory-model = large (needed from 128^3 on one GPU up), the end time and
# the writer's interval and region, one GPU per rank, and the MPI type. Written per case by run_ini.
run_ini() {  # <NX> <out.ini>: TOUT = INTERVAL_STEPS x a time step of about 5.7e-4 x 32 / NX (the 32^3 case's mean)
  "$PY" - "$BASE_DIR/case/taylor-green.ini" "$2" "$MPI_TYPE" "$(awk -v n="$INTERVAL_STEPS" -v nx="$1" 'BEGIN{printf "%.6g", n*5.7e-4*32/nx}')" "$WRITER_REGION" <<'PYINI'
import configparser, sys
src, dst, mpit, tout, region = sys.argv[1:6]
c = configparser.ConfigParser(interpolation=None); c.optionxform = str
c.read(src)
c['backend']['memory-model'] = 'large'
c['solver-time-integrator']['tend'] = repr(2 * float(tout))
c['soln-plugin-writer']['dt-out'] = tout
c['soln-plugin-writer']['basename'] = 'tgv-{t:.6f}'
c['soln-plugin-writer']['region'] = region
c['backend-cuda'] = {'device-id': 'local-rank', 'mpi-type': mpit}
with open(dst, 'w') as f:
    c.write(f)
PYINI
}

# ---- meshes --------------------------------------------------------------------------------------------------------
# mesh-uuid of each mesh the published results used (gen_box.py, then pyfr import, PyFR 3.1)
declare -A UUID=([32x32x32]=ab40d420-fbcb-7ec8-b72a-f1d997e0e7a5 [96x96x96]=35c904d9-8bc5-2794-20a2-583851a04c12 [128x128x128]=4888221f-7de2-5b70-f044-2a900eec4e45
  [192x192x192]=85d23486-2793-2dc2-f949-bbfc5f23283b [256x256x256]=601850ac-d08e-87d0-45c4-833803dbe31c
  [96x96x192]=6fa13769-b301-b639-be05-d975d50a802a [96x96x384]=797f7dda-18e1-d47a-a622-344b4c7cc2dc
  [96x96x768]=cef90cbc-c3a4-6a0b-84b3-b4fb94d6d6c1 [96x96x1536]=f8ccda5d-910d-9800-0faa-8dff2d4ee31e)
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

if [ "${MESH_ONLY:-0}" = 1 ]; then
  for c in $CASES; do d=$(dims "${c%%:*}"); mesh "$d" "${c##*:}" > /dev/null 2>> "$MESH_DIR/meshes.txt"; done
  cp "$MESH_DIR/meshes.txt" "$RESULTS_DIR/"; log "MESH_ONLY done: $(grep -c match "$MESH_DIR/meshes.txt") of $(grep -c nparts "$MESH_DIR/meshes.txt") match"; exit 0
fi

# ---- MPI ------------------------------------------------------------------------------------------------------------
ROOTF=(); [ "$(id -u)" = 0 ] && ROOTF=(--allow-run-as-root)
if [ "$MPI_TYPE" = cuda-aware ]; then MCA=(--mca pml cm --mca mtl ofi); export FI_PROVIDER=efa
else MCA=(--mca pml ob1 --mca btl sm,self); fi
lmpirun() {  # <ranks> <cmd...>: ranks on this node only; RUN_LIMIT seconds (0: none)
  local n=$1; shift
  timeout "${RUN_LIMIT:-0}" mpirun "${ROOTF[@]}" --prtemca ras ^slurm --prtemca plm ^slurm --host "localhost:$n" -np "$n" --bind-to none \
    "${MCA[@]}" -x PATH -x LD_LIBRARY_PATH -x PYFR_NVRTC_LIBRARY_PATH -x PYFR_CUBLASLT_LIBRARY_PATH \
    -x PYFR_CUDA_LIBRARY_PATH -x PYFR_METIS_LIBRARY_PATH -x XDG_CACHE_HOME -x PYTHONUNBUFFERED -x GPU_NUMA \
    -x FI_PROVIDER "$@"
}

# transport check: which PML / MTL / BTL Open MPI selects for this MPI type, on 2 ranks
"$PY" -c "import mpi4py" && [ "$NGPU" -ge 2 ] && \
  lmpirun 2 --mca pml_base_verbose 10 --mca mtl_base_verbose 10 --mca btl_base_verbose 10 \
    "$PY" -c "from mpi4py import MPI; MPI.COMM_WORLD.Barrier()" > "$RESULTS_DIR/mpi-select.txt" 2>&1 || true
log "mpi_type=$MPI_TYPE $(grep -o -E 'select: component [a-z0-9_]+ selected|selected [a-z0-9_]+ best priority' "$RESULTS_DIR/mpi-select.txt" 2>/dev/null | sort -u | paste -sd';')"

# ---- runs -----------------------------------------------------------------------------------------------------------
declare -A OK
FIRST=${PASSES%% *}
for P in $PASSES; do
  for c in $CASES; do
    d=$(dims "${c%%:*}"); n=${c##*:}; tag=$d-g$n
    [ "$n" -le "$NGPU" ] || { log "SKIP $tag: $n GPUs > $NGPU"; continue; }
    [ "$P" != "$FIRST" ] && [ "${OK[$tag]:-0}" != 1 ] && { log "SKIP $P $tag (failed $FIRST)"; continue; }
    f=$(mesh "$d" "$n" 2>> "$MESH_DIR/meshes.txt") || { log "FAIL mesh $d"; continue; }
    grep -E "mesh $d (nparts=$n |msh_sha256)" "$MESH_DIR/meshes.txt" | tail -2 >> "$RESULTS_DIR/meshes.txt"
    rd=$RESULTS_DIR/$tag-$P; mkdir -p "$rd"; run_ini "${d%%x*}" "$rd/run.ini"
    log "RUN $P $tag gpus=$n tend=$(sed -n 's/^tend = //p' "$rd/run.ini")"
    t0=$(date +%s.%N); rc=0
    ( cd "$rd" && CUDA_VISIBLE_DEVICES=$(seq -s, 0 $((n - 1))) RUN_LIMIT=$RUN_TIMEOUT lmpirun "$n" -x CUDA_VISIBLE_DEVICES \
        "$RESULTS_DIR/bind.sh" "$PY" -m pyfr run -b cuda "$f" run.ini ) > "$rd/pyfr.out" 2>&1 || rc=$?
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
