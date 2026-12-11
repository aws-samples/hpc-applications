## AWS ParallelCluster

Today we have implemented our HPC Application Best Practice using [AWS ParallelCluster](https://aws.amazon.com/hpc/parallelcluster/). <br>
AWS ParallelCluster is an open source cluster management tool that makes it easy for you to deploy and manage High Performance Computing (HPC) clusters on AWS. <br>
ParallelCluster offer a simple graphical user interface [GUI](https://docs.aws.amazon.com/parallelcluster/latest/ug/pcui-using-v3.html) or text file to model and provision the resources needed for your HPC applications in an automated and secure manner. <br>
It also supports multiple instance types and job submission queues, and job schedulers like AWS Batch and Slurm.<br>

### Build your cluster using the CLI
You can build your cluster using the AWS ParallelCluster [CLI](https://docs.aws.amazon.com/parallelcluster/latest/ug/pcluster-v3.html). <br> 
Find example ParallelCluster configuration files under the [config](config) directory. <br>
This configuration files are not working examples as they need you to replace a few tokens (like `subnet-1234567890` or `sg-1234567890`) with the resources you want to use on your AWS account.

### Build your cluster using CloudFormation (1-Click)
In addition, we have build a few working [CloudFormantion](https://aws.amazon.com/cloudformation/) templates that help you to create a new HPC cluster with just 1-Click.<br>
Select your preferred AWS Region among the supported ones. You will be asked a few questions about Networking and Storage; <br>
If you have no idea how to answer or what these services are, just leave the default values: `AUTO`. <br>
The 1-Click deployment procedure will take care of creating everything needed for your HPC Cluster to run properly.<br>
<br>

| Region       | Type | Launch                                                                                                                                                                                                                                                                                                             | 
|--------------| --- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| US  | --- | --- |
| N. Virginia (us-east-1) | Arm | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/us-east-1.svg)](https://us-east-1.console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks/quickcreate?templateURL=https%3A%2F%2Fhpc-applications-best-practice.s3.eu-west-1.amazonaws.com%2Fus-east-1.Arm.pc.yaml&stackName=hpc-best-practice&param_PrivateSubnet=AUTO&param_FSx=AUTO&param_ClusterSecurityGroup=AUTO) |
| Ohio (us-east-2) | x86 | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/us-east-2.svg)](https://us-east-2.console.aws.amazon.com/cloudformation/home?region=us-east-2#/stacks/quickcreate?templateURL=https%3A%2F%2Fhpc-applications-best-practice.s3.eu-west-1.amazonaws.com%2Fus-east-2.x86.pc.yaml&stackName=hpc-best-practice&param_PrivateSubnet=AUTO&param_FSx=AUTO&param_ClusterSecurityGroup=AUTO) |
| EU  | --- | --- |
| Stockholm (eu-north-1)    | x86 | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/eu-north-1.svg)](https://eu-north-1.console.aws.amazon.com/cloudformation/home?region=eu-north-1#/stacks/quickcreate?templateURL=https%3A%2F%2Fhpc-applications-best-practice.s3.eu-west-1.amazonaws.com%2Feu-north-1.x86.pc.yaml&stackName=hpc-best-practice&param_PrivateSubnet=AUTO&param_FSx=AUTO&param_ClusterSecurityGroup=AUTO) |
| Stockholm (eu-north-1)    | GPU | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/eu-north-1.svg)](https://eu-north-1.console.aws.amazon.com/cloudformation/home?region=eu-north-1#/stacks/quickcreate?templateURL=https%3A%2F%2Fhpc-applications-best-practice.s3.eu-west-1.amazonaws.com%2Feu-north-1.GPU.pc.yaml&stackName=hpc-best-practice&param_PrivateSubnet=AUTO&param_FSx=AUTO&param_ClusterSecurityGroup=AUTO) |
| Ireland (eu-west-1)       | x86 | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/eu-west-1.svg)](https://console.aws.amazon.com/) |
| Ireland (eu-west-1)       | Arm | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/eu-west-1.svg)](https://console.aws.amazon.com/) |
| APJ | --- | --- |
| Tokyo (ap-northeast-1) | x86 | [![Launch](https://samdengler.github.io/cloudformation-launch-stack-button-svg/images/ap-northeast-1.svg)](https://console.aws.amazon.com/) |

<br>

> **_NOTE:_**  Please refer to [aws-hpc-recipes](https://github.com/aws-samples/aws-hpc-recipes/) in case you need to leverage advanced AWS ParallelCluster functionalities through interoperable CloudFormation templates designed to work together to build complete HPC environments.

<br>

After the CloudFormation stack is completed you can go to the `Output` tab and click on the `SystemManagerUrl` link. <br>
This link will let you access the HeadNode via SystemManager without using any password or certificate. <br>
(see the image below)

![CloudFormation Output Tab](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/CloudFormationOutput.png?raw=true)

You will find a clone of this repository under `/fsx` .

### What the cluster's nodes can reach
A job runs on the cluster's nodes with the nodes' AWS permissions. The templates give the head node and every compute queue what ParallelCluster needs to run the cluster, Session Manager access to the nodes, and only what you name in four optional parameters, in the **Node access** group of the stack's form:

- `NodeReadBucket1` and `NodeReadBucket2` (**Bucket the nodes may read** and **Second bucket the nodes may read**): the names of up to two S3 buckets the nodes may read (ParallelCluster's read-only `S3Access`: `s3:Get*` and `s3:List*` on each bucket and its objects), for example the bucket that holds the installer that [Fluent-Install.sh](../apps/Fluent/Fluent-Install.sh) reads, or a benchmark case for the Fluent launchers. Enter a bucket's name only, such as `my-bucket`, with no `s3://` and no path.
- `NodeReadSecretArn` (**Secret the nodes may read (ARN)**): the full ARN of one AWS Secrets Manager secret the nodes may read, for example the licence token that the [OptiStruct scripts](../apps/Optistruct) read with `aws secretsmanager get-secret-value`.
- `NodeReadParameterName` (**Parameter Store parameter the nodes may read**): the full name of one AWS Systems Manager Parameter Store parameter in the stack's Region that the nodes may read (`ssm:GetParameter` on that parameter), for example the licence key that the [STAR-CCM+ scripts](../apps/StarCCM/Readme.md) read with `aws ssm get-parameter` when `PODLIC_SSM_PARAMETER` names it. Enter the whole name, starting with `/`, such as `/starccm/pod-key`, with no wildcard.

Left empty, a parameter gives nothing: the nodes then read no S3 bucket, no secret and no Parameter Store parameter beyond what ParallelCluster itself gives them, such as its own bucket for the cluster's configuration and, through AWS's `CloudWatchAgentServerPolicy` for the cluster's CloudWatch logs, the parameters whose names start with `AmazonCloudWatch-`. The templates give the nodes no write access to S3 and no way to change a secret or a parameter. The full-stack templates also let every node read the directory's certificate, which `ad-certificate-setup.sh` installs at boot. A bucket, a secret or a SecureString parameter encrypted with a customer managed AWS KMS key also needs `kms:Decrypt` on that key, which the templates do not give.

Session Manager access (AWS's managed policy `AmazonSSMManagedEC2InstanceDefaultPolicy`, which the `SystemManagerUrl` output uses) gives the nodes what Systems Manager needs to manage them, such as Session Manager sessions and Run Command, and no read of Parameter Store parameters. On a stack launched from an earlier version of these templates, and on a cluster made with `pcluster` from an earlier config, the nodes have `AmazonSSMManagedInstanceCore` instead, which also lets a job read the account's parameters in Systems Manager Parameter Store: [Updating a stack launched from an earlier version](#updating-a-stack-launched-from-an-earlier-version) says how to give them the current access.

Each node runs its boot scripts (`CustomActions`) from [post-install](post-install) as this repository held them at the commit named in its `Script` lines, so a later change to a script reaches only clusters launched from a template that names a later commit ([Changing a boot script](../CONTRIBUTING.md#changing-a-boot-script) says how a change moves those lines).

The CLI configs under [config](config) give the nodes no S3 bucket, no secret and no Parameter Store parameter but, in the Active Directory config, the directory's certificate. Add what the jobs need under each `Iam` of the file, the head node's and every queue's, as the comment above the head node's `Iam` shows: a bucket to read as an `S3Access` entry, `- BucketName: <bucket>`, and one secret or one parameter as the ARN of a policy that allows `secretsmanager:GetSecretValue` on that secret only, or `ssm:GetParameter` on that parameter only, in `AdditionalIamPolicies`.

If you run `pcluster` with the user policy of ParallelCluster's Privileged IAM access mode or `PermissionsBoundary` mode ([AWS ParallelCluster user example policies for managing IAM resources](https://docs.aws.amazon.com/parallelcluster/latest/ug/iam-roles-in-parallelcluster-v3.html#iam-roles-in-parallelcluster-v3-user-policy-manage-iam)), add `arn:aws:iam::aws:policy/AmazonSSMManagedEC2InstanceDefaultPolicy`, and the ARN of each policy that you add, to the `iam:PolicyARN` condition of its statement that allows `iam:AttachRolePolicy` and `iam:DetachRolePolicy`. The configs attach that policy to the head node and to every queue, and without it IAM refuses the attachment, so creating or updating a cluster with them is refused.

#### Writing to one bucket
No script of this repository writes to S3. To let jobs upload results to one bucket, give each node, the head node and every queue, this `S3Access` under its `Iam`, in a config or in a downloaded copy of a template that you then launch (there it replaces the node's `S3Access`):

```yaml
S3Access:
  - BucketName: <bucket>
    EnableWriteAccess: true
```

ParallelCluster then allows every S3 action on that bucket and its objects, deleting objects and changing the bucket's settings included, so name a bucket that holds only the cluster's results. If the bucket's default encryption is a customer managed AWS KMS key, an upload also needs `kms:GenerateDataKey` and `kms:Decrypt` on that key. For PCS, see [Writing to one bucket](../PCS/README.md#writing-to-one-bucket) on the PCS page.

### Updating a stack launched from an earlier version
A stack launched from an earlier version of these templates gives its nodes `AmazonSSMManagedInstanceCore`, which also lets a job read the account's parameters in Systems Manager Parameter Store. A stack whose head node's `Script` line names this repository's `main` branch or an `s3://` copy of the scripts, and that has not been updated with a template published since 2026-12-10, gives its nodes more as well: every S3 action on every bucket the account can reach and, on the four templates without a directory, the `SecretsManagerReadWrite` policy, which lets a job read, change and delete the account's secrets and create and run CloudFormation change sets on its stacks. Its compute nodes also fetch their boot scripts each time they start, from that branch or that copy. Update the stack with the current template, or replace it, to give its nodes the access described above and the pinned scripts.

The update powers down the compute nodes of every queue at once (the templates and the configs set `QueueUpdateStrategy: TERMINATE`), which stops the jobs running on them, and Slurm can requeue such a job to run again from its start: update when no job runs. The head node and the file systems stay. The new access can take a few minutes to take effect, since a change in IAM takes time to become visible everywhere: if a read is refused right after the update, repeat it a few minutes later before you look for another cause. A full-stack stack's update also follows [Updating an Active Directory stack made from an earlier version](#updating-an-active-directory-stack-made-from-an-earlier-version), whose steps start before the update.

Which applies depends on the head node's `Script` line (under `HeadNode`, `CustomActions`) in the stack's template, which the CloudFormation console shows on the stack's **Template** tab:

- A line that starts with `https://raw.githubusercontent.com/aws-samples/hpc-applications/main/`: update the stack with the current template (**Update**, **Replace existing template**, and the template's Amazon S3 URL, `https://hpc-applications-best-practice.s3.eu-west-1.amazonaws.com/<template file>`, as in the Launch links above). Keep the earlier values of its parameters, set `EarlierStackUpdate` (**Stack launched from an earlier version**, in the form's **Update of an earlier stack** group) to `yes`, and name in the node access parameters the buckets, the secret and the Parameter Store parameter that the jobs need. Keep `EarlierStackUpdate` at `yes` in every later update of that stack. ParallelCluster cannot change the boot script of a head node, which ran it once at launch: it refuses an update that changes the head node's `Script` line, and CloudFormation then rolls the update back. With `yes`, the head node keeps its line, and the update goes through.
- A line that starts with `https://raw.githubusercontent.com/aws-samples/hpc-applications/92def0bac09a2187ade33b5720b5f036046bd77b/`, as in stacks launched since 2026-12-10: update the stack with the current template as above, but leave `EarlierStackUpdate`, where the form has it, at `no`, and name in `NodeReadParameterName` the Parameter Store parameter that the jobs need. The head node keeps its line, and the nodes get `AmazonSSMManagedEC2InstanceDefaultPolicy` in place of `AmazonSSMManagedInstanceCore`. When the template's `Script` is an `!If` that holds this line and the `main` one, the stack's `EarlierStackUpdate`, on its **Parameters** tab, says which one the head node runs: this one with `no`, the `main` one (the case above) with `yes`.
- A line that starts with `s3://`, as in stacks launched before 2026-05-23 and in the Stockholm GPU template's stacks launched before 2026-12-10: launch a new stack from the current template instead, and delete the earlier stack once you have copied what you need from its file systems. A file system that the template created is deleted with its stack.
  A stack launched before 2026-05-23 keeps working until 2027-06-30: launch its new stack before then.

A cluster made with `pcluster` from an earlier config keeps its head node's boot scripts too: `pcluster update-cluster` refuses a change to the head node's `Script` lines, so copy those lines from the earlier config into the new one before you update the cluster with it.

Stacks of the PCS templates are updated in place: see [Updating a stack launched from an earlier version](../PCS/README.md#updating-a-stack-launched-from-an-earlier-version) on the PCS page.

### Updating an Active Directory stack made from an earlier version
[`HPC-ActiveDirectory.yaml`](CloudFormation/HPC-ActiveDirectory.yaml) creates an AWS Managed Microsoft AD directory for a cluster's users, with a domain admin node (`AdDomainAdminNode`), an instance for managing the directory. The full-stack templates, [`us-east-2.x86.full-stack.pc.yaml`](CloudFormation/us-east-2.x86.full-stack.pc.yaml) and [`eu-north-1.x86.full-stack.pc.yaml`](CloudFormation/eu-north-1.x86.full-stack.pc.yaml), nest it. When you update a stack made from an earlier version of these templates:

- Launch and update full-stack stacks with the current full-stack templates: the nested Active Directory template needs `UserPassword`, which earlier copies of them do not pass. When the head node's `Script` line in the stack's template names the `main` branch, set `EarlierStackUpdate` to `yes` (see [Updating a stack launched from an earlier version](#updating-a-stack-launched-from-an-earlier-version)).
- The update asks for `UserPassword`. It gives ReadOnlyUser, the account that ParallelCluster's SSSD binds as, a new password, in the directory and in `ReadOnlyPasswordSecret`, and user000, the directory's ready-made user account, the `UserPassword` password.
- The update leaves the directory's admin password as it is. Change it afterwards in the stack's Region, on the directory whose ID is that of the Active Directory stack's `Directory` resource. In the AWS Directory Service console, under **Active Directory**, choose **Directories** and select that directory. On its **Directory details** page, choose **Actions**, then **Reset user password**, type `Admin` in **Username** and the new password in **New password** and **Confirm password**, and choose **Reset password** ([Resetting an AWS Managed Microsoft AD user password](https://docs.aws.amazon.com/directoryservice/latest/admin-guide/ms_ad_manage_users_groups_reset_password.html)). The AWS CLI does the same with `aws ds reset-user-password --directory-id <directory id> --user-name Admin --new-password '<new password>' --region <region>`, which leaves the new password in the shell's history. Leave the `AdminPassword` parameter unchanged in every update: CloudFormation replaces the directory when that parameter changes. `AdminPasswordSecret`, set from that parameter, then keeps the earlier password, so when a later update replaces the domain admin node, the new node cannot join the domain by itself (see the next point).
- When a newer Amazon Linux 2 image has come out since the stack was made or last updated, the update replaces the stopped domain admin node with a new one, which leaves the directory's users and certificate as they are and is stopped at the end of the update. The new node joins the domain when the admin password in `AdminPasswordSecret` still works. If it cannot, its log (`/var/log/user-data.log`) says so, and the update goes on. Whoever starts the node to manage the directory then joins it first, with `sudo realm join -U Admin <domain>` and the directory's admin password.
- After a failed update, check that the domain admin node is stopped, and stop it if it is running.
- A running cluster keeps ReadOnlyUser's earlier password until ParallelCluster's script gives it the new one. Until then, the cluster cannot look users up in the directory.
  1. Stop the cluster's compute fleet: `pcluster update-compute-fleet --cluster-name <cluster> --status STOP_REQUESTED`. A full-stack stack's cluster is `pc-<stack name>`.
  2. Update the stack.
  3. On the head node, run `sudo /opt/parallelcluster/scripts/directory_service/update_directory_service_password.sh`, whether the update succeeded or not: a failed update can leave ReadOnlyUser and the secret on the new password, and the script changes nothing when the cluster already has the secret's password. If the update failed, run it again once its cause is fixed, and the script after it.
  4. Start the compute fleet: `pcluster update-compute-fleet --cluster-name <cluster> --status START_REQUESTED`.
- After the update, `DomainCertificateSecretReadPolicy`, which the full-stack templates attach to the head node and to every compute queue, lets the nodes read the domain certificate only. A cluster whose head node has an instance role or an instance profile of its own (`HeadNode/Iam/InstanceRole` or `HeadNode/Iam/InstanceProfile`) gets no permission from ParallelCluster to read `ReadOnlyPasswordSecret`: give that role `secretsmanager:GetSecretValue` on it.

### Passwords in the Active Directory stack's directory
AWS Managed Microsoft AD's default password policy gives passwords a maximum age of 42 days, the admin password included ([Understanding AWS Managed Microsoft AD password policies](https://docs.aws.amazon.com/directoryservice/latest/admin-guide/ms_ad_password_policies.html)). In a stack launched from the current [`HPC-ActiveDirectory.yaml`](CloudFormation/HPC-ActiveDirectory.yaml), or from a full-stack template that nests it, ReadOnlyUser's password does not expire: when the first domain admin node creates ReadOnlyUser, the account that ParallelCluster's SSSD binds as when it looks users up, it also sets its password not to expire. The passwords of user000 and `Admin` keep the policy's maximum age. Reset one with `aws ds reset-user-password`, as [How to reset a user password and expired passwords](https://docs.aws.amazon.com/parallelcluster/latest/ug/troubleshooting-v3-multi-user.html#troubleshooting-v3-multi-user-reset-passwd) shows, or in the AWS Directory Service console, as [Updating an Active Directory stack made from an earlier version](#updating-an-active-directory-stack-made-from-an-earlier-version) shows for `Admin`.

The template sets ReadOnlyUser's password not to expire only when its first domain admin node creates ReadOnlyUser. In a stack launched from an earlier version of the template, ReadOnlyUser's password keeps the maximum age, counted from when the password was last set, and once it has expired the cluster can no longer look users up in the directory. Before then, give ReadOnlyUser a new password, in the directory and in `ReadOnlyPasswordSecret`, the secret that the cluster's `DirectoryService`/`PasswordSecretArn` names, and do it again within 42 days of each reset, since a reset starts the maximum age again:

1. Stop the cluster's compute fleet: `pcluster update-compute-fleet --cluster-name <cluster> --status STOP_REQUESTED`. A full-stack stack's cluster is `pc-<stack name>`.
2. Reset ReadOnlyUser's password: in the AWS Directory Service console, as for `Admin`, with `ReadOnlyUser` in **Username**, or with `aws ds reset-user-password --directory-id <directory id> --user-name ReadOnlyUser --new-password '<new password>' --region <region>`.
3. Put the same password in `ReadOnlyPasswordSecret`: in the AWS Secrets Manager console, on the secret's page, choose **Retrieve secret value** in the **Secret value** section, then **Edit**, or run `aws secretsmanager put-secret-value --secret-id <secret ARN> --secret-string '<new password>' --region <region>`. The two `aws` commands leave the new password in the shell's history.
4. On the head node, run `sudo /opt/parallelcluster/scripts/directory_service/update_directory_service_password.sh`.
5. Start the compute fleet: `pcluster update-compute-fleet --cluster-name <cluster> --status START_REQUESTED`.
