#!/bin/bash
# build-images.sh: build the QuantLib images of one architecture and push them to Amazon ECR. The CodeBuild projects
# of Batch/CloudFormation/create-batch-image.yaml run it from the repository's root, natively: the x86_64 project
# builds the x86_64 images and the arm64 project the arm64 ones.
#
# Images (docker/Dockerfile, Amazon Linux 2023, gcc14, QuantLib 1.44, Boost 1.92.0 headers):
#   generic-<arch>   -O3
#   tuned-<cpu>      -O3 -march=<cpu> (x86_64) or -O3 -mcpu=<cpu> (arm64), for each CPU of TARGETS
#
# The source of the build is one canonical record, with its fields in a fixed order and no timestamp:
#   git      {"type":"git","repository":"<SOURCE_REPOSITORY>","commit":"<SOURCE_COMMIT>"}
#   archive  {"type":"s3","uri":"<SOURCE_S3_URI>","version_id":"<SOURCE_S3_VERSION_ID>","sha256":"<SOURCE_SHA256>"}
# the archive record when SOURCE_S3_URI is set, as the CodeBuild project chooses, else the git one. Each image carries
# it as its label hpc-applications.source and as the "source" field of /opt/quantlib/build-manifest.json, which
# run-benchmark.sh copies into every job's result.json.
#
# Each tag is <image>-<hash>, the hash of the source record and of the files and settings the image is made of: an
# image already in the repository is not built again once its label shows the same source, and another source or a
# change makes a new tag beside the old one.
#
# Environment (set by the CodeBuild project; override them with aws codebuild start-build
# --environment-variables-override):
#   IMAGE_REPOSITORY_URI  <account>.dkr.ecr.<region>.amazonaws.com/<repository>
#   IMAGE_ARCH            x86_64 | arm64
#   TARGETS               CPUs of the tuned images (default: all of the architecture)
#                           x86_64: znver4 znver5 sapphirerapids graniterapids
#                           arm64:  neoverse-v1 neoverse-v2 neoverse-v3
#   SOURCE_REPOSITORY, SOURCE_COMMIT                         the git source
#   SOURCE_S3_URI, SOURCE_S3_VERSION_ID, SOURCE_SHA256       the archive source
set -eo pipefail
shopt -s inherit_errexit
: "${IMAGE_REPOSITORY_URI:?}" "${IMAGE_ARCH:?}"
cd "$(dirname "$0")"
die() { echo "ERROR: $*" >&2; exit 1; }
LABEL=hpc-applications.source

# The source record. The values are checked against fixed patterns, so the record needs no JSON escaping.
if [[ -n "$SOURCE_S3_URI" ]]; then
    S3_URI_RE='^s3://[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]/[A-Za-z0-9!_.*()/+=@,-]+$'
    [[ "$SOURCE_S3_URI" =~ $S3_URI_RE ]] || die "SOURCE_S3_URI must be s3://<bucket>/<key>, a key of letters, digits and !_.*()/+=@,-"
    [[ "$SOURCE_S3_VERSION_ID" =~ ^[A-Za-z0-9._+/=-]{1,1024}$ ]] || die "set SOURCE_S3_VERSION_ID to the archive's object version"
    [[ "$SOURCE_SHA256" =~ ^[0-9a-f]{64}$ ]] || die "set SOURCE_SHA256 to the archive's sha256"
    SOURCE_RECORD=$(printf '{"type":"s3","uri":"%s","version_id":"%s","sha256":"%s"}' \
        "$SOURCE_S3_URI" "$SOURCE_S3_VERSION_ID" "$SOURCE_SHA256")
else
    [[ "$SOURCE_REPOSITORY" =~ ^https://[A-Za-z0-9._/-]+$ ]] || die "set SOURCE_REPOSITORY to the https URL of the git repository"
    [[ "$SOURCE_COMMIT" =~ ^[0-9a-f]{40}$ ]] || die "SOURCE_COMMIT must be a full 40-character commit ID"
    HEAD_COMMIT=$(git rev-parse HEAD) || die "not in a git checkout: set the SOURCE_S3_* variables for an archive"
    [[ "$HEAD_COMMIT" == "$SOURCE_COMMIT" ]] || die "the checkout is at ${HEAD_COMMIT}, not SOURCE_COMMIT ${SOURCE_COMMIT}"
    SOURCE_RECORD=$(printf '{"type":"git","repository":"%s","commit":"%s"}' "$SOURCE_REPOSITORY" "$SOURCE_COMMIT")
fi
echo "==> source ${SOURCE_RECORD}"

case "$IMAGE_ARCH" in
    x86_64) UNAME_M=x86_64;  ALL_TARGETS="znver4 znver5 sapphirerapids graniterapids" ;;
    arm64)  UNAME_M=aarch64; ALL_TARGETS="neoverse-v1 neoverse-v2 neoverse-v3" ;;
    *) echo "IMAGE_ARCH must be x86_64 or arm64" >&2; exit 2 ;;
esac
[[ "$(uname -m)" == "$UNAME_M" ]] || { echo "this host is $(uname -m): build the ${IMAGE_ARCH} images on ${UNAME_M}" >&2; exit 2; }
TARGETS="${TARGETS:-$ALL_TARGETS}"
for target in $TARGETS; do
    [[ " $ALL_TARGETS " == *" $target "* ]] || { echo "unknown ${IMAGE_ARCH} target '${target}'" >&2; exit 2; }
done
REGISTRY="${IMAGE_REPOSITORY_URI%%/*}"
REPOSITORY="${IMAGE_REPOSITORY_URI#*/}"
REGION=$(echo "$REGISTRY" | cut -d. -f4)

aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY"

exists() {  # 0: the tag is in the repository, 1: it is not; any other error stops the build
    local out
    out=$(aws ecr describe-images --region "$REGION" --repository-name "$REPOSITORY" --image-ids imageTag="$1" 2>&1 >/dev/null) && return 0
    [[ "$out" == *ImageNotFoundException* ]] && return 1
    echo "$out" >&2
    exit 1
}

remote_source() {  # the source label of an image in the repository, read from its image configuration
    local manifest digest url
    manifest=$(aws ecr batch-get-image --region "$REGION" --repository-name "$REPOSITORY" --image-ids imageTag="$1" \
        --accepted-media-types application/vnd.docker.distribution.manifest.v2+json application/vnd.oci.image.manifest.v1+json \
        --query 'images[0].imageManifest' --output text)
    digest=$(printf '%s' "$manifest" | python3 -c 'import json, sys; print(json.load(sys.stdin)["config"]["digest"])') \
        || die "cannot read the image configuration of ${1}"
    url=$(aws ecr get-download-url-for-layer --region "$REGION" --repository-name "$REPOSITORY" --layer-digest "$digest" \
        --query downloadUrl --output text)
    curl -fsSL "$url" | python3 -c 'import json, sys; print((json.load(sys.stdin)["config"].get("Labels") or {}).get(sys.argv[1], ""))' "$LABEL"
}

image() {  # image <name> <BUILD> <TARGET>
    local tag found
    tag="$1-$({ printf '%s %s %s\n' "$IMAGE_ARCH" "$2" "$3"; printf '%s\n' "$SOURCE_RECORD"; cat docker/Dockerfile docker/build-quantlib.sh docker/run-benchmark.sh; } | sha256sum | cut -c1-12)"
    if exists "$tag"; then
        found=$(remote_source "$tag")
        [[ "$found" == "$SOURCE_RECORD" ]] || die "${tag} is in the repository with source '${found}', not ${SOURCE_RECORD}"
        echo "==> ${tag}: already in the repository, from the same source"
        return 0
    fi
    echo "==> building ${tag}"
    local t0=$SECONDS
    docker build --progress=plain -f docker/Dockerfile -t "${IMAGE_REPOSITORY_URI}:${tag}" \
        --build-arg BUILD="$2" --build-arg TARGET="$3" --build-arg SOURCE_RECORD="$SOURCE_RECORD" \
        --label "${LABEL}=${SOURCE_RECORD}" .
    # The record must be in the image's label and build manifest before the image is pushed
    found=$(docker inspect --format "{{ index .Config.Labels \"${LABEL}\" }}" "${IMAGE_REPOSITORY_URI}:${tag}")
    [[ "$found" == "$SOURCE_RECORD" ]] || die "${tag} was built with the label '${found}', not ${SOURCE_RECORD}"
    found=$(docker run --rm --entrypoint cat "${IMAGE_REPOSITORY_URI}:${tag}" /opt/quantlib/build-manifest.json)
    grep -qxF "  \"source\": ${SOURCE_RECORD}," <<< "$found" || die "the build manifest of ${tag} does not hold ${SOURCE_RECORD}"
    docker push "${IMAGE_REPOSITORY_URI}:${tag}"
    echo "==> pushed ${tag} after $(( SECONDS - t0 )) s, source in its label and build manifest"
}

image "generic-${IMAGE_ARCH}" generic ""
for target in $TARGETS; do
    image "tuned-${target}" tuned "$target"
done
echo "==> images in ${IMAGE_REPOSITORY_URI}:"
aws ecr describe-images --region "$REGION" --repository-name "$REPOSITORY" \
    --query 'sort_by(imageDetails,&imagePushedAt)[].[imageTags[0],imageDigest]' --output text
