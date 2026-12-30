#!/bin/bash
# run-benchmark.sh: the image's entrypoint. Runs quantlib-benchmark on the whole instance that the AWS Batch job
# holds, one worker process per vCPU:
#
#   quantlib-benchmark --nProc=<vCPUs> --verbose=1 --size=<SIZE>
#
# Before the run it checks that the instance's CPU is the one the image was built for (a tuned build stops on
# another CPU) and that the job holds every vCPU of the instance. It prints benchmark.log, then result.json between
# the lines "==> RESULT JSON BEGIN" and "==> RESULT JSON END", to the job's log. It exits non-zero when the run failed.
#
# Environment:
#   SIZE   XXS | XS | S | M | L | <repeat count>   (default L; a first argument wins)
set -eo pipefail

SIZE="${1:-${SIZE:-L}}"
die() { echo "ERROR: $*" >&2; exit "${2:-1}"; }
[[ "$SIZE" =~ ^(XXS|XS|S|M|L|[0-9]+)$ ]] || die "SIZE must be XXS, XS, S, M, L or a repeat count, not '${SIZE}'"
MANIFEST=/opt/quantlib/build-manifest.json
[[ -f "$MANIFEST" ]] || die "no ${MANIFEST}: run this in an image of apps/QuantLib/Batch/docker/Dockerfile"
manifest() { python3 -c "import json; print(json.load(open('$MANIFEST'))['$1'])"; }
QL_BUILD=$(manifest build)
QL_TARGET=$(manifest target)
QL_FLAGS=$(manifest flags)

# The instance type, from the instance's DMI data, which needs no AWS credentials. A value that is not a type name
# (tested in the C locale) counts as none.
INSTANCE_TYPE=$(cat /sys/devices/virtual/dmi/id/product_name 2>/dev/null || true)
( LC_ALL=C; [[ "$INSTANCE_TYPE" =~ ^[a-z][a-z0-9-]*\.[a-z0-9-]+$ ]] ) || INSTANCE_TYPE=""

# The CPU, with GCC's own family and model ranges on x86_64 and the CPU part number on arm64.
ARCH=$(uname -m)
DETECTED=""
if [[ "$ARCH" == x86_64 ]]; then
    vendor=$(awk -F': ' '/vendor_id/{print $2; exit}' /proc/cpuinfo)
    family=$(awk -F': ' '/cpu family/{print $2; exit}' /proc/cpuinfo)
    model=$(awk -F': ' '/^model[^ ]*[[:space:]]*:/{print $2; exit}' /proc/cpuinfo)
    if [[ "$vendor" == AuthenticAMD && "$family" == 25 ]]; then
        if (( (model >= 16 && model <= 31) || (model >= 96 && model <= 175) )); then DETECTED=znver4; fi
    elif [[ "$vendor" == AuthenticAMD && "$family" == 26 ]]; then
        if (( model <= 79 || (model >= 96 && model <= 119) || (model >= 208 && model <= 215) )); then DETECTED=znver5; fi
    elif [[ "$vendor" == GenuineIntel && "$family" == 6 ]]; then
        case "$model" in 143) DETECTED=sapphirerapids ;; 173|174) DETECTED=graniterapids ;; esac
    fi
    CPU_ID="vendor ${vendor}, family ${family}, model ${model}"
else
    part=$(awk -F': ' '/CPU part/{print $2; exit}' /proc/cpuinfo)
    case "$part" in
        0xd40) DETECTED=neoverse-v1 ;;
        0xd4f) DETECTED=neoverse-v2 ;;
        0xd84) DETECTED=neoverse-v3 ;;
    esac
    CPU_ID="CPU part ${part}"
fi
case "$QL_TARGET" in
    generic-*) ;;
    *) [[ "$QL_TARGET" == "$DETECTED" ]] \
           || die "this image is built for ${QL_TARGET} and this instance's CPU is ${DETECTED:-none of the targets} (${CPU_ID})" 3 ;;
esac

# Every vCPU of the instance: Batch gives the container the vCPUs of the job (ECS CPU units, 1024 per vCPU), read
# from the ECS task metadata endpoint, and the benchmark gets one worker per vCPU of the instance.
[[ -n "$ECS_CONTAINER_METADATA_URI_V4" ]] || die "no ECS task metadata endpoint: run this as an AWS Batch job"
CONTAINER_METADATA=$(curl -fs --connect-timeout 2 --max-time 5 "${ECS_CONTAINER_METADATA_URI_V4}") || CONTAINER_METADATA=""
TASK_METADATA=$(curl -fs --connect-timeout 2 --max-time 5 "${ECS_CONTAINER_METADATA_URI_V4}/task") || TASK_METADATA=""
field_of() { printf '%s' "$1" | python3 -c "import json, sys
try:
    v = json.load(sys.stdin)
    for k in '$2'.split('.'): v = v[k]
    print(v)
except Exception: print('')"; }
JOB_CPU_UNITS=$(field_of "$CONTAINER_METADATA" Limits.CPU)
[[ "$JOB_CPU_UNITS" =~ ^[0-9]+$ ]] || die "cannot read the job's vCPUs from the ECS task metadata"
JOB_VCPUS=$(( JOB_CPU_UNITS / 1024 ))
VCPUS=$(grep -c ^processor /proc/cpuinfo)
(( JOB_VCPUS == VCPUS )) || die "the job holds ${JOB_VCPUS} of the instance's ${VCPUS} vCPUs: submit it with every vCPU of the instance type (submit-benchmark.sh does)"
NPROC=$VCPUS
CORES=$(lscpu -p=CORE | grep -v '^#' | sort -u | wc -l)
THREADS_PER_CORE=$(( VCPUS / CORES ))
SHM_MIB=$(df -m --output=size /dev/shm | tail -1 | tr -d ' ')

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
cd "$WORK"
echo "==> ${INSTANCE_TYPE}: quantlib-benchmark --nProc=${NPROC} --size=${SIZE}, ${QL_BUILD} ${QL_TARGET} (${QL_FLAGS}), ${CORES} cores, ${THREADS_PER_CORE} thread(s) per core"

T_START=$(date +%s.%N)
RC=0
/opt/quantlib/bin/quantlib-benchmark --nProc="${NPROC}" --verbose=1 --size="${SIZE}" > benchmark.log 2>&1 || RC=$?
T_END=$(date +%s.%N)
cat benchmark.log

# The benchmark's summary lines (it colours some of them).
clean=$(sed 's/\x1b\[[0-9;]*m//g' benchmark.log)
field() { printf '%s\n' "$clean" | sed -nE "s/.*$1[[:space:]]*=[[:space:]]*([0-9.eE+-]+).*/\1/p" | tail -1; }
TASKS_PER_S=$(field "System Throughput")
RUNTIME_S=$(field "Benchmark Runtime")
TAIL=$(field "Tail Effect Ratio")
PROCS=$(field "Number of processes")

json() { local s="${1//\\/\\\\}"; s="${s//\"/\\\"}"; printf '"%s"' "$s"; }
num() { [[ "$1" =~ ^-?[0-9]+([.][0-9]+)?([eE][-+]?[0-9]+)?$ ]] && printf '%s' "$1" || printf 'null'; }
cat > result.json <<EOF
{
  "application": "quantlib-benchmark",
  "scheduler": "AWS Batch",
  "command": $(json "quantlib-benchmark --nProc=${NPROC} --verbose=1 --size=${SIZE}"),
  "size": $(json "$SIZE"),
  "nproc": ${NPROC},
  "vcpus": ${VCPUS},
  "cores": ${CORES},
  "threads_per_core": ${THREADS_PER_CORE},
  "exit_code": ${RC},
  "tasks_per_s": $(num "$TASKS_PER_S"),
  "benchmark_runtime_s": $(num "$RUNTIME_S"),
  "tail_effect_ratio": $(num "$TAIL"),
  "number_of_processes": $(num "$PROCS"),
  "wall_start_epoch": ${T_START},
  "wall_end_epoch": ${T_END},
  "boot_epoch": $(awk '/^btime/{print $2}' /proc/stat),
  "shm_mib": $(num "$SHM_MIB"),
  "instance_type": $(json "$INSTANCE_TYPE"),
  "availability_zone": $(json "$(field_of "$TASK_METADATA" AvailabilityZone)"),
  "cpu": $(json "$CPU_ID"),
  "cpu_model": $(json "$(awk -F': ' '/model name/{print $2; exit}' /proc/cpuinfo)"),
  "kernel": $(json "$(uname -r)"),
  "container_os": $(json "$(. /etc/os-release && printf '%s' "$PRETTY_NAME")"),
  "glibc": $(json "$(ldd --version | head -1)"),
  "thp": $(json "$(cat /sys/kernel/mm/transparent_hugepage/enabled 2>/dev/null)"),
  "batch_job_id": $(json "${AWS_BATCH_JOB_ID:-}"),
  "batch_job_queue": $(json "${AWS_BATCH_JQ_NAME:-}"),
  "batch_compute_environment": $(json "${AWS_BATCH_CE_NAME:-}"),
  "batch_job_attempt": $(json "${AWS_BATCH_JOB_ATTEMPT:-}"),
  "image": $(json "$(field_of "$CONTAINER_METADATA" Image)"),
  "image_id": $(json "$(field_of "$CONTAINER_METADATA" ImageID)"),
  "build_manifest": $(cat "$MANIFEST")
}
EOF
echo "==> RESULT JSON BEGIN"
cat result.json
echo "==> RESULT JSON END"

(( RC == 0 )) || die "quantlib-benchmark exited with status ${RC}" "$RC"
[[ -n "$TASKS_PER_S" ]] || die "no System Throughput line in benchmark.log"
[[ "$PROCS" == "$NPROC" ]] || die "the benchmark reports ${PROCS:-no} processes, ${NPROC} were asked for"
if [[ "$SIZE" == L ]] && ! awk -v t="${TAIL:-0}" 'BEGIN { exit !(t >= 0.95) }'; then
    echo "WARN: tail effect ratio ${TAIL:-none} is below 0.95: part of the run had idle workers" >&2
fi
echo "==> RESULT ${INSTANCE_TYPE} ${QL_BUILD} ${QL_TARGET} size ${SIZE}: ${TASKS_PER_S} tasks/s, runtime ${RUNTIME_S} s, tail effect ${TAIL}"
