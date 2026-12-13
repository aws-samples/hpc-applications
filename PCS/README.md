## AWS Parallel Computing Service (PCS)

[AWS Parallel Computing Service](https://aws.amazon.com/pcs/) (PCS) is a managed service that makes it easy to set up and manage high performance computing (HPC) clusters on AWS. <br>
PCS handles the provisioning and management of the Slurm scheduler, compute nodes, and networking, so you can focus on running your HPC workloads. <br>

### What's included

These CloudFormation templates create a PCS cluster with:
- Multiple HPC-optimized compute queues (hpc8a, hpc7a, hpc6id, hpc6a)
- A login node for interactive access via SSM Session Manager
- FSx for Lustre shared filesystem mounted at `/fsx`
- EFS-backed shared `/home` directory
- Passwordless SSH between login and compute nodes
- Support for custom AMIs with Intel MPI pre-installed

### Build your cluster using CloudFormation (1-Click)

Select your preferred AWS Region among the supported ones. You will be asked a few questions about Networking, Storage, and AMI; <br>
If you have no idea how to answer or what these services are, just leave the default values: `AUTO`. <br>
The 1-Click deployment procedure will take care of creating everything needed for your PCS Cluster to run properly. <br>
<br>

| Region       | Type | Launch                                                                                                                                                                                                                                                                                                             |
|--------------| --- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| US  | --- | --- |
| Ohio (us-east-2) | x86 | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/us-east-2.svg)](https://us-east-2.console.aws.amazon.com/cloudformation/home?region=us-east-2#/stacks/quickcreate?templateURL=https%3A%2F%2Fhpc-applications-best-practice.s3.eu-west-1.amazonaws.com%2Fus-east-2.x86.pcs.yaml&stackName=hpc-pcs&param_PrivateSubnet=AUTO&param_FSx=AUTO&param_ClusterSecurityGroup=AUTO&param_CustomAmi=AUTO) |
| EU  | --- | --- |
| Stockholm (eu-north-1) | x86 | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/eu-north-1.svg)](https://eu-north-1.console.aws.amazon.com/cloudformation/home?region=eu-north-1#/stacks/quickcreate?templateURL=https%3A%2F%2Fhpc-applications-best-practice.s3.eu-west-1.amazonaws.com%2Feu-north-1.x86.pcs.yaml&stackName=hpc-pcs&param_PrivateSubnet=AUTO&param_FSx=AUTO&param_ClusterSecurityGroup=AUTO&param_CustomAmi=AUTO) |

<br>

> **_NOTE:_** When `CustomAmi` is set to `AUTO`, the template will build a custom AMI using EC2 Image Builder with Intel MPI pre-installed, in a nested stack made from [`create-pcs-image.yaml`](CloudFormation/create-pcs-image.yaml). This adds approximately 30-45 minutes to the initial stack creation time. The template gives Image Builder no subnet, so Image Builder launches its build instance in the Region's default VPC ([infrastructure settings](https://docs.aws.amazon.com/imagebuilder/latest/userguide/create-infra-config.html)): if your account has no default VPC in the Region, provide an AMI ID instead. To skip the AMI build, provide an existing AMI ID.

> **_NOTE:_** The cluster runs the Slurm version of the `SlurmVersion` parameter: 26.05 by default, or 25.11 (see [Slurm versions in AWS PCS](https://docs.aws.amazon.com/pcs/latest/userguide/slurm-versions.html) for the end of support of each version). With `CustomAmi` set to `AUTO`, the AMI is built for that version. An AMI ID that you provide must hold the AWS PCS agent and that Slurm version: an [AWS PCS sample AMI](https://docs.aws.amazon.com/pcs/latest/userguide/working-with_ami_samples.html) lists the versions it holds in its description. AWS provides sample AMIs for demonstration and does not recommend them for production workloads.

> **_NOTE:_** The cluster size is set to `SMALL` (up to 24 managed instances). Each compute queue supports up to 3 instances. For larger deployments, modify the `Size` and `MaxInstanceCount` values in the template.

<br>

### Build a custom AMI separately

If you prefer to build the AMI independently (recommended for faster cluster deployments), use the Image Builder template:

```bash
aws cloudformation deploy \
  --stack-name pcs-ami-build \
  --template-file PCS/CloudFormation/create-pcs-image.yaml \
  --capabilities CAPABILITY_NAMED_IAM CAPABILITY_AUTO_EXPAND \
  --region us-east-2 \
  --parameter-overrides SlurmVersion=26.05
```

Set `SlurmVersion` to the version that the cluster's `SlurmVersion` parameter will take. As with `AUTO`, Image Builder launches the build's instance in the Region's default VPC. Once the AMI is built, retrieve its ID and pass it as the `CustomAmi` parameter when deploying the cluster template.

See [PCS/ami/README.md](ami/README.md) for more details.

<br>

### Connecting to the cluster

After the CloudFormation stack is completed, go to the `Output` tab to find:
- `PcsConsoleUrl` — Link to the PCS console for your cluster
- `LoginNodeSsmCommand` — CLI command to connect to the login node via SSM Session Manager

You can also connect directly from your terminal:

```bash
aws ec2 describe-instances \
  --region <REGION> \
  --filters "Name=tag:Name,Values=pcs-login-<STACK_NAME>" "Name=instance-state-name,Values=running" \
  --query "Reservations[0].Instances[0].InstanceId" --output text \
  | xargs -I {} aws ssm start-session --region <REGION> --target {}
```

You will find the FSx for Lustre filesystem mounted at `/fsx` and a shared `/home` directory backed by EFS.

<br>

### What the cluster's nodes can reach
A job runs on the cluster's nodes with the nodes' AWS permissions. The login node and every compute node group share one role, `PCSComputeRole`. It gives what the nodes need to join the cluster and mount its file system, Session Manager access to the nodes, and only what you name in four optional parameters, in the **Node access** group of the stack's form:

- `NodeReadBucket1` and `NodeReadBucket2` (**Bucket the nodes may read** and **Second bucket the nodes may read**): the names of up to two S3 buckets the nodes may read (`s3:Get*` and `s3:List*` on each bucket and its objects). Enter a bucket's name only, such as `my-bucket`, with no `s3://` and no path.
- `NodeReadSecretArn` (**Secret the nodes may read (ARN)**): the full ARN of one AWS Secrets Manager secret the nodes may read (`secretsmanager:GetSecretValue` on that secret), for example a licence token.
- `NodeReadParameterName` (**Parameter Store parameter the nodes may read**): the full name of one AWS Systems Manager Parameter Store parameter in the stack's Region that the nodes may read (`ssm:GetParameter` on that parameter), for example a licence key. Enter the whole name, starting with `/`, such as `/my-app/licence-key`, with no wildcard.

Left empty, a parameter gives nothing: the nodes then read no S3 bucket, no secret and no Parameter Store parameter. The role gives no write access to S3 and no way to change a secret or a parameter. A bucket, a secret or a SecureString parameter encrypted with a customer managed AWS KMS key also needs `kms:Decrypt` on that key, which the templates do not give.

Session Manager access (AWS's managed policy `AmazonSSMManagedEC2InstanceDefaultPolicy`, which the `LoginNodeSsmCommand` output uses) gives the nodes what Systems Manager needs to manage them, such as Session Manager sessions and Run Command, and no read of Parameter Store parameters. On a stack launched from an earlier version of these templates, the nodes have `AmazonSSMManagedInstanceCore` instead, which also lets a job read the account's parameters in Systems Manager Parameter Store: [Updating a stack launched from an earlier version](#updating-a-stack-launched-from-an-earlier-version) says how to give them the current access.

#### Writing to one bucket
No script of this repository writes to S3. To let jobs upload results to one bucket, add this statement to `PCSComputeNodePolicy`, the policy under `PCSComputeRole`, in a downloaded copy of the template that you then launch:

```yaml
            Statement:
              # the template's statements, then:
              - Effect: Allow
                Action:
                  - s3:PutObject
                Resource: arn:aws:s3:::<bucket>/*
```

`aws s3 cp` needs only this statement, unless the bucket's default encryption is a customer managed AWS KMS key: an upload then also needs `kms:GenerateDataKey` and `kms:Decrypt` on that key. `aws s3 sync` also lists the bucket, so name the bucket in `NodeReadBucket1` or `NodeReadBucket2` as well.

### Updating a stack launched from an earlier version
A stack launched from an earlier version of these templates gives its nodes more than the jobs need: `AmazonSSMManagedInstanceCore`, which lets a job read the account's parameters in Systems Manager Parameter Store, and, unless it was updated with the template of 2026-12-10, also the `SecretsManagerReadWrite` policy, which lets a job read, change and delete the account's secrets and create and run CloudFormation change sets on its stacks, and `s3:GetObject`, `s3:PutObject` and `s3:ListBucket` on every bucket the account can reach. It also runs Slurm 25.05 or 24.11, the versions that the earlier templates took and that the current template no longer takes, so update it as [Updating a stack that runs Slurm 25.05 or 24.11](#updating-a-stack-that-runs-slurm-2505-or-2411) says.

#### Updating a stack that runs Slurm 25.05 or 24.11
The earlier templates took Slurm 25.05, their default, or 24.11. AWS PCS ended its support for 25.05 on 2026-11-30 and for 24.11 on 2026-05-31. After a version's end of support, no new cluster can be created with it, and AWS PCS states that existing clusters can continue running for up to 12 months without guaranteed support ([Slurm versions in AWS PCS](https://docs.aws.amazon.com/pcs/latest/userguide/slurm-versions.html)). The current template takes Slurm 26.05 or 25.11 only, and AWS PCS updates a cluster from 25.05 or 24.11 to 26.05 ([Updating the scheduler version of a cluster in AWS PCS](https://docs.aws.amazon.com/pcs/latest/userguide/working-with_clusters_version_update.html)).

The update changes the cluster's Slurm version and the launch templates of the login node and of every compute node group. AWS PCS replaces the login node, and the compute nodes that start after the update run Slurm 26.05. To update such a stack:

1. Choose an AMI that holds the AWS PCS agent and Slurm 26.05: the latest [AWS PCS sample AMI](https://docs.aws.amazon.com/pcs/latest/userguide/working-with_ami_samples.html) for x86_64, whose name starts with `aws-pcs-sample_ami-al2023-x86_64` (see the note on `SlurmVersion` above), or one that you build for 26.05 as [Build a custom AMI separately](#build-a-custom-ami-separately) shows.
2. When no job runs and no one is signed in to the login node, update the stack with the current template (**Update**, **Replace existing template**, and the template's Amazon S3 URL, `https://hpc-applications-best-practice.s3.eu-west-1.amazonaws.com/<template file>`, as in the Launch links above). In the form, keep the values of the stack's other parameters, and set:
   - `SlurmVersion` to `26.05`;
   - `CustomAmi` to the ID of the AMI that you chose;
   - `VpcId` to the ID of the VPC that holds the stack's subnet, when the stack reuses an existing subnet (`PrivateSubnet` is not `AUTO`);
   - the node access parameters to what the jobs need (see [What the cluster's nodes can reach](#what-the-clusters-nodes-can-reach)).

The role changes in place. The new access can take a few minutes to take effect, since a change in IAM takes time to become visible everywhere: if a read is refused right after the update, repeat it a few minutes later before you look for another cause.
