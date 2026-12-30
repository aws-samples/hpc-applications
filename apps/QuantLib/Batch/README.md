# QuantLib on AWS Batch

[QuantLib](https://www.quantlib.org/) is the open-source C++ library for quantitative finance: pricing, risk and
calibration of options, bonds, swaps and other derivatives. Its `quantlib-benchmark` runs a fixed set of pricing
tasks taken from QuantLib's own test suite on every core of an instance and reports a throughput in tasks per second;
the Phoronix Test Suite profile `pts/quantlib` runs it the same way. This page shows how to build QuantLib into
container images and run that benchmark as [AWS Batch](../../../Batch/README.md) jobs on AMD, Intel and AWS Graviton
instances.

QuantLib uses no MPI and no EFA: one benchmark is one process tree on one instance, so every job here takes one whole
instance, from a job queue of that one instance type.

## Best practices in brief

- Give the benchmark every vCPU of the instance, one worker process per vCPU (`--nProc=<vCPUs>`), in a job that asks
  for all of the instance's vCPUs and 90% of its memory, so that no other job shares the instance.
  `submit-benchmark.sh` does this, and the image's entrypoint stops when the job holds fewer vCPUs.
- Use the image built for the instance's CPU (`-march=znver5`, `-mcpu=neoverse-v2`, ...): `submit-benchmark.sh`
  picks it from the instance family, and the entrypoint refuses an image built for another CPU.
- Give the job a `/dev/shm` larger than Docker's 64 MiB default: the benchmark's workers share their task queue
  there. The job definitions of `register-job-definitions.sh` set 1024 MiB.
- On Intel types the job runs with two hardware threads per core: the launch template does not change the
  instances' CPU options, so simultaneous multithreading stays on, and a c8i.4xlarge (16 vCPUs, 8 cores) runs 16
  worker processes. AMD and Graviton types have one thread per core. Every `result.json` records the instance's cores and
  threads per core.

## Requirements

- An AWS Batch environment from [`Batch/`](../../../Batch/README.md) (stack name `hpc-batch` below), in us-east-2 for
  every instance type on this page: eu-north-1 does not offer c8a.
- A job queue for each instance type you run. The environment has queues for c7a, c8i and c8g at 4xlarge and 48xlarge.
  Add the others with [`batch-queue.yaml`](../../../Batch/CloudFormation/batch-queue.yaml), from the repository's root
  (three instances per queue at a time):

```bash
for q in c8a.4xlarge:48 m8a.4xlarge:48 c9g.4xlarge:48 c8a.48xlarge:576 c9g.48xlarge:576; do
  aws cloudformation deploy --region us-east-2 \
    --stack-name "hpc-batch-queue-$(echo "${q%%:*}" | tr . -)" \
    --template-file Batch/CloudFormation/batch-queue.yaml \
    --parameter-overrides EnvironmentStack=hpc-batch InstanceType="${q%%:*}" MaxvCpus="${q##*:}"
done
```

- `iam:PassRole` on the stack's job role to register the job definitions (see [Running a job](../../../Batch/README.md#running-a-job)).

## Build the images

The images are built with AWS CodeBuild by the template of [Batch/image](../../../Batch/image/README.md), natively on
an x86_64 and an arm64 host, and pushed to an Amazon ECR repository. The build builds one commit, given by its full
ID, and stops unless the checked-out `HEAD` is that commit. Run this from a clone of the repository at the commit
you build, which must hold `apps/QuantLib/Batch` and be in the git repository the build fetches from
(`SourceRepository`, this repository by default; give your fork there for a commit that only your fork has):

```bash
aws cloudformation deploy --region us-east-2 \
  --stack-name hpc-batch-images \
  --template-file Batch/CloudFormation/create-batch-image.yaml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides RepositoryName=hpc-applications/quantlib BuildScript=apps/QuantLib/Batch/build-images.sh \
    SourceCommit=$(git rev-parse HEAD)

aws codebuild start-build --region us-east-2 --project-name hpc-batch-images-x86_64
aws codebuild start-build --region us-east-2 --project-name hpc-batch-images-arm64
```

Each build's log starts with the commit it checked out (`source: <repository> at <commit> (detached HEAD)`). To
build from an archive in S3 instead, with its object version and sha256 checked, see
[Building from your own copy](../../../Batch/image/README.md#building-from-your-own-copy).

The source stays recorded after the build logs expire. `build-images.sh` forms one record of it, with its fields in
a fixed order and no timestamp: `{"type":"git","repository":"<URL>","commit":"<commit>"}`, or
`{"type":"s3","uri":"s3://<bucket>/<key>","version_id":"<version>","sha256":"<sha256>"}` for an archive. Each image
carries that record in its label `hpc-applications.source` and in the `source` field of its build manifest, which
every job copies into its `result.json`. The record is also part of the image's tag, so a build from another commit,
repository or archive version makes new tags; before it reuses a tag already in the repository, the build checks
that the image's label holds the same record.

[`build-images.sh`](build-images.sh) builds, for each architecture, a generic image and one tuned image per CPU, from
[`docker/Dockerfile`](docker/Dockerfile): Amazon Linux 2023 (the base image pinned by digest) with its `gcc14`
compilers, QuantLib 1.44 and the Boost 1.92.0 headers (both downloads checked against their sha256), `-O3` for the
generic build and `-O3` plus the CPU's target for the tuned one:

| CPU | Instances | Image | Target |
|---|---|---|---|
| any x86_64 | | `generic-x86_64` | `-O3` |
| AMD EPYC 4th gen (Genoa, Zen 4) | c7a, m7a, r7a, hpc7a | `tuned-znver4` | `-march=znver4` |
| AMD EPYC 5th gen (Turin, Zen 5) | c8a, m8a, r8a, hpc8a | `tuned-znver5` | `-march=znver5` |
| Intel Xeon 4th gen (Sapphire Rapids) | c7i, m7i, r7i | `tuned-sapphirerapids` | `-march=sapphirerapids` |
| Intel Xeon 6 (Granite Rapids) | c8i, m8i, r8i | `tuned-graniterapids` | `-march=graniterapids` |
| any arm64 | | `generic-arm64` | `-O3` |
| AWS Graviton3, 3E (Neoverse V1) | c7g, m7g, r7g, hpc7g | `tuned-neoverse-v1` | `-mcpu=neoverse-v1` |
| AWS Graviton4 (Neoverse V2) | c8g, m8g, r8g | `tuned-neoverse-v2` | `-mcpu=neoverse-v2` |
| AWS Graviton5 (Neoverse V3) | c9g, m9g | `tuned-neoverse-v3` | `-mcpu=neoverse-v3` |

The build stops when `gcc14` does not accept a target, rather than building for another CPU. It compiles the
library and the benchmark only (the CMake targets `ql_library` and `ql_benchmark`), as a shared library, with
QuantLib's parallel unit-test runner on (the benchmark runs its workers through it). Each image holds
`/opt/quantlib/build-manifest.json` (the source record, versions, checksums, compiler, flags and the benchmark's
compile line). An image tag is `<image>-<hash of its source record and of the files and settings it is made of>`, so
an image already in the repository is not built again for the same source. Set `TARGETS` for a build to build fewer CPUs:

```bash
aws codebuild start-build --region us-east-2 --project-name hpc-batch-images-x86_64 \
  --environment-variables-override name=TARGETS,value="znver5 graniterapids",type=PLAINTEXT
```

Then register one job definition per image, for the environment's job role and log group:

```bash
STACK=hpc-batch AWS_REGION=us-east-2 apps/QuantLib/Batch/register-job-definitions.sh
```

## Benchmark: quantlib-benchmark

```bash
cd apps/QuantLib/Batch
export AWS_REGION=us-east-2 STACK=hpc-batch
# A whole c8g.48xlarge, size L (default), the tuned image for its CPU
./submit-benchmark.sh c8g.48xlarge
# A 16-vCPU instance at size XXS, the generic image, waiting for the result
SIZE=XXS BUILD=generic WAIT=1 ./submit-benchmark.sh c8a.4xlarge
```

The job runs `quantlib-benchmark --nProc=<vCPUs> --verbose=1 --size=<SIZE>`. The size sets how many times the same
task set runs (XXS is the smallest; L runs it 16 times as often). Throughput rises with the size until the instance
is saturated, so compare it only within one size.

### Metrics

[`docker/run-benchmark.sh`](docker/run-benchmark.sh), the image's entrypoint, writes `benchmark.log` and then
`result.json` to the job's CloudWatch log, `result.json` between the lines `==> RESULT JSON BEGIN` and
`==> RESULT JSON END`, with the instance type, CPU, cores and threads per core, kernel, Availability Zone, the
Batch job, queue and compute environment, the image and its build manifest (with the source the image was built
from):

- **System Throughput** in tasks per second (higher is better): the result.
- **Benchmark Runtime** in seconds.
- **Tail Effect Ratio**, as the benchmark prints it: a ratio near 1 means the run had no idle tail, in which some
  workers have finished and others still run. A size-L run below 0.95 is flagged, since its throughput then
  includes an idle tail.

The job ends with a non-zero status when the benchmark failed, printed no throughput, or ran another number of
processes than it was asked for. Read a job's log with:

```bash
aws logs get-log-events --log-group-name /aws/batch/hpc-batch \
  --log-stream-name "$(aws batch describe-jobs --jobs <job id> --query 'jobs[0].container.logStreamName' --output text)" \
  --query 'events[].message' --output text | tr '\t' '\n'
```

QuantLib on Batch ships no DynamoDB recorder (see [`apps/BENCHMARK-RECORDERS.md`](../../BENCHMARK-RECORDERS.md));
`result.json` holds the run's settings and results, under its own field names.

## Performance

The charts and tables below give relative values only: the System Throughput that quantlib-benchmark prints (tasks
per second), the mean over each setting's 3 replicates, against one instance of the same CPU vendor and size, with
the generic image, = 1.00× — higher is faster. Each replicate ran on a newly launched instance that had run no other
job, after one check run that is not in the mean; the bars and the brackets give the lowest and highest replicate
against the same reference. The references are the older type of each vendor (`c8g` for Graviton, `c7a` for AMD)
and, for Intel, `c8i`, the one Intel type. Performance per dollar is the same ratio divided by the ratio of the
instances' us-east-2 On-Demand list prices (Linux, AWS Price List API, read 2026-12-18), with no other fees.

The runs used the templates and scripts on this page and in [`Batch/`](../../../Batch/README.md), unchanged, in
us-east-2 on 2026-12-18: AWS Batch with EC2 On-Demand compute environments and the ECS-optimized Amazon Linux 2023
AMI, the images of `build-images.sh` (QuantLib 1.44 and the Boost 1.92 headers built with gcc14, GCC 14.2.1, `-O3` for
the generic image and `-O3` plus the CPU's `-march`/`-mcpu` for the tuned one), and `submit-benchmark.sh`. Every run
was `quantlib-benchmark --nProc=<vCPUs> --verbose=1 --size=<XXS|L>`, one process per vCPU, on 16-vCPU types at size
XXS and 192-vCPU types at size L (throughput depends on the size, so each value is against a reference of the same
size). Regenerate the three charts with `python3 generate_batch_charts.py` in
[`Doc/img/QuantLib/`](../../../Doc/img/QuantLib/).

### AWS Graviton: Graviton5 against Graviton4

![quantlib-benchmark on AWS Graviton with AWS Batch](../../../Doc/img/QuantLib/QuantLib-Batch-Graviton.png)

Relative performance (generic image of `c8g.4xlarge` = 1.00× at size XXS, of `c8g.48xlarge` = 1.00× at size L):

| Instance | Size | Image | Performance | Performance per dollar |
|----------|------|-------|------------:|-----------------------:|
| c8g.4xlarge (Graviton4) | XXS | generic | 1.00× [1.00–1.00] | 1.00× |
| c8g.4xlarge (Graviton4) | XXS | tuned `-mcpu=neoverse-v2` | 1.00× [1.00–1.00] | 1.00× |
| c9g.4xlarge (Graviton5) | XXS | generic | 1.23× [1.23–1.23] | 1.13× |
| c9g.4xlarge (Graviton5) | XXS | tuned `-mcpu=neoverse-v3` | 1.22× [1.22–1.23] | 1.12× |
| c8g.48xlarge (Graviton4) | L | generic | 1.00× [1.00–1.00] | 1.00× |
| c8g.48xlarge (Graviton4) | L | tuned `-mcpu=neoverse-v2` | 1.01× [1.00–1.01] | 1.01× |
| c9g.48xlarge (Graviton5) | L | generic | 1.22× [1.22–1.22] | 1.12× |
| c9g.48xlarge (Graviton5) | L | tuned `-mcpu=neoverse-v3` | 1.22× [1.21–1.22] | 1.12× |

- Graviton5 runs the benchmark 1.22–1.23× as fast as Graviton4 at both sizes (generic images), and gives 1.12–1.13×
  the performance per dollar.
- The CPU target makes no difference on Graviton (within 0.6%): the generic image is enough.

### AMD EPYC: Turin against Genoa

![quantlib-benchmark on AMD EPYC with AWS Batch](../../../Doc/img/QuantLib/QuantLib-Batch-AMD.png)

Relative performance (generic image of `c7a.4xlarge` = 1.00× at size XXS, of `c7a.48xlarge` = 1.00× at size L):

| Instance | Size | Image | Performance | Performance per dollar |
|----------|------|-------|------------:|-----------------------:|
| c7a.4xlarge (Genoa) | XXS | generic | 1.00× [0.98–1.02] | 1.00× |
| c7a.4xlarge (Genoa) | XXS | tuned `-march=znver4` | 1.03× [1.03–1.04] | 1.03× |
| c8a.4xlarge (Turin) | XXS | generic | 1.36× [1.35–1.36] | 1.29× |
| c8a.4xlarge (Turin) | XXS | tuned `-march=znver5` | 1.40× [1.39–1.40] | 1.33× |
| m8a.4xlarge (Turin) | XXS | generic | 1.35× [1.32–1.36] | 1.14× |
| m8a.4xlarge (Turin) | XXS | tuned `-march=znver5` | 1.37× [1.37–1.37] | 1.16× |
| c7a.48xlarge (Genoa) | L | generic | 1.00× [1.00–1.00] | 1.00× |
| c7a.48xlarge (Genoa) | L | tuned `-march=znver4` | 1.01× [1.00–1.02] | 1.01× |
| c8a.48xlarge (Turin) | L | generic | 1.31× [1.30–1.31] | 1.25× |
| c8a.48xlarge (Turin) | L | tuned `-march=znver5` | 1.34× [1.33–1.34] | 1.27× |

- Turin (c8a) runs the benchmark 1.35× as fast as Genoa (c7a) at size XXS and 1.32× at size L, both images tuned,
  at 1.29× and 1.26× the performance per dollar.
- The CPU target helps on AMD: the tuned image runs 1.01–1.03× as fast as the generic one.
- `m8a.4xlarge` (Turin, general purpose, twice the memory per vCPU of c8a) runs the benchmark 0.98× as fast as
  `c8a.4xlarge`, both tuned. It costs more per hour, so it gives 0.87× the performance per dollar of c8a (1.12× that
  of c7a, both tuned): choose it when the job needs the memory.

### Intel Xeon 6: c8i

![quantlib-benchmark on Intel Xeon 6 with AWS Batch](../../../Doc/img/QuantLib/QuantLib-Batch-Intel.png)

Relative performance (generic image of `c8i.4xlarge` = 1.00× at size XXS, of `c8i.48xlarge` = 1.00× at size L):

| Instance | Size | Image | Performance | Performance per dollar |
|----------|------|-------|------------:|-----------------------:|
| c8i.4xlarge (Xeon 6) | XXS | generic | 1.00× [1.00–1.00] | 1.00× |
| c8i.4xlarge (Xeon 6) | XXS | tuned `-march=graniterapids` | 1.00× [1.00–1.00] | 1.00× |
| c8i.48xlarge (Xeon 6) | L | generic | 1.00× [1.00–1.00] | 1.00× |
| c8i.48xlarge (Xeon 6) | L | tuned `-march=graniterapids` | 1.00× [0.99–1.01] | 1.00× |

- With gcc14, the CPU target makes no measurable difference on Granite Rapids.
- The runs had two hardware threads per core: a c8i.4xlarge (16 vCPUs, 8 cores) ran 16 processes, a c8i.48xlarge
  (192 vCPUs, 96 cores) 192 (see [Best practices in brief](#best-practices-in-brief)).

## Files

| File | What |
|---|---|
| [`docker/Dockerfile`](docker/Dockerfile) | The image: Amazon Linux 2023, gcc14, QuantLib 1.44 |
| [`docker/build-quantlib.sh`](docker/build-quantlib.sh) | Build QuantLib for a CPU target, in the image's build stage |
| [`docker/run-benchmark.sh`](docker/run-benchmark.sh) | The image's entrypoint: checks, quantlib-benchmark, `result.json` |
| [`build-images.sh`](build-images.sh) | Build and push the images of one architecture (run by CodeBuild) |
| [`register-job-definitions.sh`](register-job-definitions.sh) | One job definition per image |
| [`submit-benchmark.sh`](submit-benchmark.sh) | Submit quantlib-benchmark on one whole instance |

## Overrides

| Variable | Scripts | Default |
|---|---|---|
| `STACK` | register, submit | `hpc-batch` |
| `IMAGE_REPOSITORY` | register | `hpc-applications/quantlib` (the instances pull only from repositories under the stack's `ImageRepositoryPrefix`) |
| `TARGETS` | build-images | every CPU of the architecture |
| `BUILD` | submit | `tuned` (or `generic`) |
| `SIZE` | submit | `L` |
| `WAIT` | submit | `0` |
| `MAX_WAIT` | submit | `10800` (seconds) |
| `AWS_REGION` | register, submit | the AWS CLI's Region |
