# Container images for AWS Batch, built with AWS CodeBuild

AWS Batch runs every job from a container image. The CloudFormation template
[`create-batch-image.yaml`](../CloudFormation/create-batch-image.yaml), beside the environment templates in
`Batch/CloudFormation`, creates:

- an Amazon ECR repository, with immutable tags and a scan of each image on push;
- two AWS CodeBuild projects, `<stack>-x86_64` and `<stack>-arm64`, that build an application's images natively on an
  x86_64 and an arm64 host and push them to that repository;
- their CloudWatch Logs group, kept 30 days, and their role (logs, push and pull on that one repository, and, when
  `SourceBucket` is set, `s3:GetObjectVersion` on that bucket's objects).

The instances of an AWS Batch stack pull only from repositories in the stack's Region whose names start with its
`ImageRepositoryPrefix` parameter, `hpc-applications/` by default, so make the repository in that Region and name it
under that prefix.

A build builds one exact source and checks it before it runs anything of it:

- by default, one commit of this repository (or your fork: `SourceRepository`), given by its full 40-character ID in
  `SourceCommit`. A branch or tag name is refused, since it can move. The build fetches that commit, checks it out
  detached and stops unless `HEAD` is that commit;
- or one object version of a `.tar.gz` archive in S3, checked against its sha256 (see
  [Building from your own copy](#building-from-your-own-copy)).

It then runs the application's build script, `BuildScript`, from the repository's root, with `IMAGE_REPOSITORY_URI`
and `IMAGE_ARCH` set. The projects run in privileged mode, which `docker build` needs.

## Build

An application's Batch README gives its `RepositoryName`, `BuildScript` and the commit to build. In general, from a
clone of the repository:

```bash
aws cloudformation deploy \
  --stack-name hpc-batch-images \
  --template-file Batch/CloudFormation/create-batch-image.yaml \
  --capabilities CAPABILITY_IAM \
  --region us-east-2 \
  --parameter-overrides \
    RepositoryName=hpc-applications/<application> \
    BuildScript=apps/<Application>/Batch/build-images.sh \
    SourceCommit=$(git rev-parse origin/main)

aws codebuild start-build --project-name hpc-batch-images-x86_64 --region us-east-2
aws codebuild start-build --project-name hpc-batch-images-arm64 --region us-east-2
```

Follow a build in the CodeBuild console or with
`aws codebuild batch-get-builds --ids <build id> --query 'builds[0].buildStatus'`; its log starts with the source it
checked (`source: <repository> at <commit> (detached HEAD)`). A build variable can be changed for one build, for
example another commit, or a variable that the application's build script reads:

```bash
aws codebuild start-build --project-name hpc-batch-images-x86_64 --region us-east-2 \
  --environment-variables-override name=SOURCE_COMMIT,value=<full commit ID>,type=PLAINTEXT
```

### Building from your own copy

To build a copy of the repository that is not in a public git repository, give in `SourceBucket` the name of a bucket
with versioning on (the build may then read that bucket's object versions). Upload an archive of the commit, note the
object version and the archive's sha256, and start the build with all three:

```bash
git archive --format=tar.gz -o /tmp/source.tar.gz HEAD
SHA256=$(sha256sum /tmp/source.tar.gz | cut -d' ' -f1)
VERSION=$(aws s3api put-object --bucket <bucket> --key source.tar.gz --body /tmp/source.tar.gz \
  --query VersionId --output text)
aws codebuild start-build --project-name hpc-batch-images-x86_64 --region us-east-2 \
  --environment-variables-override \
    name=SOURCE_S3_URI,value=s3://<bucket>/source.tar.gz,type=PLAINTEXT \
    name=SOURCE_S3_VERSION_ID,value="$VERSION",type=PLAINTEXT \
    name=SOURCE_SHA256,value="$SHA256",type=PLAINTEXT
```

The build reads that object version only and stops before extracting it when its sha256 differs, so a later upload
under the same key does not change what the build builds.

## Images kept, and deleting them

The repository has no lifecycle policy, and the repository and its images are kept when the stack is deleted, as
the AMIs of the PCS image template are: a job definition names an image by its tag, so an image that expired would
break the jobs that use it, and the results of a run name the image they ran. The images cost Amazon ECR storage
for as long as they are kept. To remove some, delete them by tag
(`aws ecr batch-delete-image --repository-name <name> --image-ids imageTag=<tag>`) or add a lifecycle policy to the
repository.

A new stack with the same `RepositoryName` fails, since the repository exists: choose another name, or delete the
repository first. `aws ecr delete-repository --repository-name <name> --force` deletes the repository **and every
image in it**, which cannot be undone; deregister the job definitions that use those images first.
