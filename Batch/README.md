## AWS Batch

[AWS Batch](https://aws.amazon.com/batch/) is a managed service that runs batch jobs as containers on Amazon EC2
instances that it starts for the jobs and terminates when they are done. <br>
It fits HPC work that runs on one instance at a time: many independent jobs, parameter sweeps, Monte Carlo tasks and
single-node benchmarks, from container images, with no cluster to manage and no instance running while no job waits.
For tightly coupled MPI jobs across many nodes, use [AWS ParallelCluster](../ParallelCluster/README.md) or
[AWS PCS](../PCS/README.md). <br>

### What's included

These CloudFormation templates create an AWS Batch environment with:
- One job queue per instance type, each with a managed EC2 On-Demand compute environment of that one type, which scales
  from 0 instances: c7a.4xlarge, c8i.4xlarge, c8g.4xlarge, c7a.48xlarge, c8i.48xlarge, c8g.48xlarge (AMD, Intel and
  AWS Graviton at 16 and 192 vCPUs)
- The ECS-optimized Amazon Linux 2023 AMI, which AWS Batch picks for each instance type's architecture
- A role for the jobs that reaches only what you name, and a role for the instances that acts only on the stack's own
  ECS clusters and log group and pulls images only from the account's Amazon ECR repositories whose names start with
  `ImageRepositoryPrefix` (see [What the jobs can reach](#what-the-jobs-can-reach))
- A CloudWatch Logs group for the jobs' output, kept 30 days
- A template that adds a job queue for any other instance type without GPUs
  ([`batch-queue.yaml`](CloudFormation/batch-queue.yaml))
- A template that builds container images with AWS CodeBuild into an Amazon ECR repository
  ([`create-batch-image.yaml`](CloudFormation/create-batch-image.yaml), see [Batch/image/README.md](image/README.md))

### Build your environment using CloudFormation (1-Click)

Select your preferred AWS Region among the supported ones. You will be asked a few questions about Networking; <br>
If you have no idea how to answer or what these services are, just leave the default values: `AUTO`. <br>
The 1-Click deployment procedure will take care of creating everything needed for your AWS Batch environment. <br>
<br>

| Region       | Type | Launch                                                                                                                                                                                                                                                                                                             |
|--------------| --- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| US  | --- | --- |
| Ohio (us-east-2) | x86, Arm | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/us-east-2.svg)](https://us-east-2.console.aws.amazon.com/cloudformation/home?region=us-east-2#/stacks/quickcreate?templateURL=https%3A%2F%2Fhpc-applications-best-practice.s3.eu-west-1.amazonaws.com%2Fus-east-2.batch.yaml&stackName=hpc-batch&param_PrivateSubnet=AUTO&param_ClusterSecurityGroup=AUTO) |
| EU  | --- | --- |
| Stockholm (eu-north-1) | x86, Arm | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/eu-north-1.svg)](https://eu-north-1.console.aws.amazon.com/cloudformation/home?region=eu-north-1#/stacks/quickcreate?templateURL=https%3A%2F%2Fhpc-applications-best-practice.s3.eu-west-1.amazonaws.com%2Feu-north-1.batch.yaml&stackName=hpc-batch&param_PrivateSubnet=AUTO&param_ClusterSecurityGroup=AUTO) |

<br>

Or from a clone of this repository:

```bash
aws cloudformation deploy \
  --stack-name hpc-batch \
  --template-file Batch/CloudFormation/us-east-2.batch.yaml \
  --capabilities CAPABILITY_NAMED_IAM CAPABILITY_AUTO_EXPAND \
  --region us-east-2
```

The stack's name is part of its IAM role names, which IAM limits to 64 characters: give a stack name of at most 40
characters in us-east-2 and 39 in eu-north-1.

> **_NOTE:_** With `PrivateSubnet` set to `AUTO`, the template creates a VPC with two private subnets, NAT gateways and
> an S3 endpoint, in a nested stack made from [`HPC-Networking.yaml`](../ParallelCluster/CloudFormation/HPC-Networking.yaml),
> as the ParallelCluster and PCS templates do. The compute environments use both private subnets. To reuse a subnet,
> give its ID and a security group of its VPC that allows the instances' outbound traffic: the instances need to
> reach Amazon ECS, Amazon ECR and CloudWatch Logs. The instances need no inbound traffic, so the group must not
> allow inbound traffic from outside the VPC (no rule with `0.0.0.0/0`, `::/0` or a public address range), and the
> subnet should be a private one, with no route from an internet gateway to the instances. The `AUTO` group allows
> inbound traffic from the VPC's own address range only. With a subnet of your own, give a security group too: the
> stack refuses `AUTO` for `ClusterSecurityGroup` then.

> **_NOTE:_** Each compute environment runs at most `MaxInstancesPerQueue` instances at a time: 3 by default, up to 9.
> A compute environment has no instance while its queue has no job, so an idle environment costs only its two NAT
> gateways and their public IPv4 addresses. The job queues are named
> `<stack name>-<instance type with the dot replaced by a hyphen>`, for example `hpc-batch-c8g-4xlarge`.

<br>

### Add a job queue for another instance type

Every queue holds one instance type, so that a job sent to it gets that type. To add one, deploy
[`batch-queue.yaml`](CloudFormation/batch-queue.yaml) with the name of the stack above, in the same Region. It uses
that stack's subnets, security group, instance profile, and launch template at the same version as the stack's own
compute environments (the stack's `LaunchTemplateVersion` output), never the template's `$Default`:

```bash
aws cloudformation deploy \
  --stack-name hpc-batch-queue-c8a-4xlarge \
  --template-file Batch/CloudFormation/batch-queue.yaml \
  --region us-east-2 \
  --parameter-overrides EnvironmentStack=hpc-batch InstanceType=c8a.4xlarge MaxvCpus=48
```

`MaxvCpus` is the number of instances times the type's vCPUs (48 for three 16-vCPU instances). The queue is named
`hpc-batch-c8a-4xlarge`. Delete the queue's stack before the environment's stack. An update of the environment's
stack that changes its launch template makes a new version, and CloudFormation refuses it while a queue's stack still
imports the old one: delete the queues' stacks, update the environment, then deploy them again.

<br>

### Running a job

A job runs a container image with a job definition. The example below prints the instance type, the vCPUs and the CPU of
one c8g.4xlarge instance from the Amazon Linux 2023 image, reads the job's output, and removes the job definition.

```bash
export AWS_REGION=us-east-2 STACK=hpc-batch
LOG_GROUP=$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='JobLogGroup'].OutputValue" --output text)

# 1. A job definition: the image, the command, and where the output goes
JOBDEF_ARN=$(aws batch register-job-definition --job-definition-name "${STACK}-cpuinfo" --type container \
  --platform-capabilities EC2 \
  --container-properties "{\"image\":\"public.ecr.aws/amazonlinux/amazonlinux:2023\",
    \"command\":[\"sh\",\"-c\",\"cat /sys/devices/virtual/dmi/id/product_name; nproc; grep -m1 -E 'model name|CPU part' /proc/cpuinfo\"],
    \"resourceRequirements\":[{\"type\":\"VCPU\",\"value\":\"1\"},{\"type\":\"MEMORY\",\"value\":\"1024\"}],
    \"logConfiguration\":{\"logDriver\":\"awslogs\",\"options\":{\"awslogs-group\":\"${LOG_GROUP}\",\"awslogs-stream-prefix\":\"cpuinfo\"}}}" \
  --query jobDefinitionArn --output text)

# 2. Submit it to the queue of the instance type
JOB_ID=$(aws batch submit-job --job-name cpuinfo --job-queue "${STACK}-c8g-4xlarge" \
  --job-definition "$JOBDEF_ARN" --query jobId --output text)

# 3. Wait until it has run (Batch starts an instance first: a few minutes)
aws batch describe-jobs --jobs "$JOB_ID" --query 'jobs[0].status' --output text   # ... SUCCEEDED

# 4. Its output
aws logs get-log-events --log-group-name "$LOG_GROUP" \
  --log-stream-name "$(aws batch describe-jobs --jobs "$JOB_ID" --query 'jobs[0].container.logStreamName' --output text)" \
  --query 'events[].message' --output text | tr '\t' '\n'

# 5. When you no longer need it
aws batch deregister-job-definition --job-definition "$JOBDEF_ARN"
```

The compute environment terminates the instance a few minutes after the queue is empty. A job that should have an
instance to itself asks for all of its vCPUs and most of its memory, so that no other job fits beside it.

> **_NOTE:_** Registering a job definition that names a job role (`jobRoleArn`, the stack's `JobRoleArn` output)
> needs `iam:PassRole` on that role. Submitting jobs needs `batch:SubmitJob` on the queue and the job definition, and
> reading their output `logs:GetLogEvents` on the log group.

<br>

### What the jobs can reach
A job runs in a container with the permissions of its job definition's job role. The stack's job role, the
`JobRoleArn` output, gives only what you name in four optional parameters, in the **Job access** group of the
stack's form:

- `NodeReadBucket1` and `NodeReadBucket2` (**Bucket the jobs may read** and **Second bucket the jobs may read**): the
  names of up to two S3 buckets the jobs may read (`s3:Get*` and `s3:List*` on each bucket and its objects). Enter a
  bucket's name only, such as `my-bucket`, with no `s3://` and no path.
- `NodeReadSecretArn` (**Secret the jobs may read (ARN)**): the full ARN of one AWS Secrets Manager secret the jobs may
  read (`secretsmanager:GetSecretValue` on that secret), for example a licence token.
- `NodeReadParameterName` (**Parameter Store parameter the jobs may read**): the full name of one AWS Systems Manager
  Parameter Store parameter in the stack's Region that the jobs may read (`ssm:GetParameter` on that parameter).
  Enter the whole name, starting with `/`, such as `/my-app/licence-key`, with no wildcard.

Left empty, a parameter gives nothing: the job role then gives no AWS permission at all. A job definition with no job role
gets no credentials of its own, but it can still use the instances' role (see the next paragraphs). The role gives no
write access to S3 and no way to change a secret or a parameter. A bucket, a secret or a SecureString parameter
encrypted with a customer managed AWS KMS key also needs `kms:Decrypt` on that key, which the templates do not give.

AWS Batch runs a job's container in the instance's network (host network mode), so the job can reach the instance
metadata service and use the instances' role. This is the same model as the [PCS](../PCS/README.md) templates, where
a Slurm job can use the node role. On both, the role gives only what its setup needs.
The instances' role of these templates gives:

- the calls of the Amazon ECS agent that registers the instance and runs the jobs' containers, on the ECS clusters
  of the stack's compute environments only (AWS Batch names a compute environment's cluster after it, and every
  compute environment of the stack and of `batch-queue.yaml` is named `<stack name>-<instance type>`);
- image pulls from the Amazon ECR repositories of the account, in the stack's Region, whose names start with
  `ImageRepositoryPrefix` (**Amazon ECR repositories of the job images (name prefix)**, `hpc-applications/` by
  default, which covers the repositories `create-batch-image.yaml` makes as in
  [Batch/image/README.md](image/README.md)). Images from a public
  registry, such as `public.ecr.aws/amazonlinux/amazonlinux:2023` in [Running a job](#running-a-job), need no
  permission;
- the jobs' output to the stack's log group only. A job definition therefore names that log group (the
  `JobLogGroup` output) as `awslogs-group`, as the examples do: a job that logs to another group, such as AWS Batch's
  default `/aws/batch/job`, does not start.

It gives these actions on nothing else: no other repository, log group or ECS cluster of the account, which the AWS
managed policy `AmazonEC2ContainerServiceforEC2Role` would give (it grants its actions on every resource). A PCS
cluster can run containers or send logs too, when its owner adds those permissions to its node role; its jobs then
get them in the same way. Run only images you trust on these job queues, as on any cluster.

The launch template requires IMDSv2 and sets the metadata hop limit to 1 (the ECS-optimized AMI would otherwise give
2), which keeps containers in a bridge network away from the metadata service; it does not apply to host network
mode. A job reads its instance type from `/sys/devices/virtual/dmi/id/product_name` and its vCPUs from the
[ECS task metadata endpoint](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-metadata-endpoint-v4.html).

#### Writing to one bucket
No script of this repository writes to S3: the jobs write their results to their CloudWatch log. To let jobs upload
results to one bucket, add this statement to `BatchJobPolicy`, the policy under `BatchJobRole`, in a downloaded copy
of the template that you then launch (with at least one of the four parameters set, so that the policy exists):

```yaml
              Statement:
                # the template's statements, then:
                - Effect: Allow
                  Action:
                    - s3:PutObject
                  Resource: arn:aws:s3:::<bucket>/*
```

<br>

### Deleting the environment

Deregister the job definitions you registered, delete the stacks of the queues you added with `batch-queue.yaml`,
then the environment's stack. Deleting a stack deletes its compute environments, job queues and log group, and leaves
the job definitions, which belong to no stack. An image repository made with `create-batch-image.yaml` is kept, with
its images, when its stack is deleted ([Batch/image/README.md](image/README.md#images-kept-and-deleting-them) says
how to remove images). The account's first compute environment creates AWS Batch's service-linked role,
`AWSServiceRoleForBatch`, which stays after the stacks are deleted.

```bash
aws cloudformation delete-stack --stack-name hpc-batch-queue-c8a-4xlarge --region us-east-2
aws cloudformation wait stack-delete-complete --stack-name hpc-batch-queue-c8a-4xlarge --region us-east-2
aws cloudformation delete-stack --stack-name hpc-batch --region us-east-2
```
