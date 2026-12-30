#!/bin/bash
# Build a PyFR 3.1 OpenMP environment for x86_64 CPU nodes (hpc7a, hpc8a), linked to Open MPI 5 for EFA.
#
# PyFR's OpenMP backend generates its kernels at run time and compiles them with the node's C compiler; the matrix
# multiplications go to libxsmm. The build is a relocatable standalone CPython with every package from a hash-pinned
# lock:
#   - CPython 3.12.16 (python-build-standalone 20261026), sha256-pinned
#   - PyFR 3.1, GiMMiK 3.2.1, NumPy 2.4.6, h5py 3.16.0 and their dependencies (pip --require-hashes)
#   - mpi4py 4.1.2 built from its sdist against Open MPI 5 (module openmpi5, /opt/amazon/openmpi5), without build
#     isolation, with setuptools, build and Cython from a second hash-pinned lock
#   - libxsmm at commit 5424ec5e (the version PyFR documents as its minimum), sha256-pinned
#   - METIS 5.2.1 + GKlib as one shared library, for `pyfr partition add -p metis`, both sha256-pinned
# Build on a node of the partition the runs will use: libxsmm and METIS are compiled for the build host's CPU, so
# each instance family gets its own install, named after it.
# Needs Ubuntu 24.04 or newer with the EFA installer's Open MPI 5 (the results used Ubuntu 26.04 PCS images);
# gcc, g++, make, curl and xz are installed with sudo apt-get if missing.
#
# Override in the job's environment (VAR=value sbatch ...):
#   BASE_DIR        install root (default: /fsx/pyfr)
#   OMPI            Open MPI prefix, if there is no openmpi5 module (default: /opt/amazon/openmpi5)
#   COMPILE_CORES   parallel compile jobs (default: nproc)
#
# Output:
#   $BASE_DIR/<family>/3.1/pyfr-env/              standalone CPython with PyFR (family: hpc7a, hpc8a, ...)
#   $BASE_DIR/<family>/3.1/pyfr-3.1-omp-env.sh    source this before running PyFR
#   $BASE_DIR/<family>/3.1/build-info/            pip freeze, source hashes, build logs
#
# Usage:
#   sbatch -p hpc7a x86/build_pyfr_x86.sbatch
#   sbatch -p hpc8a x86/build_pyfr_x86.sbatch

#SBATCH --job-name=build-pyfr-x86
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --exclusive
#SBATCH --output=build-pyfr-x86-%j.out

# No `set -u`: /etc/profile on Ubuntu references unset variables.
set -Eeo pipefail
trap 'echo "[build] ERROR line $LINENO rc=$?" >&2' ERR
log() { echo "[build] $(date -u +%FT%TZ) $*"; }

[ -f /etc/profile ] && . /etc/profile
if command -v module > /dev/null 2>&1 && module load openmpi5 2> /dev/null; then module load libfabric-aws 2> /dev/null || true
else export PATH=${OMPI:-/opt/amazon/openmpi5}/bin:$PATH; fi
command -v mpicc > /dev/null || { log "no Open MPI 5 mpicc (module openmpi5 or OMPI=...)"; exit 2; }

BASE_DIR=${BASE_DIR:-/fsx/pyfr}
IMDS=http://169.254.169.254/latest
TOK=$(curl -s -m 3 -X PUT "$IMDS/api/token" -H 'X-aws-ec2-metadata-token-ttl-seconds: 300' || true)
ITYPE=$(curl -s -m 3 -H "X-aws-ec2-metadata-token: $TOK" "$IMDS/meta-data/instance-type" || true)
FAMILY=${FAMILY:-${ITYPE%%.*}}; FAMILY=${FAMILY:-x86_64}
P=$BASE_DIR/$FAMILY/3.1
NP=${COMPILE_CORES:-$(nproc)}
need=()
for c in gcc g++ make curl xz tar; do command -v $c > /dev/null || need+=("$c"); done
if [ ${#need[@]} -gt 0 ]; then
  log "installing ${need[*]}"
  sudo apt-get update -q && sudo apt-get install -y -q gcc g++ make curl xz-utils tar
fi
mkdir -p "$P/build-info"
W=$(mktemp -d "${TMPDIR:-/tmp}/pyfr-build.XXXXXX")
cd "$W"
. /etc/os-release
log "host=$(hostname) type=$ITYPE os=$PRETTY_NAME prefix=$P cpu=$(lscpu | sed -n 's/^Model name: *//p') gcc=$(gcc --version | head -1) mpicc=$(command -v mpicc)"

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
cat > "$P/build-info/requirements.lock" <<'LOCK'
pyfr==3.1 --hash=sha256:0d63366519fdf09d1f937056771c6904d74462b08b42ec0cda65da30470d05da
gimmik==3.2.1 --hash=sha256:c99a0461699297b568aff95bab585f996502df8b0407e7882fb141322b95e737
numpy==2.4.6 --hash=sha256:90f9849678c75fe7afa2d348ac842c168b0a4d3d61919687216dfc547976d853
h5py==3.16.0 --hash=sha256:dfc21898ff025f1e8e67e194965a95a8d4754f452f83454538f98f8a3fcb207e
mako==1.4.3 --hash=sha256:723296007c870bfd6b3f0c3230dba7198096e5269297ebf5e4eff9e7ffa39d4f
markupsafe==3.0.4 --hash=sha256:8e124f974786f831d6043728e38296969d3579db8896fe004682f5758e613581
platformdirs==4.14.5 --hash=sha256:8e778c6fa421516f4d3369449f8df3b0e1b72c0e0005fe88e3ec772d0a14e750
pytools==2026.1.1 --hash=sha256:1f6d9a39c871b6dc761893373792f10b67886c83e38f2aa09b66e11f8c021436
rtree==1.4.1 --hash=sha256:12de4578f1b3381a93a655846900be4e3d5f4cd5e306b8b00aa77c1121dc7e8c
siphash24==1.9 --hash=sha256:56c4c45c53cf0ce60585127ea15901bcb209fb24206c1bedbf69a4c2c60f72b7
typing-extensions==4.16.0 --hash=sha256:481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8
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
log "mpi4py 4.1.2 against $(command -v mpicc)"
MPICC=$(command -v mpicc) CC=gcc "$PY" -m pip install --disable-pip-version-check -q --no-deps --no-binary mpi4py \
  --no-build-isolation --no-index --no-cache-dir "$W/mpi4py-4.1.2.tar.gz" > "$P/build-info/mpi4py-build.log" 2>&1 \
  || { tail -40 "$P/build-info/mpi4py-build.log"; exit 5; }
log "pip install (hash-checked); mpi4py, which PyFR needs, is already in place"
"$PY" -m pip install --disable-pip-version-check -q --no-index --find-links "$W/wheels" \
  --require-hashes -r "$P/build-info/requirements.lock"
"$PY" -m pip check
"$PY" -m pip freeze --all > "$P/build-info/pip-freeze.txt"
mkdir -p "$ENV/extra/lib"

# --- libxsmm -------------------------------------------------------------------
XSMM_REV=5424ec5e122172ec263ef0cc6473d44b8be16fb2
fetch "https://github.com/libxsmm/libxsmm/archive/$XSMM_REV.tar.gz" \
  3336aeca86a8d2e0fb426e4022bd4662003148abfbbc59f2438376889fae1fb8 "$W/libxsmm.tar.gz"
( tar -xzf libxsmm.tar.gz && cd "libxsmm-$XSMM_REV" && PATH="$ENV/bin:$PATH" make -j"$NP" STATIC=0 BLAS=0 \
  > "$P/build-info/libxsmm.log" 2>&1 ) || { tail -40 "$P/build-info/libxsmm.log"; exit 6; }
cp -a "$W/libxsmm-$XSMM_REV"/lib/libxsmm.so* "$ENV/extra/lib/"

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
  && make -j"$NP" install >> "$P/build-info/gklib.log" 2>&1 ) || { tail -40 "$P/build-info/gklib.log"; exit 7; }
( cd "$MTD" && CFLAGS=-fPIC make config prefix="$MP" cc=gcc gklib_path="$MP" > "$P/build-info/metis.log" 2>&1 \
  && make -C build -j"$NP" metis >> "$P/build-info/metis.log" 2>&1 ) || { tail -40 "$P/build-info/metis.log"; exit 7; }
gcc -shared -o "$ENV/extra/lib/libmetis.so" -Wl,--whole-archive "$MTD"/build/libmetis/libmetis.a \
  -Wl,--no-whole-archive "$(ls "$MP"/lib*/libGKlib.a | head -1)" -lm

# --- env script -------------------------------------------------------------------
cat > "$P/pyfr-3.1-omp-env.sh" <<EOF
# PyFR 3.1 OpenMP environment (built $(date -u +%F) on $(lscpu | sed -n 's/^Model name: *//p'), $PRETTY_NAME)
[ -f /etc/profile ] && . /etc/profile
if command -v module > /dev/null 2>&1 && module load openmpi5 2> /dev/null; then module load libfabric-aws 2> /dev/null || true
else export PATH=$(dirname "$(command -v mpicc)"):\$PATH; fi
export PYFR_PREFIX=$P
export PY=$PY
export PATH=\$PATH:$ENV/bin
export PYFR_XSMM_LIBRARY_PATH=$ENV/extra/lib/libxsmm.so
export PYFR_METIS_LIBRARY_PATH=$ENV/extra/lib/libmetis.so
export LD_LIBRARY_PATH=\${LD_LIBRARY_PATH:+\$LD_LIBRARY_PATH:}$ENV/extra/lib
export PYTHONUNBUFFERED=1
EOF
# shellcheck disable=SC1091
. "$P/pyfr-3.1-omp-env.sh"
"$PY" - <<'PYCHK' | tee "$P/build-info/versions.txt"
import sys, numpy, h5py, gimmik, mpi4py
from mpi4py import MPI
from pyfr._version import __version__ as pv
from pyfr.backends.openmp.xsmm import XSMMWrappers
XSMMWrappers()
print('pyfr', pv, 'python', sys.version.split()[0], 'numpy', numpy.__version__, 'h5py', h5py.__version__,
      'gimmik', gimmik.__version__, 'mpi4py', mpi4py.__version__, 'libxsmm loaded')
print('MPI', MPI.Get_library_version().splitlines()[0])
assert pv == '3.1'
PYCHK
gcc --version | head -1 >> "$P/build-info/versions.txt"
rm -rf "$W"
log "BUILD_OK $P/pyfr-3.1-omp-env.sh"
