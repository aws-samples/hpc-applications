#!/bin/bash
# Build a PyFR 3.1 CUDA environment for x86_64 GPU nodes (p5 / H100, p6-b200 / B200, g7e / RTX PRO 6000
# Blackwell).
#
# PyFR is Python: its CUDA kernels are generated at run time and compiled with NVRTC, so there is no nvcc step.
# The build is a relocatable standalone CPython with every package installed from a hash-pinned lock:
#   - CPython 3.12.16 (python-build-standalone 20261026), sha256-pinned
#   - PyFR 3.1, GiMMiK 3.2.1, NumPy 2.4.6, h5py 3.16.0 and their dependencies (pip --require-hashes)
#   - NVRTC 13.5.37: the build points PyFR at NVRTC 13.5 (the `nvidia-cuda-nvrtc` wheel); the results in README.md
#     used it.
#   - mpi4py 4.1.2 built from its sdist against the node's Open MPI 5 (/opt/amazon/openmpi5), so PyFR can pass
#     device buffers to a CUDA-aware MPI; built without build isolation, with setuptools, build and Cython from a second
#     hash-pinned lock
#   - METIS 5.2.1 + GKlib as one shared library, for `pyfr partition add -p metis`, both sha256-pinned
# The CUDA driver (libcuda.so.1) comes from the node. METIS is compiled for the build host's CPU, so build on a node
# of the family that will run PyFR; each instance family gets its own install, named after it.
# Needs Ubuntu 24.04 or newer (the results used the Ubuntu 24.04 AWS Deep Learning AMI); gcc, make, curl and xz are
# installed with sudo apt-get if missing.
#
# Override in the job's environment (VAR=value sbatch ...):
#   BASE_DIR        install root (default: /fsx/pyfr)
#   COMPILE_CORES   parallel compile jobs (default: nproc)
#
# Output:
#   $BASE_DIR/<family>-cuda/3.1/pyfr-env/               standalone CPython with PyFR (family: p5, p6-b200, g7e, ...)
#   $BASE_DIR/<family>-cuda/3.1/pyfr-3.1-cuda-env.sh    source this before running PyFR
#   $BASE_DIR/<family>-cuda/3.1/build-info/             pip freeze, source hashes, build logs
#
# Usage:
#   sbatch -p p5 GPU/build_pyfr_gpu.sbatch
#   sbatch -p g7e GPU/build_pyfr_gpu.sbatch
#   BASE_DIR=/shared/pyfr sbatch -p g7e GPU/build_pyfr_gpu.sbatch

#SBATCH --job-name=build-pyfr-gpu
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --exclusive
#SBATCH --output=build-pyfr-gpu-%j.out

# No `set -u`: /etc/profile on Ubuntu DLAMIs references unset variables.
set -Eeo pipefail
trap 'echo "[build] ERROR line $LINENO rc=$?" >&2' ERR
log() { echo "[build] $(date -u +%FT%TZ) $*"; }

BASE_DIR=${BASE_DIR:-/fsx/pyfr}
IMDS=http://169.254.169.254/latest
TOK=$(curl -s -m 3 -X PUT "$IMDS/api/token" -H 'X-aws-ec2-metadata-token-ttl-seconds: 300' || true)
ITYPE=$(curl -s -m 3 -H "X-aws-ec2-metadata-token: $TOK" "$IMDS/meta-data/instance-type" || true)
FAMILY=${FAMILY:-${ITYPE%%.*}}; FAMILY=${FAMILY:-x86_64}
P=$BASE_DIR/$FAMILY-cuda/3.1
need=()
for c in gcc make curl xz tar; do command -v $c > /dev/null || need+=("$c"); done
if [ ${#need[@]} -gt 0 ]; then
  log "installing ${need[*]}"
  sudo apt-get update -q && sudo apt-get install -y -q gcc make curl xz-utils tar
fi
NP=${COMPILE_CORES:-$(nproc)}
OMPI=${OMPI:-/opt/amazon/openmpi5}
[ -x "$OMPI/bin/mpicc" ] || { log "no Open MPI 5 at $OMPI (set OMPI=...)"; exit 2; }
command -v nvidia-smi > /dev/null && nvidia-smi -L || log "no nvidia-smi on the build host (fine for the build)"
mkdir -p "$P/src" "$P/build-info"
W=$(mktemp -d "${TMPDIR:-/tmp}/pyfr-build.XXXXXX")
cd "$W"
log "host=$(hostname) type=$ITYPE prefix=$P cpu=$(lscpu | sed -n 's/^Model name: *//p') gcc=$(gcc --version | head -1) mpicc=$OMPI/bin/mpicc"

fetch() { # url sha256 dest
  curl -sSfL --retry 4 -o "$3" "$1"
  echo "$2  $3" | sha256sum -c - > /dev/null || { log "sha256 mismatch: $1"; exit 4; }
  echo "$2 $(basename "$3") $1" >> "$P/build-info/sources.txt"
}
: > "$P/build-info/sources.txt"

# --- CPython ------------------------------------------------------------------
fetch "https://github.com/astral-sh/python-build-standalone/releases/download/20261026/cpython-3.12.16%2B20261026-x86_64-unknown-linux-gnu-install_only.tar.gz" \
  6a79e922e50006b601f29e688407659da1c2b86ebcd4e9c7254cf234be8b89de "$W/cpython.tar.gz"
ENV=$P/pyfr-env
rm -rf "$ENV"; mkdir -p "$ENV"
tar -xzf "$W/cpython.tar.gz" -C "$ENV" --strip-components=1
PY=$ENV/bin/python3.12
"$PY" -VV

# --- hash-pinned packages -----------------------------------------------------
# nvidia-cublas-cu12 gives PyFR libcublasLt; it requires nvidia-cuda-nvrtc-cu12. PyFR itself loads NVRTC 13.5.
cat > "$P/build-info/requirements.lock" <<'LOCK'
pyfr==3.1 --hash=sha256:0d63366519fdf09d1f937056771c6904d74462b08b42ec0cda65da30470d05da
gimmik==3.2.1 --hash=sha256:c99a0461699297b568aff95bab585f996502df8b0407e7882fb141322b95e737
numpy==2.4.6 --hash=sha256:90f9849678c75fe7afa2d348ac842c168b0a4d3d61919687216dfc547976d853
nvidia-cuda-nvrtc-cu12==12.9.86 --hash=sha256:210cf05005a447e29214e9ce50851e83fc5f4358df8b453155d5e1918094dcb4
nvidia-cublas-cu12==12.9.3.13 --hash=sha256:d7d51055f161b317c7105ddaae90e71eda059026074ffef93cf7cde2886bfe72
h5py==3.16.0 --hash=sha256:dfc21898ff025f1e8e67e194965a95a8d4754f452f83454538f98f8a3fcb207e
mako==1.4.3 --hash=sha256:723296007c870bfd6b3f0c3230dba7198096e5269297ebf5e4eff9e7ffa39d4f
markupsafe==3.0.4 --hash=sha256:8e124f974786f831d6043728e38296969d3579db8896fe004682f5758e613581
platformdirs==4.14.5 --hash=sha256:8e778c6fa421516f4d3369449f8df3b0e1b72c0e0005fe88e3ec772d0a14e750
pytools==2026.1.1 --hash=sha256:1f6d9a39c871b6dc761893373792f10b67886c83e38f2aa09b66e11f8c021436
rtree==1.4.1 --hash=sha256:12de4578f1b3381a93a655846900be4e3d5f4cd5e306b8b00aa77c1121dc7e8c
siphash24==1.9 --hash=sha256:56c4c45c53cf0ce60585127ea15901bcb209fb24206c1bedbf69a4c2c60f72b7
typing-extensions==4.16.0 --hash=sha256:481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8
nvidia-cuda-nvrtc==13.5.37 --hash=sha256:86b4d68058807988b7d9af5b44917a0601e9c337f35ccd657bfb3c759ff8d8bc
LOCK
# mpi4py's build requirements, installed first so that mpi4py builds without build isolation
cat > "$P/build-info/build-requirements.lock" <<'LOCK'
setuptools==84.2.1 --hash=sha256:ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2
build==1.6.1 --hash=sha256:ecd351a4be9d35a9eaaba244a7687143c9c7d4aea6ac964e7e7ddab20cbcf4e7
packaging==26.4 --hash=sha256:81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2
pyproject-hooks==1.3.3 --hash=sha256:5fc53fdac9f7bd63fbcdc868fb5f90b4784d78a53a3d3388cd738b807441a20b
cython==3.3.2 --hash=sha256:15aec2b43368e9781a80e7e52ff470ffda8d93e1f115a47467b14fe189af1536 --hash=sha256:93ebae3f7d1cd0ce5e49cdc8df2e83c54596fe2f1971767738efb78f43e4032b
LOCK
PLAT=(--platform manylinux_2_28_x86_64 --platform manylinux_2_27_x86_64 --platform manylinux2014_x86_64
      --platform manylinux_2_17_x86_64 --platform manylinux_2_12_x86_64 --platform manylinux2010_x86_64
      --platform manylinux_2_5_x86_64 --platform manylinux1_x86_64)
log "pip download (hash-checked)"
for f in build-requirements.lock requirements.lock; do
  "$PY" -m pip download --disable-pip-version-check -q --no-deps --only-binary=:all: "${PLAT[@]}" \
    --python-version 3.12 --implementation cp --require-hashes -r "$P/build-info/$f" -d "$W/wheels"
done
"$PY" -m pip install --disable-pip-version-check -q --no-index --find-links "$W/wheels" \
  --require-hashes -r "$P/build-info/build-requirements.lock"

# --- mpi4py against Open MPI 5 --------------------------------------------------
fetch https://files.pythonhosted.org/packages/75/83/231445bbcf7ef10864746c244ff2d82000011449b79275642c5d4ed8c8f4/mpi4py-4.1.2.tar.gz \
  56860286dc45f20e8821e93cb06669e30462348bf866f685553fa4b712d58d02 "$W/mpi4py-4.1.2.tar.gz"
log "mpi4py 4.1.2 against $OMPI"
MPICC=$OMPI/bin/mpicc CC=gcc "$PY" -m pip install --disable-pip-version-check -q --no-deps --no-binary mpi4py \
  --no-build-isolation --no-index --no-cache-dir "$W/mpi4py-4.1.2.tar.gz" > "$P/build-info/mpi4py-build.log" 2>&1 \
  || { tail -40 "$P/build-info/mpi4py-build.log"; exit 5; }
log "pip install (hash-checked); mpi4py, which PyFR needs, is already in place"
"$PY" -m pip install --disable-pip-version-check -q --no-index --find-links "$W/wheels" \
  --require-hashes -r "$P/build-info/requirements.lock"
"$PY" -m pip check
"$PY" -m pip freeze --all > "$P/build-info/pip-freeze.txt"

# --- METIS 5.2.1 + GKlib --------------------------------------------------------
fetch https://files.pythonhosted.org/packages/59/e8/096984b89133681533650b9078c5ed1c5c9b534e869b5487f22d4de1935c/cmake-3.31.6-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl \
  1c8b05df0602365da91ee6a3336fe57525b137706c4ab5675498f662ae1dbcec "$W/cmake-3.31.6-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"
"$PY" -m pip install --disable-pip-version-check -q --no-deps --no-index --target "$W/tools" "$W"/cmake-3.31.6-*.whl
export PATH="$W/tools/cmake/data/bin:$PATH"
fetch https://github.com/KarypisLab/GKlib/archive/refs/tags/METIS-v5.1.1-DistDGL-0.5.tar.gz \
  52aa0d383d42360f4faa0ae9537ba2ca348eeab4db5f2dfd6343192d0ff4b833 "$W/gklib.tar.gz"
fetch https://github.com/KarypisLab/METIS/archive/refs/tags/v5.2.1.tar.gz \
  1a4665b2cd07edc2f734e30d7460afb19c1217c2547c2ac7bf6e1848d50aff7a "$W/metis.tar.gz"
( tar -xzf gklib.tar.gz && tar -xzf metis.tar.gz )
GKD=$(ls -d "$W"/GKlib-*/); MTD=$(ls -d "$W"/METIS-*/); MP=$W/metis-prefix
( cd "$GKD" && CFLAGS=-fPIC make config prefix="$MP" cc=gcc > "$P/build-info/gklib.log" 2>&1 \
  && make -j"$NP" install >> "$P/build-info/gklib.log" 2>&1 ) || { tail -40 "$P/build-info/gklib.log"; exit 6; }
( cd "$MTD" && CFLAGS=-fPIC make config prefix="$MP" cc=gcc gklib_path="$MP" > "$P/build-info/metis.log" 2>&1 \
  && make -C build -j"$NP" metis >> "$P/build-info/metis.log" 2>&1 ) || { tail -40 "$P/build-info/metis.log"; exit 6; }
mkdir -p "$ENV/extra/lib"
gcc -shared -o "$ENV/extra/lib/libmetis.so" -Wl,--whole-archive "$MTD"/build/libmetis/libmetis.a \
  -Wl,--no-whole-archive "$(ls "$MP"/lib*/libGKlib.a | head -1)" -lm

# --- env script -------------------------------------------------------------------
SP=$("$PY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
cat > "$P/pyfr-3.1-cuda-env.sh" <<EOF
# PyFR 3.1 CUDA environment (built $(date -u +%F) on $(lscpu | sed -n 's/^Model name: *//p'))
export PYFR_PREFIX=$P
export PY=$PY
export PATH=$ENV/bin:$OMPI/bin:\$PATH
export PYFR_NVRTC_LIBRARY_PATH=$SP/nvidia/cu13/lib/libnvrtc.so.13
export PYFR_CUBLASLT_LIBRARY_PATH=$SP/nvidia/cublas/lib/libcublasLt.so.12
export PYFR_METIS_LIBRARY_PATH=$ENV/extra/lib/libmetis.so
export LD_LIBRARY_PATH=$ENV/extra/lib:$SP/nvidia/cu13/lib:$SP/nvidia/cublas/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}
export PYFR_CUDA_LIBRARY_PATH=\$(/sbin/ldconfig -p | awk '/libcuda\.so\.1 .*x86-64/ {print \$NF; exit}')
export PYTHONUNBUFFERED=1
EOF
# shellcheck disable=SC1091
. "$P/pyfr-3.1-cuda-env.sh"
"$PY" - <<'PYCHK' | tee "$P/build-info/versions.txt"
import ctypes, os, sys, numpy, h5py, gimmik, mpi4py
from mpi4py import MPI
from pyfr._version import __version__ as pv
lib = ctypes.CDLL(os.environ['PYFR_NVRTC_LIBRARY_PATH'])
a, b = ctypes.c_int(), ctypes.c_int(); lib.nvrtcVersion(ctypes.byref(a), ctypes.byref(b))
print('pyfr', pv, 'python', sys.version.split()[0], 'numpy', numpy.__version__, 'h5py', h5py.__version__,
      'gimmik', gimmik.__version__, 'mpi4py', mpi4py.__version__, f'nvrtc {a.value}.{b.value}')
print('MPI', MPI.Get_library_version().splitlines()[0])
assert pv == '3.1'
PYCHK
rm -rf "$W"
log "BUILD_OK $P/pyfr-3.1-cuda-env.sh"
