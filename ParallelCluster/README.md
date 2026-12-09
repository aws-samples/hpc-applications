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

### Updating an Active Directory stack made from an earlier version
[`HPC-ActiveDirectory.yaml`](CloudFormation/HPC-ActiveDirectory.yaml) creates an AWS Managed Microsoft AD directory for a cluster's users, with a domain admin node (`AdDomainAdminNode`), an instance for managing the directory. The full-stack templates, [`us-east-2.x86.full-stack.pc.yaml`](CloudFormation/us-east-2.x86.full-stack.pc.yaml) and [`eu-north-1.x86.full-stack.pc.yaml`](CloudFormation/eu-north-1.x86.full-stack.pc.yaml), nest it. When you update a stack made from an earlier version of these templates:

- Launch and update full-stack stacks with the current full-stack templates: the nested Active Directory template needs `UserPassword`, which earlier copies of them do not pass.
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
