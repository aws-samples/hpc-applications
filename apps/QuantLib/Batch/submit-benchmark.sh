#!/bin/bash
# submit-benchmark.sh: run quantlib-benchmark on one whole instance of an AWS Batch job queue made by the templates
# of Batch/CloudFormation.
#
#   submit-benchmark.sh <instance type>
#
# It submits one job to the queue of the instance type (<STACK>-<type with the dot replaced by a hyphen>), with the
# job definition of the build for the type's CPU (register-job-definitions.sh registers them), that takes every vCPU
# and 90% of the memory of the instance, so that the job has the instance to itself. It prints the job's ID; with
# WAIT=1 it waits for the job and prints the RESULT line of its log.
#
# Examples:
#   STACK=hpc-batch SIZE=XXS ./submit-benchmark.sh c8g.4xlarge
#   STACK=hpc-batch SIZE=L BUILD=generic WAIT=1 ./submit-benchmark.sh c8i.48xlarge
#
# Environment:
#   STACK       the AWS Batch stack                            (default hpc-batch)
#   BUILD       tuned | generic                                (default tuned)
#   SIZE        XXS | XS | S | M | L | <repeat count>          (default L)
#   WAIT        1: wait for the job, then print its result     (default 0)
#   MAX_WAIT    seconds WAIT=1 waits at most                   (default 10800)
#   AWS_REGION  the Region of the stack                        (default: the AWS CLI's)
set -eo pipefail

ITYPE="${1:?usage: submit-benchmark.sh <instance type>}"
STACK="${STACK:-hpc-batch}"
BUILD="${BUILD:-tuned}"
SIZE="${SIZE:-L}"
WAIT="${WAIT:-0}"
REGION="${AWS_REGION:-$(aws configure get region || true)}"
die() { echo "ERROR: $*" >&2; exit 1; }
[[ -n "$REGION" ]] || die "set AWS_REGION to the Region of the stack"
[[ "$BUILD" == tuned || "$BUILD" == generic ]] || die "BUILD must be tuned or generic, not '${BUILD}'"
[[ "$SIZE" =~ ^(XXS|XS|S|M|L|[0-9]+)$ ]] || die "SIZE must be XXS, XS, S, M, L or a repeat count, not '${SIZE}'"
( LC_ALL=C; [[ "$ITYPE" =~ ^[a-z][a-z0-9-]*\.[a-z0-9-]+$ ]] ) || die "'${ITYPE}' is not an instance type"
[[ "${MAX_WAIT:-10800}" =~ ^[0-9]+$ ]] || die "MAX_WAIT must be a number of seconds, not '${MAX_WAIT}'"
aws_() { aws --region "$REGION" "$@"; }

# The instance type's architecture, vCPUs and memory
read -r ARCH VCPUS MEM_MIB < <(aws_ ec2 describe-instance-types --instance-types "$ITYPE" \
    --query 'InstanceTypes[0].[ProcessorInfo.SupportedArchitectures[0],VCpuInfo.DefaultVCpus,MemoryInfo.SizeInMiB]' \
    --output text) || true
[[ "$VCPUS" =~ ^[0-9]+$ && "$MEM_MIB" =~ ^[0-9]+$ ]] || die "unknown instance type ${ITYPE} in ${REGION}"
JOB_MEM_MIB=$(( MEM_MIB * 9 / 10 ))

# The image for the type's CPU: the CPUs that run-benchmark.sh detects, by instance family
if [[ "$BUILD" == generic ]]; then
    NAME="generic-${ARCH}"
else
    case "${ITYPE%%.*}" in
        c7a|m7a|r7a|hpc7a)  NAME=tuned-znver4 ;;
        c8a|m8a|r8a|hpc8a)  NAME=tuned-znver5 ;;
        c7i|m7i|r7i)        NAME=tuned-sapphirerapids ;;
        c8i|m8i|r8i)        NAME=tuned-graniterapids ;;
        c7g|m7g|r7g|hpc7g)  NAME=tuned-neoverse-v1 ;;
        c8g|m8g|r8g)        NAME=tuned-neoverse-v2 ;;
        c9g|m9g)            NAME=tuned-neoverse-v3 ;;
        *) die "no tuned build for ${ITYPE}: use BUILD=generic" ;;
    esac
fi
JOBDEF="${STACK}-quantlib-${NAME}"
JOBDEF_ARN=$(aws_ batch describe-job-definitions --job-definition-name "$JOBDEF" --status ACTIVE \
    --query 'reverse(sort_by(jobDefinitions, &revision))[0].jobDefinitionArn' --output text)
[[ -n "$JOBDEF_ARN" && "$JOBDEF_ARN" != None ]] || die "no job definition ${JOBDEF}: run register-job-definitions.sh"

QUEUE="${STACK}-${ITYPE//./-}"
STATE=$(aws_ batch describe-job-queues --job-queues "$QUEUE" --query 'jobQueues[0].[state,status]' --output text)
[[ "$STATE" == $'ENABLED\tVALID' ]] || die "no usable job queue ${QUEUE}: add one with Batch/CloudFormation/batch-queue.yaml"

OVERRIDES=$(printf '{"resourceRequirements":[{"type":"VCPU","value":"%s"},{"type":"MEMORY","value":"%s"}],"environment":[{"name":"SIZE","value":"%s"}]}' \
    "$VCPUS" "$JOB_MEM_MIB" "$SIZE")
JOB_ID=$(aws_ batch submit-job --job-name "quantlib-${ITYPE//./-}-${BUILD}-${SIZE}" --job-queue "$QUEUE" \
    --job-definition "$JOBDEF_ARN" --container-overrides "$OVERRIDES" --query jobId --output text)
echo "submitted ${JOB_ID}: ${NAME} on ${QUEUE}, ${VCPUS} vCPUs, ${JOB_MEM_MIB} MiB, size ${SIZE}"
[[ "$WAIT" == 1 ]] || exit 0

DEADLINE=$(( SECONDS + ${MAX_WAIT:-10800} ))
while :; do
    STATUS=$(aws_ batch describe-jobs --jobs "$JOB_ID" --query 'jobs[0].status' --output text)
    [[ "$STATUS" == SUCCEEDED || "$STATUS" == FAILED ]] && break
    (( SECONDS < DEADLINE )) || die "job ${JOB_ID} is still ${STATUS} after ${MAX_WAIT:-10800} s"
    sleep 30
done
read -r GROUP STREAM < <(aws_ batch describe-jobs --jobs "$JOB_ID" \
    --query 'jobs[0].[container.logConfiguration.options."awslogs-group",container.logStreamName]' --output text)
echo "job ${JOB_ID}: ${STATUS} (log ${GROUP} ${STREAM})"
[[ "$STREAM" == None ]] || aws_ logs get-log-events --log-group-name "$GROUP" --log-stream-name "$STREAM" \
    --query 'events[].message' --output text | tr '\t' '\n' | grep -E '^(==> RESULT [a-z]|ERROR|WARN)' || true
[[ "$STATUS" == SUCCEEDED ]]
