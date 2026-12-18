#!/bin/bash

# The MPI the run used, for the record's mpi: MPI_VERSION when the job gives it (as mpi holds it: Intel MPI's
# version, for example 2021.13, or openmpi and its version, for example openmpi 4.1.7), else the Intel MPI that
# Fluent's log names (INTELMPI_ROOT: what Fluent used). The mpirun on the PATH is not read: Fluent starts an MPI of
# its own, which need not be that one. With neither, mpi is left out of the record.
mpi_ver=""
mpi_form='^[A-Za-z0-9][A-Za-z0-9 ._+-]{0,47}$'
if [ -n "${MPI_VERSION:-}" ]; then
    if ( LC_ALL=C; [[ "${MPI_VERSION}" =~ $mpi_form ]] ); then
        mpi_ver="${MPI_VERSION}"
    else
        echo "WARN: mpi: '${MPI_VERSION}' is not an MPI version; left out." >&2
    fi
else
    mpi_ver=$(grep -h "INTELMPI_ROOT=" *.log 2>/dev/null | grep -oP 'mpi/\K[\d.]+' | head -1)
    if [ -z "$mpi_ver" ]; then
        echo "NOTE: mpi not recorded: Fluent's log names no Intel MPI, and the mpirun on the PATH need not be the" \
             "MPI the run used; give MPI_VERSION." >&2
    fi
fi
mpi_field=""
[ -z "$mpi_ver" ] || mpi_field="    \"mpi\": {\"S\": \"${mpi_ver}\"},"

libfabric_version=${libfabric_version:-$(cat *.log | grep "libfabric version:" | awk '{print $6}' |  head -1)}

if [ -z "$libfabric_version" ] ; then
  libfabric_version=$(fi_info --version | grep libfabric: | awk '{print $2}')
fi

execDate=$(date -Is)
# The jobs running on the cluster when the timed phase started and when it ended, this one included, as the recorders
# record them: CONCURRENCY_AT_START and CONCURRENCY_AT_END (optional; e.g. squeue -h -t RUNNING,COMPLETING | wc -l at
# the solver's start and end) as given; nothing is read on the node. Only a whole number counts (tested in the C
# locale): another value is left out with a WARN, and the other field kept.
concurrency_fields=""
for concurrency_pair in "concurrency_at_start=${CONCURRENCY_AT_START:-}" \
        "concurrency_at_end=${CONCURRENCY_AT_END:-}"; do
    [ -n "${concurrency_pair#*=}" ] || continue
    if ( LC_ALL=C; [[ "${concurrency_pair#*=}" =~ ^[0-9]+$ ]] ); then
        concurrency_line="    \"${concurrency_pair%%=*}\": {\"N\": \"${concurrency_pair#*=}\"},"
        concurrency_fields+="${concurrency_fields:+$'\n'}${concurrency_line}"
    else
        echo "WARN: ${concurrency_pair%%=*}: '${concurrency_pair#*=}' is not a whole number of jobs; left out." >&2
    fi
done
# The availability zone, from the instance metadata (IMDSv2), for the record's
# aws_region. The script asks for its own token (in its own variable, so a
# caller's TOKEN is left as it is): a TOKEN from the job may be missing, or
# expired after a long run. Each request gives up after 5 seconds (2 to
# connect), and -f turns an HTTP error into no answer. An answer cut off at
# that limit, or one that is not a zone name (two lowercase letters, then
# hyphen-separated lowercase letters and digits, tested in the C locale: in
# some locales [a-z] leaves out i), a proxy's page for example, counts as none:
# aws_region is then empty, and the record keeps valid JSON.
imds_token=$(curl -fs --connect-timeout 2 --max-time 5 -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 21600") || imds_token=""
region=$(curl -fs --connect-timeout 2 --max-time 5 -H "X-aws-ec2-metadata-token: ${imds_token}" http://169.254.169.254/latest/meta-data/placement/availability-zone) || region=""
( LC_ALL=C; [[ "${region}" =~ ^[a-z]{2}(-[a-z0-9]+)+$ ]] ) || region=""
# The placement group and the network nodes, as the recorders record them (two optional env vars). PLACEMENT_GROUP:
# the placement group the instances ran in, else the instance metadata's placement/group-name (asked with the token
# above, and the same limits). Only a placement group name counts (^[A-Za-z0-9._-]{1,255}$, tested in the
# C locale): a given value of another form is left out with a WARN, and the metadata is then not asked. INSTANCE_IDS:
# the run's instance ids (space-, comma- or newline-separated), described by EC2's DescribeInstanceTopology (at most
# 100 a call, in RUN_REGION when that is a Region name: aws_region is a zone) when the AWS CLI is on the
# PATH. Each answer line whose first three fields are network node ids is one instance: network_nodes_layer1 to
# _layer3 count the distinct nodes in each field (layer 1 is the top of the network), _layer4 too when every
# instance's topology has four layers, and network_instances_found counts the lines. Otherwise, or when the call
# fails, a NOTE says why (a failed call's gives the error's code, never its message), and the row is recorded without
# them.
placement_fields=""
placement_form='^[A-Za-z0-9._-]{1,255}$'
placement_group_name="${PLACEMENT_GROUP:-}"
if [ -n "${placement_group_name}" ]; then
    if ! ( LC_ALL=C; [[ "${placement_group_name}" =~ $placement_form ]] ); then
        echo "WARN: placement_group: '${placement_group_name}' is not a placement group name; left out." >&2
        placement_group_name=""
    fi
elif [ -n "${imds_token}" ]; then
    placement_group_name=$(curl -fs --connect-timeout 2 --max-time 5 -H "X-aws-ec2-metadata-token: ${imds_token}" \
        http://169.254.169.254/latest/meta-data/placement/group-name) || placement_group_name=""
    ( LC_ALL=C; [[ "${placement_group_name}" =~ $placement_form ]] ) || placement_group_name=""
fi
[ -z "${placement_group_name}" ] || placement_fields="    \"placement_group\": {\"S\": \"${placement_group_name}\"},"
topology_ids=() topology_words=() topology_bad_id=0
topology_input="${INSTANCE_IDS:-}"
read -r -d '' -a topology_words <<< "${topology_input//,/ }" || true
for topology_id in "${topology_words[@]:-}"; do
    [ -n "${topology_id}" ] || continue
    if ( LC_ALL=C; [[ "${topology_id}" =~ ^i-[0-9a-f]{8,17}$ ]] ); then
        case " ${topology_ids[*]:-} " in *" ${topology_id} "*) ;; *) topology_ids+=("${topology_id}") ;; esac
    else
        echo "WARN: instance-ids: '${topology_id}' is not an instance id; left out." >&2
        topology_bad_id=1
    fi
done
if [ "${topology_bad_id}" -eq 1 ]; then
    echo "NOTE: network nodes not recorded: INSTANCE_IDS holds a value that is not an instance id." >&2
elif [ "${#topology_ids[@]}" -eq 0 ]; then
    :   # none given, or separators only
elif ! command -v aws >/dev/null 2>&1; then
    echo "NOTE: network nodes not recorded: no AWS CLI on the PATH." >&2
else
    topology_region="${RUN_REGION:-}"
    ( LC_ALL=C; [[ "${topology_region}" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] ) || topology_region=""
    topology_text="" topology_rc=0
    for (( topology_i = 0; topology_i < ${#topology_ids[@]}; topology_i += 100 )); do
        # AWS_CLI_SESSION_ID_DISABLED: AWS CLI v2 then writes no session cache under $HOME.
        topology_answer="$(AWS_CLI_SESSION_ID_DISABLED=true aws ec2 describe-instance-topology \
            ${topology_region:+--region "${topology_region}"} --instance-ids "${topology_ids[@]:topology_i:100}" \
            --query 'Instances[].NetworkNodes' --output text --cli-connect-timeout 5 --cli-read-timeout 10 2>&1)" \
            || { topology_rc=$?; topology_text="${topology_answer}"; break; }
        topology_text+="${topology_answer}"$'\n'
    done
    if [ "${topology_rc}" -ne 0 ]; then
        topology_code=$(printf '%s\n' "${topology_text}" | grep -oE 'An error occurred \([A-Za-z0-9.]+\)' | head -1 \
            | sed -E 's/^An error occurred \((.*)\)$/\1/')
        topology_hint=""
        case "${topology_code}" in
            *Unauthorized*|*AccessDenied*) topology_hint="; the node's role needs ec2:DescribeInstanceTopology" ;;
        esac
        echo "NOTE: network nodes not recorded: DescribeInstanceTopology failed" \
             "(${topology_code:-exit ${topology_rc}})${topology_hint}." >&2
    else
        read -r topology_found topology_layer1 topology_layer2 topology_layer3 topology_layer4 \
            <<< "$(printf '%s\n' "${topology_text}" | awk '
            $1 ~ /^nn-[0-9a-f]+$/ && $2 ~ /^nn-[0-9a-f]+$/ && $3 ~ /^nn-[0-9a-f]+$/ {
                n++; for (l = 1; l <= 3; l++) if (!seen[l, $l]++) c[l]++
                if ($4 ~ /^nn-[0-9a-f]+$/) { n4++; if (!seen[4, $4]++) c[4]++ }
            }
            END { if (n) printf "%d %d %d %d %s\n", n, c[1], c[2], c[3], (n4 == n ? c[4] : "") }')"
        if [ -n "${topology_found}" ]; then
            for topology_pair in "network_nodes_layer1=${topology_layer1}" "network_nodes_layer2=${topology_layer2}" \
                    "network_nodes_layer3=${topology_layer3}" "network_nodes_layer4=${topology_layer4}" \
                    "network_instances_found=${topology_found}"; do
                [ -n "${topology_pair#*=}" ] || continue
                topology_line="    \"${topology_pair%%=*}\": {\"N\": \"${topology_pair#*=}\"},"
                placement_fields+="${placement_fields:+$'\n'}${topology_line}"
            done
        else
            echo "NOTE: network nodes not recorded: DescribeInstanceTopology described none of the instances." >&2
        fi
    fi
fi

# The software stack: CLUSTER_PLATFORM, PC_VERSION and EFA_INSTALLER_VERSION as the job gives them, each else read on
# this node, the job's own, under RECORDER_SYSROOT (empty but for tests): /opt/parallelcluster/.bootstrapped
# (ParallelCluster and its version) or /opt/aws/pcs/version (PCS and its agent's version), and
# /opt/amazon/efa_installed_packages (the EFA installer's version; efa_version stays the EFA provider's). A value
# given in another form is left out with a WARN, one read in another form silently, and a field with no value is left
# out.
recorder_sysroot="${RECORDER_SYSROOT:-}"
version_form='^[0-9][A-Za-z0-9._+-]{0,31}$'
node_platform=""
node_pc_version=""
if [ -f "${recorder_sysroot}/opt/parallelcluster/.bootstrapped" ]; then
    node_platform="ParallelCluster"
    node_pc_version=$(grep -oE '[0-9]+\.[0-9]+\.[0-9]+' "${recorder_sysroot}/opt/parallelcluster/.bootstrapped" 2>/dev/null \
        | head -1)
elif [ -f "${recorder_sysroot}/opt/aws/pcs/version" ]; then
    node_platform="PCS"
    node_pc_version=$(grep -m1 -E '^[[:space:]]*(export[[:space:]]+)?AGENT_VERSION=' "${recorder_sysroot}/opt/aws/pcs/version" \
        2>/dev/null | sed -E "s/^[^=]*=//; s/^[\"']//; s/[\"'[:space:]].*$//")
fi
node_efa_installer=$(grep -oE 'EFA installer version: *[^ ]+' "${recorder_sysroot}/opt/amazon/efa_installed_packages" \
    2>/dev/null | awk '{print $NF}' | head -1)
stack_fields=""
stack_field() {   # stack_field <field> <value given> <value read> <regex> <what>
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
    stack_fields+="${stack_fields:+$'\n'}    \"$1\": {\"S\": \"${value}\"},"
}
stack_field cluster_platform "${CLUSTER_PLATFORM:-}" "$node_platform" '^[A-Za-z0-9._-]{1,32}$' "a platform name"
stack_field pc_version "${PC_VERSION:-}" "$node_pc_version" "$version_form" "a version"
stack_field efa_installer_version "${EFA_INSTALLER_VERSION:-}" "$node_efa_installer" "$version_form" "a version"

read_case=$(cat ${benchmark_name}*.out      | grep "Read case time" | awk '{print $5}' | head -1)
read_data=$(cat ${benchmark_name}*.out      | grep "Read data time" | awk '{print $5}' | head -1)
time_iteration=$(cat ${benchmark_name}*.out | grep "Solver wall time per iteration" | awk '{print $7}' | head -1)
solver_speed=$(cat ${benchmark_name}*.out   | grep "Solver speed" | awk '{print $4}' | head -1)
solver_rating=$(cat ${benchmark_name}*.out  | grep "Solver rating" | awk '{print $4}' | head -1)    

# A run is recorded only when its output gives a positive Solver rating: a run that ended before the benchmark's end
# prints none. Each other metric is recorded only when the output gives it as a number, never as 0.
number_form='^[0-9]+([.][0-9]+)?([eE][-+]?[0-9]+)?$'
if ! ( LC_ALL=C; [[ "${solver_rating}" =~ $number_form ]] ) || ! awk -v r="${solver_rating}" 'BEGIN { exit !(r > 0) }'; then
    echo "ERROR: ${benchmark_name}*.out gives no positive Solver rating; nothing recorded." >&2
    return 1 2>/dev/null || exit 1
fi
metric_fields=""
for metric in read_case read_data time_iteration solver_speed; do
    if ( LC_ALL=C; [[ "${!metric}" =~ $number_form ]] ); then
        metric_fields+="${metric_fields:+$'\n'}    \"${metric}\": {\"N\": \"${!metric}\"},"
    else
        echo "NOTE: ${metric} not recorded: ${benchmark_name}*.out gives no number for it." >&2
    fi
done

# The kernel release (uname -r, on Linux; uname -a also gave the node's host name).
kernel_version=""
[ "$(uname -s 2>/dev/null)" != Linux ] || kernel_version=$(uname -r 2>/dev/null)
( LC_ALL=C; [[ "${kernel_version}" =~ ^[0-9][A-Za-z0-9._+~-]{0,63}$ ]] ) || kernel_version=""
. /etc/os-release
# The transparent huge pages setting during the run, as the recorders record it: THP_ENABLED (optional: always,
# madvise or never) as given, else the bracketed word of /sys/kernel/mm/transparent_hugepage/enabled on this node, the
# job's own (under RECORDER_SYSROOT, empty but for tests). A given value of another form is left out with a WARN, and
# the node is then not read for it; a file of another form gives nothing.
thp_field=""
thp_setting="${THP_ENABLED:-}"
if [ -n "${thp_setting}" ]; then
    case "${thp_setting}" in
        always|madvise|never) ;;
        *) echo "WARN: thp_enabled: '${thp_setting}' is not always, madvise or never; left out." >&2; thp_setting="" ;;
    esac
else
    thp_setting=$(LC_ALL=C sed -n 's/^[^[]*\[\([^]]*\)\].*$/\1/p' \
        "${RECORDER_SYSROOT:-}/sys/kernel/mm/transparent_hugepage/enabled" 2>/dev/null | head -1)
    case "${thp_setting}" in always|madvise|never) ;; *) thp_setting="" ;; esac
fi
[ -z "${thp_setting}" ] || thp_field="    \"thp_enabled\": {\"S\": \"${thp_setting}\"},"

efa_version=$(fi_info -p efa -t FI_EP_RDM | grep version | awk '{print $2}'| tail -1)
# The fabric the run's MPI used between the nodes, and the bytes the EFA devices sent during the run, summed over the
# nodes, as the recorders record them: FABRIC and EFA_BYTES_SENT (optional) as given; nothing is read on the node.
# Only a fabric name (at most 32 lowercase letters, digits and _;+-, e.g. efa, tcp, shm on one node, or a layered
# libfabric provider such as tcp;ofi_rxm) and a whole number of bytes (each device's hw_counters/tx_bytes after the run
# less before) count, each tested in the C locale: another value is left out with a WARN, and the other field kept.
fabric_fields=""
fabric_form='^[a-z0-9_;+-]{1,32}$'
if [ -n "${FABRIC:-}" ]; then
    if ( LC_ALL=C; [[ "${FABRIC}" =~ $fabric_form ]] ); then
        fabric_fields="    \"fabric\": {\"S\": \"${FABRIC}\"},"
    else
        echo "WARN: fabric: '${FABRIC}' is not a fabric name; left out." >&2
    fi
fi
if [ -n "${EFA_BYTES_SENT:-}" ]; then
    if ( LC_ALL=C; [[ "${EFA_BYTES_SENT}" =~ ^[0-9]+$ ]] ); then
        fabric_fields+="${fabric_fields:+$'\n'}    \"efa_bytes_sent\": {\"N\": \"${EFA_BYTES_SENT}\"},"
    else
        echo "WARN: efa_bytes_sent: '${EFA_BYTES_SENT}' is not a whole number of bytes; left out." >&2
    fi
fi

node=$(cat hostfile | head -1)
# The pinning the run used, as the recorders record it: PINNING (optional; e.g. flexible-cores, compact, mpi-default,
# cpubind-bandwidth) as given; nothing is read on the node. Only a pinning name counts: up to 64 letters, digits and
# ._:,=+- characters, tested in the C locale; another value is left out with a WARN.
pinning_field=""
if [ -n "${PINNING:-}" ]; then
    if ( LC_ALL=C; [[ "${PINNING}" =~ ^[A-Za-z0-9._:,=+-]{1,64}$ ]] ); then
        pinning_field="    \"pinning\": {\"S\": \"${PINNING}\"},"
    else
        echo "WARN: pinning: '${PINNING}' is not a pinning name; left out." >&2
    fi
fi
cores_x_node=$(((SLURM_NPROCS / SLURM_JOB_NUM_NODES ) + ( SLURM_NPROCS % SLURM_JOB_NUM_NODES > 0 )))
# Each node's uptime when the timed phase started, as the recorders record it: NODE_UPTIMES_SECONDS (optional), one
# non-negative number of seconds per node, in the launcher's node order, separated by commas, spaces or newlines (e.g.
# 412.5,388.02 on two nodes); nothing is read on the node. Recorded as node_uptimes_seconds, with the smallest as
# min_node_uptime_seconds. A value of another form, or not one value per node (SLURM_JOB_NUM_NODES), leaves both out,
# with a WARN.
uptime_fields=""
uptime_values=() uptime_words=() uptime_ok=1
uptime_input="${NODE_UPTIMES_SECONDS:-}"
read -r -d '' -a uptime_words <<< "${uptime_input//,/ }" || true
for uptime_word in "${uptime_words[@]:-}"; do
    [ -n "${uptime_word}" ] || continue
    if ( LC_ALL=C; [[ "${uptime_word}" =~ ^[0-9]+([.][0-9]+)?$ ]] ); then
        uptime_values+=("${uptime_word}")
    else
        echo "WARN: node_uptimes_seconds: '${uptime_word}' is not a number of seconds; left out, with" \
             "min_node_uptime_seconds." >&2
        uptime_ok=0
        break
    fi
done
if [ "${uptime_ok}" -eq 1 ] && [ "${#uptime_values[@]}" -gt 0 ] \
        && ! { ( LC_ALL=C; [[ "${SLURM_JOB_NUM_NODES:-}" =~ ^[0-9]+$ ]] ) \
               && [ "${#uptime_values[@]}" -eq "$((10#${SLURM_JOB_NUM_NODES}))" ]; }; then
    echo "WARN: node_uptimes_seconds: ${#uptime_values[@]} values for ${SLURM_JOB_NUM_NODES:-} nodes, not one per" \
         "node; left out, with min_node_uptime_seconds." >&2
    uptime_ok=0
fi
if [ "${uptime_ok}" -eq 1 ] && [ "${#uptime_values[@]}" -gt 0 ]; then
    uptime_json=""
    for uptime_word in "${uptime_values[@]}"; do uptime_json+="${uptime_json:+, }{\"N\": \"${uptime_word}\"}"; done
    uptime_min=$(printf '%s\n' "${uptime_values[@]}" | awk 'NR == 1 || $1 + 0 < m + 0 { m = $1 } END { print m }')
    uptime_fields="    \"node_uptimes_seconds\": {\"L\": [${uptime_json}]},
    \"min_node_uptime_seconds\": {\"N\": \"${uptime_min}\"},"
fi


dynamo_file="${benchmark_name}.json"
dynamodb_table_name="Fluent_Benchmarks"

cat > ${dynamo_file} <<EOF
{   
    "working_dir": {"S": "${workdir}"},
    "jobid": {"S": "${SLURM_JOB_ID}"},
    "Instance_type": {"S": "${instanceType}"},
    "Architecture": {"S": "${FLUENT_ARCH}"},
    "dataset": {"S": "${benchmark_name}"},
    "date": {"S": "${execDate}"},
${metric_fields}
    "solver_rating": {"N": "${solver_rating:-0}"},
${mpi_field}
    "vectorization": {"S": "-platform=intel"},
    "num_cores": {"N": "${SLURM_NPROCS}"},
    "num_nodes": {"N": "${SLURM_JOB_NUM_NODES}"},
${uptime_fields}
    "cores_x_node": {"N": "${cores_x_node}"},
${pinning_field}
    "HyperThread": {"S": "NO"},
${concurrency_fields}
    "aws_region": {"S": "${region}"},
${placement_fields}
    "fluent_version": {"S": "${fluentversion}"},
${stack_fields}
    "libfabric_version": {"S": "${libfabric_version}"},
${fabric_fields}
    "s3": {"S": ""},
    "kernel_version": {"S": "${kernel_version}"},
${thp_field}
    "os_version": {"S": "${PRETTY_NAME}"},
    "efa_version": {"S": "${efa_version}"}
}
EOF

# AWS_CLI_SESSION_ID_DISABLED: AWS CLI v2 then writes no session cache under $HOME.
AWS_CLI_SESSION_ID_DISABLED=true aws dynamodb --region us-east-1 put-item --table-name "${dynamodb_table_name}" --item file://${dynamo_file} \
    --condition-expression "attribute_not_exists(working_dir)" 2>"${dynamo_file}.put-error"
put_status=$?
if [ "$put_status" -ne 0 ] && grep -q ConditionalCheckFailedException "${dynamo_file}.put-error" 2>/dev/null; then
    # A row is written once: the table already holds this working_dir, and the put changed nothing.
    echo "NOTE: ${dynamodb_table_name} already holds working_dir=${workdir}; nothing was written" \
         "(a row is written once)." >&2
    echo "      The JSON is kept at ${dynamo_file}." >&2
    put_status=0
else
    cat "${dynamo_file}.put-error" >&2 2>/dev/null
fi
rm -f "${dynamo_file}.put-error"
( exit "$put_status" )
