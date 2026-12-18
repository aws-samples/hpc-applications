#!/bin/bash
# register-job-definitions.sh: register one AWS Batch job definition for each QuantLib image in the image repository
# (the newest tag of each image), for the job queues of one AWS Batch stack. Run it after build-images.sh, and again
# after a build that made new tags. A job definition that already names the image is kept.
#
#   STACK=hpc-batch ./register-job-definitions.sh
#   STACK=hpc-batch DEREGISTER=1 ./register-job-definitions.sh    # deregister them, before you delete the stack
#
# The job definitions are named <STACK>-quantlib-<image>, for example hpc-batch-quantlib-tuned-znver5. Each runs its
# image with the stack's job role and log group, and a /dev/shm of 1024 MiB, which holds the benchmark's shared
# task queue (Docker's default is 64 MiB). submit-benchmark.sh sets the vCPUs and memory of each job.
#
# Registering a job definition that names a job role needs iam:PassRole on that role (Batch/README.md).
#
# Environment:
#   STACK             the AWS Batch stack                                 (default hpc-batch)
#   IMAGE_REPOSITORY  the Amazon ECR repository of the images             (default hpc-applications/quantlib)
#   IMAGE_REGION      the Region of the image repository                  (default: the stack's Region)
#   AWS_REGION        the Region of the stack                             (default: the AWS CLI's)
#   DEREGISTER        1: deregister every active <STACK>-quantlib-* job definition instead
set -eo pipefail

STACK="${STACK:-hpc-batch}"
IMAGE_REPOSITORY="${IMAGE_REPOSITORY:-hpc-applications/quantlib}"
REGION="${AWS_REGION:-$(aws configure get region || true)}"
IMAGE_REGION="${IMAGE_REGION:-$REGION}"
die() { echo "ERROR: $*" >&2; exit 1; }
[[ -n "$REGION" ]] || die "set AWS_REGION to the Region of the stack"
aws_() { aws --region "$REGION" "$@"; }

if [[ "${DEREGISTER:-0}" == 1 ]]; then
    for arn in $(aws_ batch describe-job-definitions --status ACTIVE \
            --query "jobDefinitions[?starts_with(jobDefinitionName, '${STACK}-quantlib-')].jobDefinitionArn" --output text); do
        aws_ batch deregister-job-definition --job-definition "$arn"
        echo "deregistered ${arn}"
    done
    exit 0
fi

outputs() { aws_ cloudformation describe-stacks --stack-name "$STACK" --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
JOB_ROLE=$(outputs JobRoleArn)
LOG_GROUP=$(outputs JobLogGroup)
[[ "$JOB_ROLE" == arn:* && -n "$LOG_GROUP" && "$LOG_GROUP" != None ]] || die "stack ${STACK} has no JobRoleArn or JobLogGroup output in ${REGION}"
REGISTRY=$(aws --region "$IMAGE_REGION" ecr describe-repositories --repository-names "$IMAGE_REPOSITORY" \
    --query 'repositories[0].repositoryUri' --output text) || die "no repository ${IMAGE_REPOSITORY} in ${IMAGE_REGION}"

# The newest tag of each image: tags are <image>-<12-character hash>
aws --region "$IMAGE_REGION" ecr describe-images --repository-name "$IMAGE_REPOSITORY" \
    --query 'sort_by(imageDetails[?imageTags], &imagePushedAt)[].imageTags[0]' --output text | tr '\t' '\n' |
    awk '{ name = $0; sub(/-[0-9a-f]{12}$/, "", name); newest[name] = $0 } END { for (n in newest) print n, newest[n] }' |
    sort | while read -r NAME TAG; do
    IMAGE="${REGISTRY}:${TAG}"
    JOBDEF="${STACK}-quantlib-${NAME}"
    FOUND=$(aws_ batch describe-job-definitions --job-definition-name "$JOBDEF" --status ACTIVE \
        --query "jobDefinitions[?containerProperties.image=='${IMAGE}'] | [0].jobDefinitionArn" --output text)
    if [[ -n "$FOUND" && "$FOUND" != None ]]; then echo "kept ${FOUND} (${TAG})"; continue; fi
    PROPS=$(printf '{"image":"%s","jobRoleArn":"%s","resourceRequirements":[{"type":"VCPU","value":"1"},{"type":"MEMORY","value":"1024"}],"linuxParameters":{"sharedMemorySize":1024},"logConfiguration":{"logDriver":"awslogs","options":{"awslogs-group":"%s","awslogs-stream-prefix":"quantlib"}}}' \
        "$IMAGE" "$JOB_ROLE" "$LOG_GROUP")
    ARN=$(aws_ batch register-job-definition --job-definition-name "$JOBDEF" --type container \
        --platform-capabilities EC2 --timeout attemptDurationSeconds=7200 --retry-strategy attempts=1 \
        --container-properties "$PROPS" --query jobDefinitionArn --output text)
    echo "registered ${ARN} (${TAG})"
done
