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

# Detect cluster platform: ParallelCluster or PCS
if [ -f /opt/parallelcluster/.bootstrapped ]; then
    pc_version=$(cat /opt/parallelcluster/.bootstrapped | sed "s/aws-parallelcluster-cookbook-//g")
    cluster_platform="ParallelCluster"
elif [ -f /opt/aws/pcs/version ]; then
    pc_version=$(grep AGENT_VERSION /opt/aws/pcs/version | cut -d"'" -f2)
    pc_version="PCS-agent-${pc_version}"
    # Try to get cluster name from Slurm
    cluster_name=$(scontrol show config 2>/dev/null | grep ClusterName | awk '{print $3}')
    if [ -n "$cluster_name" ]; then
        pc_version="${pc_version} (${cluster_name})"
    fi
    cluster_platform="PCS"
else
    pc_version="Unknown"
    cluster_platform="Unknown"
fi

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

kernel_version=$(uname -a)
. /etc/os-release

efa_version=$(fi_info -p efa -t FI_EP_RDM | grep version | awk '{print $2}'| tail -1)

node=$(cat hostfile | head -1)
cores_x_node=$(((SLURM_NPROCS / SLURM_JOB_NUM_NODES ) + ( SLURM_NPROCS % SLURM_JOB_NUM_NODES > 0 )))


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
    "cores_x_node": {"N": "${cores_x_node}"},
    "HyperThread": {"S": "NO"},
    "aws_region": {"S": "${region}"},
    "fluent_version": {"S": "${fluentversion}"},
    "pc_version": {"S": "${pc_version}"},
    "cluster_platform": {"S": "${cluster_platform}"},
    "libfabric_version": {"S": "${libfabric_version}"},
    "s3": {"S": ""},
    "kernel_version": {"S": "${kernel_version}"},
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
