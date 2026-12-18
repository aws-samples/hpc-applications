#!/bin/bash
# build-quantlib.sh: build QuantLib (the library and quantlib-benchmark) into /opt/quantlib, in the build stage of
# docker/Dockerfile, with the Amazon Linux 2023 gcc14 compilers.
#
#   BUILD=generic                -O3, no CPU target
#   BUILD=tuned TARGET=<cpu>     -O3 -march=<cpu> (x86_64) or -O3 -mcpu=<cpu> (arm64)
#
# The build stops when gcc14 does not accept the target, rather than building for another CPU. The download of
# QuantLib and of the Boost headers is checked against QL_SHA256 and BOOST_SHA256. SOURCE_RECORD, the canonical
# record of the source the image is built from (build-images.sh), becomes the manifest's "source" field.
set -eo pipefail
: "${BUILD:?}" "${QL_VERSION:?}" "${QL_SHA256:?}" "${BOOST_VERSION:?}" "${BOOST_SHA256:?}"
CC=gcc14-gcc CXX=gcc14-g++
die() { echo "ERROR: $*" >&2; exit 1; }
RECORD_RE='^\{"type":"(git","repository":"[^"]+","commit":"[0-9a-f]{40}|s3","uri":"[^"]+","version_id":"[^"]+","sha256":"[0-9a-f]{64})"\}$'
[[ "$SOURCE_RECORD" =~ $RECORD_RE ]] || die "SOURCE_RECORD must be the source record of build-images.sh, not '${SOURCE_RECORD}'"

case "$(uname -m)" in
    x86_64)  FLAG=-march; TARGETS="znver4 znver5 sapphirerapids graniterapids" ;;
    aarch64) FLAG=-mcpu;  TARGETS="neoverse-v1 neoverse-v2 neoverse-v3" ;;
esac
if [[ "$BUILD" == generic ]]; then
    TARGET="generic-$(uname -m | sed 's/aarch64/arm64/')"
    ARCH_FLAGS=""
else
    [[ "$BUILD" == tuned ]] || die "BUILD must be generic or tuned, not '${BUILD}'"
    [[ " $TARGETS " == *" ${TARGET} "* ]] || die "TARGET must be one of: ${TARGETS}"
    ARCH_FLAGS="${FLAG}=${TARGET}"
    ACCEPTED=$("$CXX" "$ARCH_FLAGS" -Q --help=target 2>/dev/null || true)
    grep -qE "^[[:space:]]+${FLAG}=[[:space:]]+${TARGET}$" <<< "$ACCEPTED" || die "${CXX} does not accept ${ARCH_FLAGS}"
fi
OPT_FLAGS="-O3${ARCH_FLAGS:+ ${ARCH_FLAGS}}"
echo "build=${BUILD} target=${TARGET} flags='${OPT_FLAGS}' ($("$CXX" --version | head -1))"

WORK=$(mktemp -d)
cd "$WORK"
curl -fsSL --retry 3 -o ql.tar.gz "https://github.com/lballabio/QuantLib/releases/download/v${QL_VERSION}/QuantLib-${QL_VERSION}.tar.gz"
echo "${QL_SHA256}  ql.tar.gz" | sha256sum -c -
curl -fsSL --retry 3 -o boost.tar.bz2 "https://archives.boost.io/release/${BOOST_VERSION}/source/boost_${BOOST_VERSION//./_}.tar.bz2"
echo "${BOOST_SHA256}  boost.tar.bz2" | sha256sum -c -
mkdir -p /opt/boost/include
tar xjf boost.tar.bz2 "boost_${BOOST_VERSION//./_}/boost"
mv "boost_${BOOST_VERSION//./_}/boost" /opt/boost/include/
tar xzf ql.tar.gz

cmake -S "QuantLib-${QL_VERSION}" -B build \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_C_COMPILER="$CC" -DCMAKE_CXX_COMPILER="$CXX" \
    -DCMAKE_C_FLAGS="$OPT_FLAGS" -DCMAKE_CXX_FLAGS="$OPT_FLAGS" \
    -DBUILD_SHARED_LIBS=ON \
    -DBoost_INCLUDE_DIR=/opt/boost/include -DBOOST_ROOT=/opt/boost \
    -DQL_ENABLE_PARALLEL_UNIT_TEST_RUNNER=ON \
    -DQL_BUILD_EXAMPLES=OFF -DQL_INSTALL_TEST_SUITE=OFF \
    -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
    -DCMAKE_INSTALL_PREFIX=/opt/quantlib -DCMAKE_INSTALL_RPATH=/opt/quantlib/lib
cmake --build build --target ql_library ql_benchmark -j"$(nproc)"
cmake --install build
[[ -x /opt/quantlib/bin/quantlib-benchmark ]] || die "no /opt/quantlib/bin/quantlib-benchmark after the install"

json() { local s="${1//\\/\\\\}"; s="${s//\"/\\\"}"; printf '"%s"' "$s"; }
BENCH_COMPILE=$(grep -m1 -o '"command": "[^"]*quantlibbenchmark.cpp[^"]*"' build/compile_commands.json \
    | sed 's/^"command": "//; s/"$//' || true)
cat > /opt/quantlib/build-manifest.json <<EOF
{
  "source": ${SOURCE_RECORD},
  "quantlib_version": $(json "$QL_VERSION"),
  "quantlib_sha256": $(json "$QL_SHA256"),
  "boost_version": $(json "$BOOST_VERSION"),
  "boost_sha256": $(json "$BOOST_SHA256"),
  "build": $(json "$BUILD"),
  "target": $(json "$TARGET"),
  "compiler": $(json "$("$CXX" --version | head -1)"),
  "flags": $(json "$OPT_FLAGS"),
  "benchmark_compile_command": $(json "$BENCH_COMPILE"),
  "os": $(json "$(. /etc/os-release && printf '%s' "$PRETTY_NAME")")
}
EOF
cd / && rm -rf "$WORK"
