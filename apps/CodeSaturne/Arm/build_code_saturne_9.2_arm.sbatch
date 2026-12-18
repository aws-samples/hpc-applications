#!/bin/bash
#SBATCH --job-name=build-code-saturne-9.2-arm
#SBATCH --nodes=1
#SBATCH --exclusive
#SBATCH --time=02:00:00
#SBATCH --output=/fsx/code_saturne/logs/%x-%j.out
#
# Build code_saturne 9.2.0 with GCC and Open MPI 5 for AWS Graviton (aarch64).
# The -mcpu value comes from the CPU part of the node the build runs on:
# Graviton5 (c9g) is part 0xd84, -mcpu=neoverse-v3. -mcpu=native is not used,
# so the install runs on any node with the same CPU part. Run it on a c9g node:
#
#   mkdir -p /fsx/code_saturne/logs
#   sbatch -p c9g --constraint=c9g.48xlarge Arm/build_code_saturne_9.2_arm.sbatch
#
# Installs into $PREFIX (default /fsx/code_saturne/aarch64-neoverse-v3/9.2.0) and
# writes $PREFIX/env.sh, which the benchmark script sources.
# This script was run only on the Ubuntu 26.04 image of the README's Tested
# platform; on other images set CC, CXX and FC if the compilers have other names.
#
# Sources are downloaded from their upstream sites and checked against the
# sha256 values below:
#   code_saturne 9.2.0 (GitHub tag archive), PT-Scotch 7.0.18 (THREADS=OFF),
#   METIS 5.1.0, HYPRE 3.2.1 (OpenMP off); system OpenBLAS; Open MPI 5 from the
#   EFA installer (/opt/amazon/openmpi5).
# The benchmark case reads and writes code_saturne's own .csm mesh format, so
# the build leaves out HDF5, MED and CGNS.
#
# Settings, each one needed with GCC 16 on Ubuntu 26.04:
#   - code_saturne 9.2 is C++ only, so its optimisation flags go in CXXFLAGS;
#     CFLAGS carries them for the C dependencies (Scotch, METIS).
#   - GCC 16 defaults to C++20, where autoconf's C++11 probe fails and
#     configure then appends -std=gnu++11, which code_saturne does not compile
#     with. The probe result is preset to -std=gnu++17.
#   - The C dependencies are compiled as gnu17 (GCC >= 14 rejects some of their
#     older C by default).
#   - Ubuntu's OpenBLAS has cblas inside libopenblas, so BLAS is named
#     explicitly (--with-blas-libs=-lopenblas).
#   - PT-Scotch is built without threads (THREADS=OFF): code_saturne runs one
#     MPI rank per core and calls PT-Scotch from every rank.
#
# Overrides (environment, e.g. MCPU=neoverse-v2 sbatch ...): PREFIX, MCPU
# (default: from the CPU part), CC, CXX and FC (default: gcc-N, g++-N and
# gfortran-N, with N = GCC_VERSION), GCC_VERSION (default: the newest gcc-N in
# /usr/bin), MPI_HOME, BUILD_DIR.

set -eo pipefail   # no -u: /etc/profile on Ubuntu trips nounset
export HOME=${HOME:-/tmp}
source /etc/profile || true
module load openmpi5 libfabric-aws 2>/dev/null || true

# CPU part -> -mcpu (Arm part numbers as in Linux arch/arm64/include/asm/cputype.h)
CPU_PART=$(awk '/^CPU implementer/ {i = $NF} /^CPU part/ {print i "/" $NF; exit}' /proc/cpuinfo)
case "$CPU_PART" in
  0x41/0xd84) PART_MCPU=neoverse-v3 ;;   # Graviton5 (c9g)
  0x41/0xd4f) PART_MCPU=neoverse-v2 ;;   # Graviton4 (c8g, c8gn, m8g, r8g)
  0x41/0xd40) PART_MCPU=neoverse-v1 ;;   # Graviton3/3E (c7g, hpc7g)
  *) PART_MCPU= ;;
esac
MCPU=${MCPU:-$PART_MCPU}
PREFIX=${PREFIX:-/fsx/code_saturne/aarch64-$MCPU/9.2.0}
MPI_HOME=${MPI_HOME:-/opt/amazon/openmpi5}
# Open MPI's libraries: lib, or lib64 where lib holds no libmpi.so (as on Amazon Linux 2023)
MPI_LIB=$MPI_HOME/lib; [[ -e $MPI_LIB/libmpi.so ]] || MPI_LIB=$MPI_HOME/lib64
BUILD_DIR=${BUILD_DIR:-/tmp/code_saturne-build-${SLURM_JOB_ID:-$$}}
NPROC=$(env -u OMP_NUM_THREADS nproc)

log() { echo "[$(date -u +%FT%TZ)] $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

# Compilers: CC, CXX and FC from the environment when set (for example CC=gcc14-gcc CXX=gcc14-g++
# FC=gcc14-gfortran), otherwise the Debian/Ubuntu names gcc-N, g++-N and gfortran-N.
if [[ -z "$CC" || -z "$CXX" || -z "$FC" ]]; then
  GCC_VERSION=${GCC_VERSION:-$(ls /usr/bin | sed -n 's/^gcc-\([0-9][0-9]*\)$/\1/p' | sort -n | tail -1)}
  [[ -n "$GCC_VERSION" ]] || die "no gcc-N in /usr/bin; set GCC_VERSION, or CC, CXX and FC"
fi
CC=${CC:-gcc-$GCC_VERSION} CXX=${CXX:-g++-$GCC_VERSION} FC=${FC:-gfortran-$GCC_VERSION}
for t in "$CC" "$CXX" "$FC"; do command -v "$t" > /dev/null || die "$t missing"; done
for t in cmake make autoconf automake libtoolize flex bison python3 curl; do
  command -v $t > /dev/null || die "$t missing"
done
"$MPI_HOME/bin/mpirun" --version 2>&1 | grep -q "Open MPI" || die "$MPI_HOME/bin/mpirun is not Open MPI"
[[ "$(uname -m)" == aarch64 ]] || die "not an aarch64 node"
[[ -n "$MCPU" ]] || die "no -mcpu value for CPU part $CPU_PART; set MCPU"
BLAS_INC=$(dirname "$(find /usr/include -name cblas.h | head -1)")
[[ -e $BLAS_INC/cblas.h ]] || die "cblas.h not found (install libopenblas-dev)"

export CC CXX FC
export OMPI_CC=$CC OMPI_CXX=$CXX OMPI_FC=$FC
OPT="-O3 -fPIC -fopenmp -mcpu=$MCPU"
export CFLAGS="$OPT -I$MPI_HOME/include -std=gnu17 -Wno-error=implicit-function-declaration -Wno-error=incompatible-pointer-types -Wno-error=int-conversion"
export CXXFLAGS="$OPT -I$MPI_HOME/include"
export FFLAGS="$OPT" FCFLAGS="$OPT"
export LDFLAGS="-L$MPI_LIB -Wl,-rpath,$MPI_LIB -lmpi"
export PATH="$MPI_HOME/bin:$PATH"
export CMAKE_POLICY_VERSION_MINIMUM=3.5   # CMake 4 refuses METIS's old cmake_minimum_required

log "host $(hostname), $(lscpu | sed -n 's/^Model name:\s*//p'), $NPROC CPUs"
log "gcc $($CC -dumpfullversion), $(cmake --version | head -1), Open MPI $($MPI_HOME/bin/ompi_info --version | head -1 | awk '{print $NF}')"
log "prefix $PREFIX, flags $OPT"

mkdir -p "$BUILD_DIR/src" "$PREFIX"
cd "$BUILD_DIR"

# name|url|sha256. The METIS URL redirects to plain http://papers.karypis.org; the
# sha256 check below protects that download as it does the others.
cat > sources.list << 'EOF'
metis-5.1.0.tar.gz|https://karypis.github.io/glaros/files/sw/metis/metis-5.1.0.tar.gz|76faebe03f6c963127dbb73c13eab58c9a3faeae48779f049066a21c087c5db2
scotch-7.0.18.tar.gz|https://gitlab.inria.fr/scotch/scotch/-/archive/v7.0.18/scotch-v7.0.18.tar.gz|2cbdcf6da5a08ca31437d7c967b243b3c96d621409ecb710768de2aa2e09802d
hypre-3.2.1.tar.gz|https://github.com/hypre-space/hypre/archive/refs/tags/v3.2.1.tar.gz|3083cf943e1dab54517acae36afad72a4ada2c72c9567e525fc9c6efedb14e0c
code_saturne-9.2.0.tar.gz|https://github.com/code-saturne/code_saturne/archive/refs/tags/v9.2.0.tar.gz|b62143284e69b4c4f50dc0990ec1206e4d5a89991c6f1da62039392a99991f79
EOF
while IFS='|' read -r name url sum; do
  curl -sSfL --retry 3 -o "src/$name" "$url" || die "download failed: $url"
  echo "$sum  src/$name" | sha256sum -c --quiet - || die "sha256 mismatch: $name"
done < sources.list
log "sources downloaded and checked"

# unpack <tarball>: extract into $BUILD_DIR and print its top directory
unpack() {
  tar -C "$BUILD_DIR" -xf "src/$1"
  tar -tf "src/$1" > "$BUILD_DIR/$1.list"
  cut -d/ -f1 "$BUILD_DIR/$1.list" | sort | uniq -c | sort -nr | awk 'NR == 1 {print $2}'
}
# cmake_install <tarball> <subdir or .> <prefix> [cmake args...]
cmake_install() {
  local tb=$1 sub=$2 pfx=$3; shift 3
  local d; d=$(unpack "$tb")
  log "build $d"
  cmake -S "$BUILD_DIR/$d/$sub" -B "$BUILD_DIR/$d/build" -DCMAKE_INSTALL_PREFIX="$pfx" -DCMAKE_INSTALL_LIBDIR=lib \
    -DCMAKE_C_COMPILER="$CC" -DCMAKE_CXX_COMPILER="$CXX" -DCMAKE_Fortran_COMPILER="$FC" "$@" > "$BUILD_DIR/$d.cmake.log" 2>&1 \
    || { tail -40 "$BUILD_DIR/$d.cmake.log"; die "cmake $d"; }
  cmake --build "$BUILD_DIR/$d/build" --parallel "$NPROC" > "$BUILD_DIR/$d.build.log" 2>&1 \
    || { tail -40 "$BUILD_DIR/$d.build.log"; die "build $d"; }
  cmake --install "$BUILD_DIR/$d/build" > /dev/null || die "install $d"
}

cmake_install scotch-7.0.18.tar.gz . "$PREFIX/scotch" -DINSTALL_METIS_HEADERS=OFF -DTHREADS=OFF
cmake_install hypre-3.2.1.tar.gz src "$PREFIX/hypre" \
  -DHYPRE_ENABLE_HYPRE_LAPACK=OFF -DHYPRE_ENABLE_HYPRE_BLAS=OFF -DBUILD_SHARED_LIBS=ON \
  -DCMAKE_BUILD_TYPE=Release -DHYPRE_ENABLE_OPENMP=OFF
d=$(unpack metis-5.1.0.tar.gz)
log "build $d"
( cd "$BUILD_DIR/$d" && make config shared=1 cc="$CC" prefix="$PREFIX/metis" && make -j "$NPROC" && make install ) \
  > "$BUILD_DIR/$d.build.log" 2>&1 || { tail -40 "$BUILD_DIR/$d.build.log"; die "build $d"; }

d=$(unpack code_saturne-9.2.0.tar.gz)
log "build $d"
cd "$BUILD_DIR/$d"
[[ -f configure ]] || ./sbin/bootstrap > "$BUILD_DIR/cs.bootstrap.log" 2>&1 || die "bootstrap"
mkdir -p build && cd build
CS_PREFIX=$PREFIX/code_saturne
ac_cv_prog_cxx_cxx11=-std=gnu++17 ../configure --prefix="$CS_PREFIX" \
  --disable-gui --enable-profile --with-mpi="$MPI_HOME" \
  --with-blas --with-blas-type=BLAS --with-blas-libs=-lopenblas --with-blas-include="$BLAS_INC" \
  --without-hdf5 --without-cgns --without-med \
  --with-metis="$PREFIX/metis" --with-scotch="$PREFIX/scotch" \
  --with-hypre="$PREFIX/hypre" --with-hypre-lib="$PREFIX/hypre/lib" \
  > "$BUILD_DIR/cs.configure.log" 2>&1 || { tail -60 "$BUILD_DIR/cs.configure.log"; die "configure code_saturne"; }
make -j "$NPROC" > "$BUILD_DIR/cs.build.log" 2>&1 || { tail -60 "$BUILD_DIR/cs.build.log"; die "build code_saturne"; }
make install > "$BUILD_DIR/cs.install.log" 2>&1 || { tail -40 "$BUILD_DIR/cs.install.log"; die "install code_saturne"; }

# checks: version, flags, libraries
CS=$CS_PREFIX/bin/code_saturne
ver=$($CS info --version | head -1)
[[ "$ver" == *9.2.0* ]] || die "code_saturne info --version: '$ver'"
cxxf=$($CS config --cxxflags)
[[ "$cxxf" == *"-mcpu=$MCPU"* ]] || die "-mcpu=$MCPU missing from code_saturne CXXFLAGS: $cxxf"
lib=$(ls "$CS_PREFIX"/lib/libsaturne*.so | head -1)
ldd "$lib" > "$BUILD_DIR/ldd.txt"
grep -q "not found" "$BUILD_DIR/ldd.txt" && die "unresolved libraries in $lib"
grep -q "$MPI_LIB/libmpi" "$BUILD_DIR/ldd.txt" || die "$lib does not link $MPI_HOME"
# Scotch builds static libraries, linked into libsaturne
nm -D "$lib" > "$BUILD_DIR/nm.txt"
grep -q " SCOTCH_dgraphPart$" "$BUILD_DIR/nm.txt" || die "$lib has no PT-Scotch (SCOTCH_dgraphPart)"

cat > "$PREFIX/env.sh" << EOF
# code_saturne 9.2.0, GCC $($CC -dumpfullversion), -mcpu=$MCPU, Open MPI 5 ($MPI_HOME)
export CS_HOME=$CS_PREFIX
export MPI_HOME=$MPI_HOME
export PATH=$CS_PREFIX/bin:\$PATH
export LD_LIBRARY_PATH=\${LD_LIBRARY_PATH:+\$LD_LIBRARY_PATH:}$PREFIX/hypre/lib:$PREFIX/metis/lib
EOF
{
  echo "code_saturne: $ver"
  echo "built: $(date -u +%FT%TZ) on $(lscpu | sed -n 's/^Model name:\s*//p')"
  echo "compiler: gcc/g++/gfortran $($CC -dumpfullversion)"
  echo "CXXFLAGS (code_saturne): $cxxf"
  echo "Open MPI: $($MPI_HOME/bin/ompi_info --version | head -1)"
  echo "dependencies: PT-Scotch 7.0.18 (THREADS=OFF), METIS 5.1.0, HYPRE 3.2.1, OpenBLAS (system)"
  echo "OS: $(. /etc/os-release; echo "$PRETTY_NAME"), kernel $(uname -r)"
} > "$PREFIX/BUILD-INFO.txt"
cat "$PREFIX/BUILD-INFO.txt"
cp "$BUILD_DIR"/cs.configure.log "$PREFIX/"
rm -rf "$BUILD_DIR"
log "done: source $PREFIX/env.sh"
