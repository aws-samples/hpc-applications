#!/bin/bash
# Record a GROMACS benchmark result to DynamoDB.
#
# Called at the end of apps/Gromacs/{x86,Arm,GPU}/gromacs-benchmark.sbatch with
# the run metrics and metadata exposed as environment variables. This is
# intentionally a separate script because most GROMACS users do not need
# centralised result persistence — if you don't want it, simply delete
# (or never deploy) the apps/Gromacs/dynamodb/ directory and the benchmark
# scripts will silently skip the recording step.
#
# Table:   Gromacs_Benchmarks (us-east-1)
#   - Partition key:  job_id (S)
#   - Sort key:       config (S) — formatted as "<nodes>N-<rpn>rpn-<model>"
#   - Billing:        PAY_PER_REQUEST
#
# Required IAM permission on compute nodes:
#   {
#     "Effect":   "Allow",
#     "Action":   "dynamodb:PutItem",
#     "Resource": "arn:aws:dynamodb:us-east-1:*:table/Gromacs_Benchmarks"
#   }
#
# See apps/Gromacs/dynamodb/README.md for the full table schema and the
# manual steps to enable the call site on the internal cluster copy under
# /fsx/gromacs/scripts/.
#
# Required env vars (set by the benchmark scripts before sourcing this file):
#   SLURM_JOB_ID, SLURM_JOB_NUM_NODES, SLURM_CLUSTER_NAME
#   MODEL
#   NRANK_TOTAL, NRANK_PER_NODE, THREADS_PER_RANK
#   INSTANCE_TYPE, REGION
#   GROMACS_TAG
#   MPI_STACK   (one of: tmpi, openmpi-4, openmpi-5)
#   MPI_VERSION, LIBFABRIC_VERSION, EFA_VERSION
#     (MPI_VERSION is recorded only when it is a version of the Open MPI that
#     MPI_STACK names: openmpi-4, 4.x; openmpi-5, 5.x. A thread-MPI run, tmpi,
#     records none: it runs no MPI library. "unknown" counts as no version.)
#   KERNEL_VERSION, OS_PRETTY, PC_VERSION
#   ATOMS, LOOP_STEPS
#   NS_PER_DAY, HOUR_PER_NS, WALL_TIME
#   WORKDIR
#
# Optional env vars (Phase 3 — GPU runs only):
#   GPU_COUNT       (Number)  — appended to the record only if BOTH are set
#   CUDA_VERSION    (String)
#
# The software stack (optional env vars; each one not set is read on this node,
# under RECORDER_SYSROOT, which is empty but for tests):
#   CLUSTER_PLATFORM       ParallelCluster or PCS
#   PC_VERSION             (above) that software's version: ParallelCluster's,
#                          or the AWS PCS agent's; "unknown" counts as not set
#   EFA_INSTALLER_VERSION  the EFA installer's version (efa_version is the EFA
#                          provider's, from fi_info)
# Each is recorded only when it has a value of its form.
#
# Optional env vars (with defaults):
#   DYNAMODB_TABLE   (default: Gromacs_Benchmarks)
#   DYNAMODB_REGION  (default: us-east-1)
#   RUN_REGION       (default: REGION) the run's Region: recorded only when it
#                    is a Region name, else region is recorded empty

set -euo pipefail
# Each node's uptime when the timed phase started, as the recorders record it: NODE_UPTIMES_SECONDS (optional), one
# non-negative number of seconds per node, in the launcher's node order, separated by commas, spaces or newlines (e.g.
# 412.5,388.02 on two nodes); nothing is read on the node. Recorded as node_uptimes_seconds, with the smallest as
# min_node_uptime_seconds. A value of another form, or not one value per node (SLURM_JOB_NUM_NODES), leaves both out,
# with a WARN.
UPTIME_FIELDS=""
_uptimes=() _uptime_words=() _uptimes_ok=1
_uptime_input="${NODE_UPTIMES_SECONDS:-}"
read -r -d '' -a _uptime_words <<< "${_uptime_input//,/ }" || true
for _uptime in "${_uptime_words[@]:-}"; do
    [ -n "${_uptime}" ] || continue
    if ( LC_ALL=C; [[ "${_uptime}" =~ ^[0-9]+([.][0-9]+)?$ ]] ); then
        _uptimes+=("${_uptime}")
    else
        echo "WARN: node_uptimes_seconds: '${_uptime}' is not a number of seconds; left out, with" \
             "min_node_uptime_seconds." >&2
        _uptimes_ok=0
        break
    fi
done
if [ "${_uptimes_ok}" -eq 1 ] && [ "${#_uptimes[@]}" -gt 0 ] \
        && ! { ( LC_ALL=C; [[ "${SLURM_JOB_NUM_NODES:-}" =~ ^[0-9]+$ ]] ) \
               && [ "${#_uptimes[@]}" -eq "$((10#${SLURM_JOB_NUM_NODES}))" ]; }; then
    echo "WARN: node_uptimes_seconds: ${#_uptimes[@]} values for ${SLURM_JOB_NUM_NODES:-} nodes, not one per node;" \
         "left out, with min_node_uptime_seconds." >&2
    _uptimes_ok=0
fi
if [ "${_uptimes_ok}" -eq 1 ] && [ "${#_uptimes[@]}" -gt 0 ]; then
    _uptimes_json=""
    for _uptime in "${_uptimes[@]}"; do _uptimes_json+="${_uptimes_json:+, }{\"N\": \"${_uptime}\"}"; done
    _uptime_min="$(printf '%s\n' "${_uptimes[@]}" | awk 'NR == 1 || $1 + 0 < m + 0 { m = $1 } END { print m }')"
    printf -v UPTIME_FIELDS '    %-21s {"L": [%s]},\n    %-21s {"N": "%s"},' '"node_uptimes_seconds":' \
        "${_uptimes_json}" '"min_node_uptime_seconds":' "${_uptime_min}"
fi

DYNAMODB_TABLE="${DYNAMODB_TABLE:-Gromacs_Benchmarks}"
# The transparent huge pages setting during the run, as the recorders record it: THP_ENABLED (optional: always,
# madvise or never) as given, else the bracketed word of /sys/kernel/mm/transparent_hugepage/enabled on this node, the
# job's own (under RECORDER_SYSROOT, empty but for tests). A given value of another form is left out with a WARN, and
# the node is then not read for it; a file of another form gives nothing.
THP_FIELD=""
_thp="${THP_ENABLED:-}"
if [ -n "${_thp}" ]; then
    case "${_thp}" in
        always|madvise|never) ;;
        *) echo "WARN: thp_enabled: '${_thp}' is not always, madvise or never; left out." >&2; _thp="" ;;
    esac
else
    _thp="$(LC_ALL=C sed -n 's/^[^[]*\[\([^]]*\)\].*$/\1/p' \
        "${RECORDER_SYSROOT:-}/sys/kernel/mm/transparent_hugepage/enabled" 2>/dev/null | head -1 || true)"
    case "${_thp}" in always|madvise|never) ;; *) _thp="" ;; esac
fi
if [ -n "${_thp}" ]; then
    printf -v THP_FIELD '    %-21s {"S": "%s"},' '"thp_enabled":' "${_thp}"
fi
DYNAMODB_REGION="${DYNAMODB_REGION:-us-east-1}"

# The run's Region: RUN_REGION when set, else REGION (the launcher reads it from the instance metadata). It is
# recorded only when it is a Region name, ^[a-z]{2}(-[a-z]+)+-[0-9]+$ tested in the C locale (in some locales [a-z]
# leaves out i); otherwise region is recorded empty, as when the launcher could read none.
REGION="${RUN_REGION:-${REGION:-}}"
if [ -n "${REGION}" ] && ! ( LC_ALL=C; [[ "${REGION}" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] ); then
    echo "WARN: region: '${REGION}' is not a Region name; recorded empty." >&2
    REGION=""
fi

CLUSTER_NAME="${SLURM_CLUSTER_NAME:-unknown}"
# The pinning the run used, as the recorders record it: PINNING (optional; e.g. flexible-cores, compact, mpi-default,
# cpubind-bandwidth) as given; nothing is read on the node. Only a pinning name counts: up to 64 letters, digits and
# ._:,=+- characters, tested in the C locale; another value is left out with a WARN.
PINNING_FIELD=""
if [ -n "${PINNING:-}" ]; then
    if ( LC_ALL=C; [[ "${PINNING}" =~ ^[A-Za-z0-9._:,=+-]{1,64}$ ]] ); then
        printf -v PINNING_FIELD '    %-21s {"S": "%s"},' '"pinning":' "${PINNING}"
    else
        echo "WARN: pinning: '${PINNING}' is not a pinning name; left out." >&2
    fi
fi
CONFIG="${SLURM_JOB_NUM_NODES}N-${NRANK_PER_NODE}rpn-${MODEL}"
# The jobs running on the cluster when the timed phase started and when it ended, this one included, as the recorders
# record them: CONCURRENCY_AT_START and CONCURRENCY_AT_END (optional; e.g. squeue -h -t RUNNING,COMPLETING | wc -l at
# the solver's start and end) as given; nothing is read on the node. Only a whole number counts (tested in the C
# locale): another value is left out with a WARN, and the other field kept.
CONCURRENCY_FIELDS=""
for _concurrency in "concurrency_at_start=${CONCURRENCY_AT_START:-}" "concurrency_at_end=${CONCURRENCY_AT_END:-}"; do
    [ -n "${_concurrency#*=}" ] || continue
    if ( LC_ALL=C; [[ "${_concurrency#*=}" =~ ^[0-9]+$ ]] ); then
        printf -v _concurrency_line '    %-21s {"N": "%s"},' "\"${_concurrency%%=*}\":" "${_concurrency#*=}"
        CONCURRENCY_FIELDS+="${CONCURRENCY_FIELDS:+$'\n'}${_concurrency_line}"
    else
        echo "WARN: ${_concurrency%%=*}: '${_concurrency#*=}' is not a whole number of jobs; left out." >&2
    fi
done
DYNAMO_FILE="${WORKDIR}/dynamodb_record.json"
# The placement group and the network nodes, as the recorders record them (two optional env vars). PLACEMENT_GROUP:
# the placement group the instances ran in, else the instance metadata's placement/group-name (IMDSv2, each request
# giving up after 5 seconds, 2 to connect). Only a placement group name counts (^[A-Za-z0-9._-]{1,255}$, tested in the
# C locale): a given value of another form is left out with a WARN, and the metadata is then not asked. INSTANCE_IDS:
# the run's instance ids (space-, comma- or newline-separated), described by EC2's DescribeInstanceTopology (at most
# 100 a call, in the run's Region, RUN_REGION else REGION, when that is a Region name) when the AWS CLI is on the
# PATH. Each answer line whose first three fields are network node ids is one instance: network_nodes_layer1 to
# _layer3 count the distinct nodes in each field (layer 1 is the top of the network), _layer4 too when every
# instance's topology has four layers, and network_instances_found counts the lines. Otherwise, or when the call
# fails, a NOTE says why (a failed call's gives the error's code, never its message), and the row is recorded without
# them.
PLACEMENT_FIELDS=""
_placement_form='^[A-Za-z0-9._-]{1,255}$'
_placement_group="${PLACEMENT_GROUP:-}"
if [ -n "${_placement_group}" ]; then
    if ! ( LC_ALL=C; [[ "${_placement_group}" =~ $_placement_form ]] ); then
        echo "WARN: placement_group: '${_placement_group}' is not a placement group name; left out." >&2
        _placement_group=""
    fi
else
    _placement_token=$(curl -fs --connect-timeout 2 --max-time 5 -X PUT "http://169.254.169.254/latest/api/token" \
        -H "X-aws-ec2-metadata-token-ttl-seconds: 60" 2>/dev/null) || _placement_token=""
    if [ -n "${_placement_token}" ]; then
        _placement_group=$(curl -fs --connect-timeout 2 --max-time 5 \
            -H "X-aws-ec2-metadata-token: ${_placement_token}" \
            "http://169.254.169.254/latest/meta-data/placement/group-name" 2>/dev/null) || _placement_group=""
    fi
    ( LC_ALL=C; [[ "${_placement_group}" =~ $_placement_form ]] ) || _placement_group=""
fi
if [ -n "${_placement_group}" ]; then
    printf -v PLACEMENT_FIELDS '    %-21s {"S": "%s"},' '"placement_group":' "${_placement_group}"
fi
_placement_ids=() _placement_words=() _placement_bad_id=0
_placement_input="${INSTANCE_IDS:-}"
read -r -d '' -a _placement_words <<< "${_placement_input//,/ }" || true
for _placement_id in "${_placement_words[@]:-}"; do
    [ -n "${_placement_id}" ] || continue
    if ( LC_ALL=C; [[ "${_placement_id}" =~ ^i-[0-9a-f]{8,17}$ ]] ); then
        case " ${_placement_ids[*]:-} " in *" ${_placement_id} "*) ;; *) _placement_ids+=("${_placement_id}") ;; esac
    else
        echo "WARN: instance-ids: '${_placement_id}' is not an instance id; left out." >&2
        _placement_bad_id=1
    fi
done
if [ "${_placement_bad_id}" -eq 1 ]; then
    echo "NOTE: network nodes not recorded: INSTANCE_IDS holds a value that is not an instance id." >&2
elif [ "${#_placement_ids[@]}" -eq 0 ]; then
    :   # none given, or separators only
elif ! command -v aws >/dev/null 2>&1; then
    echo "NOTE: network nodes not recorded: no AWS CLI on the PATH." >&2
else
    _topology_region="${RUN_REGION:-${REGION:-}}"
    ( LC_ALL=C; [[ "${_topology_region}" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] ) || _topology_region=""
    _topology="" _topology_rc=0
    for (( _topology_i = 0; _topology_i < ${#_placement_ids[@]}; _topology_i += 100 )); do
        # AWS_CLI_SESSION_ID_DISABLED: AWS CLI v2 then writes no session cache under $HOME.
        _topology_answer="$(AWS_CLI_SESSION_ID_DISABLED=true aws ec2 describe-instance-topology \
            ${_topology_region:+--region "${_topology_region}"} --instance-ids "${_placement_ids[@]:_topology_i:100}" \
            --query 'Instances[].NetworkNodes' --output text --cli-connect-timeout 5 --cli-read-timeout 10 2>&1)" \
            || { _topology_rc=$?; _topology="${_topology_answer}"; break; }
        _topology+="${_topology_answer}"$'\n'
    done
    if [ "${_topology_rc}" -ne 0 ]; then
        _topology_code="$(printf '%s\n' "${_topology}" | grep -oE 'An error occurred \([A-Za-z0-9.]+\)' | head -1 \
            | sed -E 's/^An error occurred \((.*)\)$/\1/' || true)"
        _topology_hint=""
        case "${_topology_code}" in
            *Unauthorized*|*AccessDenied*) _topology_hint="; the node's role needs ec2:DescribeInstanceTopology" ;;
        esac
        echo "NOTE: network nodes not recorded: DescribeInstanceTopology failed" \
             "(${_topology_code:-exit ${_topology_rc}})${_topology_hint}." >&2
    else
        read -r _topology_found _topology_layer1 _topology_layer2 _topology_layer3 _topology_layer4 \
            <<< "$(printf '%s\n' "${_topology}" | awk '
            $1 ~ /^nn-[0-9a-f]+$/ && $2 ~ /^nn-[0-9a-f]+$/ && $3 ~ /^nn-[0-9a-f]+$/ {
                n++; for (l = 1; l <= 3; l++) if (!seen[l, $l]++) c[l]++
                if ($4 ~ /^nn-[0-9a-f]+$/) { n4++; if (!seen[4, $4]++) c[4]++ }
            }
            END { if (n) printf "%d %d %d %d %s\n", n, c[1], c[2], c[3], (n4 == n ? c[4] : "") }')" || true
        if [ -n "${_topology_found}" ]; then
            for _topology_pair in "network_nodes_layer1=${_topology_layer1}" \
                    "network_nodes_layer2=${_topology_layer2}" "network_nodes_layer3=${_topology_layer3}" \
                    "network_nodes_layer4=${_topology_layer4}" "network_instances_found=${_topology_found}"; do
                [ -n "${_topology_pair#*=}" ] || continue
                printf -v _topology_line '    %-21s {"N": "%s"},' "\"${_topology_pair%%=*}\":" "${_topology_pair#*=}"
                PLACEMENT_FIELDS+="${PLACEMENT_FIELDS:+$'\n'}${_topology_line}"
            done
        else
            echo "NOTE: network nodes not recorded: DescribeInstanceTopology described none of the instances." >&2
        fi
    fi
fi

# The MPI the run used. MPI_VERSION is the version the launcher read from the mpirun on the PATH, which need not be
# the MPI the run used: it is recorded only when it is a version of the Open MPI that MPI_STACK names, never for
# thread-MPI (tmpi), which runs no MPI library, and as given for a stack the uploader does not know.
MPI_VERSION_FIELD=""
case "${MPI_VERSION:-unknown}" in
    unknown) ;;
    *)
        _mpi_line="    \"mpi_version\":        {\"S\": \"${MPI_VERSION}\"},"
        if ! ( LC_ALL=C; [[ "${MPI_VERSION}" =~ ^[0-9][A-Za-z0-9._+-]{0,31}$ ]] ); then
            echo "WARN: mpi_version: '${MPI_VERSION}' is not a version; left out." >&2
        else
            case "${MPI_STACK}:${MPI_VERSION}" in
                openmpi-4:4.*|openmpi-5:5.*) MPI_VERSION_FIELD="${_mpi_line}" ;;
                tmpi:*) echo "NOTE: mpi_version not recorded: thread-MPI (MPI_STACK=tmpi) runs no MPI library." >&2 ;;
                openmpi-4:*|openmpi-5:*)
                    echo "NOTE: mpi_version not recorded: ${MPI_VERSION} is not the Open MPI that MPI_STACK names" \
                         "(${MPI_STACK}): the mpirun on the PATH is not the MPI the run used." >&2 ;;
                *) MPI_VERSION_FIELD="${_mpi_line}" ;;
            esac
        fi ;;
esac

# Phase 3 hook: append gpu_count and cuda_version only when BOTH are set.
# When unset (Phase 1 / Phase 2 CPU runs), GPU_FIELDS stays empty and the
# JSON is emitted without those attributes.
GPU_FIELDS=""
if [ -n "${GPU_COUNT:-}" ] && [ -n "${CUDA_VERSION:-}" ]; then
    GPU_FIELDS=",
    \"gpu_count\":         {\"N\": \"${GPU_COUNT}\"},
    \"cuda_version\":      {\"S\": \"${CUDA_VERSION}\"}"
fi
# The fabric the run's MPI used between the nodes, and the bytes the EFA devices sent during the run, summed over the
# nodes, as the recorders record them: FABRIC and EFA_BYTES_SENT (optional) as given; nothing is read on the node.
# Only a fabric name (at most 32 lowercase letters, digits and _;+-, e.g. efa, tcp, shm on one node, or a layered
# libfabric provider such as tcp;ofi_rxm) and a whole number of bytes (each device's hw_counters/tx_bytes after the run
# less before) count, each tested in the C locale: another value is left out with a WARN, and the other field kept.
FABRIC_FIELDS=""
_fabric_form='^[a-z0-9_;+-]{1,32}$'
if [ -n "${FABRIC:-}" ]; then
    if ( LC_ALL=C; [[ "${FABRIC}" =~ $_fabric_form ]] ); then
        printf -v FABRIC_FIELDS '    %-21s {"S": "%s"},' '"fabric":' "${FABRIC}"
    else
        echo "WARN: fabric: '${FABRIC}' is not a fabric name; left out." >&2
    fi
fi
if [ -n "${EFA_BYTES_SENT:-}" ]; then
    if ( LC_ALL=C; [[ "${EFA_BYTES_SENT}" =~ ^[0-9]+$ ]] ); then
        printf -v _efa_bytes_line '    %-21s {"N": "%s"},' '"efa_bytes_sent":' "${EFA_BYTES_SENT}"
        FABRIC_FIELDS+="${FABRIC_FIELDS:+$'\n'}${_efa_bytes_line}"
    else
        echo "WARN: efa_bytes_sent: '${EFA_BYTES_SENT}' is not a whole number of bytes; left out." >&2
    fi
fi

# The software stack: CLUSTER_PLATFORM, PC_VERSION and EFA_INSTALLER_VERSION as the job gives them, each else read on
# this node, the job's own, under RECORDER_SYSROOT (empty but for tests): /opt/parallelcluster/.bootstrapped
# (ParallelCluster and its version) or /opt/aws/pcs/version (PCS and its agent's version), and
# /opt/amazon/efa_installed_packages (the EFA installer's version; efa_version stays the EFA provider's). A value
# given in another form is left out with a WARN, one read in another form silently, and a field with no value is left
# out.
RECORDER_SYSROOT="${RECORDER_SYSROOT:-}"
_version_form='^[0-9][A-Za-z0-9._+-]{0,31}$'
_node_platform=""
_node_pc_version=""
if [ -f "${RECORDER_SYSROOT}/opt/parallelcluster/.bootstrapped" ]; then
    _node_platform="ParallelCluster"
    _node_pc_version="$(grep -oE '[0-9]+\.[0-9]+\.[0-9]+' "${RECORDER_SYSROOT}/opt/parallelcluster/.bootstrapped" 2>/dev/null \
        | head -1 || true)"
elif [ -f "${RECORDER_SYSROOT}/opt/aws/pcs/version" ]; then
    _node_platform="PCS"
    _node_pc_version="$(grep -m1 -E '^[[:space:]]*(export[[:space:]]+)?AGENT_VERSION=' "${RECORDER_SYSROOT}/opt/aws/pcs/version" \
        2>/dev/null | sed -E "s/^[^=]*=//; s/^[\"']//; s/[\"'[:space:]].*$//" || true)"
fi
_node_efa_installer="$(grep -oE 'EFA installer version: *[^ ]+' "${RECORDER_SYSROOT}/opt/amazon/efa_installed_packages" \
    2>/dev/null | awk '{print $NF}' | head -1 || true)"
STACK_FIELDS=""
_stack_field() {   # _stack_field <field> <value given> <value read> <regex> <what>
    local value="$2"
    if [ -n "$value" ]; then
        if ! ( LC_ALL=C; [[ "$value" =~ $4 ]] ); then
            echo "WARN: $1: '$value' is not $5; left out." >&2
            return 0
        fi
    else
        value="$3"
        ( LC_ALL=C; [[ "$value" =~ $4 ]] ) || return 0
    fi
    printf -v value '    %-21s {"S": "%s"},' "\"$1\":" "$value"
    STACK_FIELDS+="${STACK_FIELDS:+$'\n'}${value}"
}
_pc_given="${PC_VERSION:-}"
[ "$_pc_given" != unknown ] || _pc_given=""
_stack_field cluster_platform "${CLUSTER_PLATFORM:-}" "$_node_platform" '^[A-Za-z0-9._-]{1,32}$' "a platform name"
_stack_field pc_version "$_pc_given" "$_node_pc_version" "$_version_form" "a version"
_stack_field efa_installer_version "${EFA_INSTALLER_VERSION:-}" "$_node_efa_installer" "$_version_form" "a version"

cat > "${DYNAMO_FILE}" <<DYNEOF
{
    "job_id":             {"S": "${SLURM_JOB_ID}"},
    "config":             {"S": "${CONFIG}"},
    "timestamp":          {"S": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"},
    "model":              {"S": "${MODEL}"},
    "nodes":              {"N": "${SLURM_JOB_NUM_NODES}"},
${UPTIME_FIELDS}
    "ranks_total":        {"N": "${NRANK_TOTAL}"},
    "ranks_per_node":     {"N": "${NRANK_PER_NODE}"},
    "threads_per_rank":   {"N": "${THREADS_PER_RANK}"},
${PINNING_FIELD}
    "instance_type":      {"S": "${INSTANCE_TYPE}"},
    "cluster_name":       {"S": "${CLUSTER_NAME}"},
    "gromacs_tag":        {"S": "${GROMACS_TAG:-unknown}"},
    "mpi_stack":          {"S": "${MPI_STACK}"},
${MPI_VERSION_FIELD}
    "libfabric_version":  {"S": "${LIBFABRIC_VERSION}"},
    "efa_version":        {"S": "${EFA_VERSION}"},
${FABRIC_FIELDS}
    "kernel":             {"S": "${KERNEL_VERSION}"},
${THP_FIELD}
    "os":                 {"S": "${OS_PRETTY}"},
${STACK_FIELDS}
    "region":             {"S": "${REGION}"},
${PLACEMENT_FIELDS}
    "atoms":              {"N": "${ATOMS}"},
    "nsteps":             {"N": "${LOOP_STEPS}"},
    "ns_per_day":         {"N": "${NS_PER_DAY}"},
    "hour_per_ns":        {"N": "${HOUR_PER_NS}"},
    "wall_time_s":        {"N": "${WALL_TIME}"},
${CONCURRENCY_FIELDS}
    "workdir":            {"S": "${WORKDIR}"}${GPU_FIELDS}
}
DYNEOF

# AWS_CLI_SESSION_ID_DISABLED: AWS CLI v2 then writes no session cache under $HOME.
if AWS_CLI_SESSION_ID_DISABLED=true aws dynamodb put-item \
        --table-name "${DYNAMODB_TABLE}" \
        --region "${DYNAMODB_REGION}" \
        --item file://"${DYNAMO_FILE}" \
        --condition-expression "attribute_not_exists(job_id)" 2>"${DYNAMO_FILE}.put-error"; then
    echo "DynamoDB record stored: job_id=${SLURM_JOB_ID} config=${CONFIG}"
elif grep -q ConditionalCheckFailedException "${DYNAMO_FILE}.put-error" 2>/dev/null; then
    # A row is written once: the table already holds this job_id and config, and the put changed nothing.
    echo "NOTE: ${DYNAMODB_TABLE} already holds job_id=${SLURM_JOB_ID} config=${CONFIG}; nothing was written" \
         "(a row is written once)." >&2
    echo "      The JSON is kept at ${DYNAMO_FILE}." >&2
else
    cat "${DYNAMO_FILE}.put-error" >&2 2>/dev/null || true
    echo "WARNING: DynamoDB put-item failed; record JSON preserved at ${DYNAMO_FILE}" >&2
fi
rm -f "${DYNAMO_FILE}.put-error" || true

exit 0
