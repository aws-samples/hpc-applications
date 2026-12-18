# HPC application best practices on AWS
This repository contains HPC application best practices, specifically designed for, and optimized to run on AWS.<br>
In particular, these best practices take into account the peculiarity of AWS HPC-specific services and EC2 instances, in order to get the best out of them.<br>
This repo is maintained by AWS HPC Solution Architects, who will take care of updating and improving these best practices as AWS services evolve or new settings/tunings are discovered. This is **not intended** to be an AWS supported product or service, though.<br>

**Ran one of these benchmarks?** The launch scripts of twelve of the applications below save each successful run as a small JSON record. [Contribute your results](apps/BENCHMARK-RECORDERS.md) to the shared dataset that trains a model predicting HPC performance on AWS.

## HPC application best practices included (to date):
1. [ANSYS Fluent](https://github.com/aws-samples/hpc-applications/tree/main/apps/Fluent)
2. [Abaqus](https://github.com/aws-samples/hpc-applications/tree/main/apps/Abaqus)
3. [LS-Dyna](https://github.com/aws-samples/hpc-applications/tree/main/apps/LS-Dyna)
4. [Optistruct](https://github.com/aws-samples/hpc-applications/tree/main/apps/Optistruct)
5. [STAR-CCM+](https://github.com/aws-samples/hpc-applications/tree/main/apps/StarCCM)
6. [ANSYS CFX](https://github.com/aws-samples/hpc-applications/tree/main/apps/CFX)
7. [ANSYS Mechanical](https://github.com/aws-samples/hpc-applications/tree/main/apps/AnsysMechanical)
8. [WRF (Weather Research and Forecasting)](https://github.com/aws-samples/hpc-applications/tree/main/apps/WRF)
9. [OpenFOAM](https://github.com/aws-samples/hpc-applications/tree/main/apps/OpenFoam)
10. [OpenRadioss](https://github.com/aws-samples/hpc-applications/tree/main/apps/OpenRadioss)
11. [LAMMPS](https://github.com/aws-samples/hpc-applications/tree/main/apps/LAMMPS)
12. [GROMACS](apps/Gromacs/README.md)
13. [Quantum ESPRESSO](apps/QuantumEspresso/README.md)
14. [SIMULIA PowerFLOW](apps/PowerFlow/README.md)
15. [NAMD](apps/NAMD/README.md)
16. [code_saturne](apps/CodeSaturne/README.md)
17. [QuantLib on AWS Batch](apps/QuantLib/Batch/README.md)

## HPC synthetic benchmarks:
1. [STREAM](https://github.com/aws-samples/hpc-applications/tree/main/apps/Stream) - Memory bandwidth benchmark
2. [OSU Micro-Benchmarks](https://github.com/aws-samples/hpc-applications/tree/main/Utils/OSU-Benchmarks) - MPI latency, bandwidth, and collective performance benchmarks
3. [HPL (High Performance Linpack)](https://github.com/aws-samples/hpc-applications/tree/main/Utils/HPL) - Floating-point compute benchmark (TOP500), optimised for hpc8a with AOCC and AOCL BLIS
4. [GPU Microbenchmarks](https://github.com/aws-samples/hpc-applications/tree/main/Utils/GPU-Benchmarks) - NCCL, NVSHMEM, and OSU MPI benchmarks for GPU clusters (p5/p5en) using the NVIDIA HPC Benchmarks container over EFA
5. [IOR](https://github.com/aws-samples/hpc-applications/tree/main/Utils/IOR) - Parallel filesystem / storage I/O benchmark (aggregate throughput and metadata), with Amazon FSx for Lustre tuning

## HPC tuning and configuration guides:
1. [Flexible Cores Configuration](https://github.com/aws-samples/hpc-applications/tree/main/Utils/flexible-cores) - Examples for configuring flexible core counts on Hpc7a and Hpc8a instances using Intel MPI and OpenMPI, including explicit core pinning strategies
2. [Test EFA](https://github.com/aws-samples/hpc-applications/tree/main/Utils/test-efa) - Scripts and instructions to verify that Elastic Fabric Adapter (EFA) is functioning correctly on your cluster

### Request a HPC application best practice

We're starting with the most common HPC applications, specifically in the CAE market.  <br>
We're also updating the list of included HPC application best practice regularly, based on your feedback.<br>
So, feel free to request a new HPC application best practice from the [ISSUES](https://github.com/aws-samples/hpc-applications/issues) .<br>
We will do our best to satisfy your requests.<br>

## Get Started 

### On existing Clusters

If you already have a cluster up&running and you want to try these best practices, you can `git clone` this repository:
```
git clone https://github.com/aws-samples/hpc-applications.git
```
Then, (if needed) customize the example launch script for the application you want to try and run it. 

### Build a new HPC Cluster (1-Click deployment)

You can build a new HPC cluster with just 1-Click using either:
 * [AWS ParallelCluster](ParallelCluster/README.md) - Open source cluster management tool
 * [AWS Parallel Computing Service (PCS)](PCS/README.md) - Managed HPC cluster service

### Run container jobs with AWS Batch (1-Click deployment)

For jobs that each run on one instance (parameter sweeps, Monte Carlo tasks, single-node benchmarks), you can create
job queues that start instances only while jobs wait, with:
 * [AWS Batch](Batch/README.md) - Managed batch job service; jobs run from container images, not sbatch scripts


## HPC application Benchmarks
In addition to application best practices, this repo will include some HPC application benchmarks. For all the included applications, we've run some benchmarks using public datasets. We'll publish our data and some charts to show the performance and scalability you should be aiming to achieve.

### Contribute your own benchmark results
Twelve applications (all but Abaqus, Quantum ESPRESSO, SIMULIA PowerFLOW, code_saturne and QuantLib) ship a small, self-contained recorder at `apps/<App>/dynamodb/record-benchmark.sh`, and their benchmark launch scripts call it after every successful run. It captures one benchmark run into a shared **AI-Powered HPC** dataset used to train a model that predicts HPC performance on AWS. If you run these best practices on your own cluster, you can contribute your results to help improve those predictions. The recorders are self-contained and safe by default (they always write a local JSON record and only write to the database when you have access). See **[apps/BENCHMARK-RECORDERS.md](apps/BENCHMARK-RECORDERS.md)** for usage, parameters, the contribution workflow, and how to add the recorder to your `.sbatch`.

## AWS HPC products and services being used
 * [AWS ParallelCluster](https://aws.amazon.com/hpc/parallelcluster/) and its [Documentation](https://docs.aws.amazon.com/parallelcluster/latest/ug/what-is-aws-parallelcluster.html)
 * [AWS Parallel Computing Service (PCS)](https://aws.amazon.com/pcs/) and its [Documentation](https://docs.aws.amazon.com/pcs/latest/userguide/what-is-service.html)
 * [AWS Batch](https://aws.amazon.com/batch/) and its [Documentation](https://docs.aws.amazon.com/batch/latest/userguide/what-is-batch.html)
 * [AWS CodeBuild](https://aws.amazon.com/codebuild/) and its [Documentation](https://docs.aws.amazon.com/codebuild/latest/userguide/welcome.html)
 * [Elastic Fabric Adapter](https://aws.amazon.com/hpc/efa/) (EFA) and its [Documentation](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/efa.html)
 * [Amazon FSx for Lustre](https://aws.amazon.com/fsx/lustre/) and its [Documentation](https://docs.aws.amazon.com/fsx/latest/LustreGuide/what-is.html)
 * [Amazon EFS](https://aws.amazon.com/efs/) and its [Documentation](https://docs.aws.amazon.com/efs/latest/ug/whatisefs.html)
 * [EC2 Image Builder](https://aws.amazon.com/image-builder/) and its [Documentation](https://docs.aws.amazon.com/imagebuilder/latest/userguide/what-is-image-builder.html)
 * AWS EC2 [Hpc8a](https://aws.amazon.com/ec2/instance-types/hpc8a/) Instances
 * AWS EC2 [Hpc7a](https://aws.amazon.com/ec2/instance-types/hpc7a/) Instances
 * AWS EC2 [Hpc6a](https://aws.amazon.com/ec2/instance-types/hpc6a/) Instances
 * AWS EC2 [Hpc6id](https://aws.amazon.com/ec2/instance-types/hpc6i/) Instances
 * AWS EC2 [Hpc7g](https://aws.amazon.com/ec2/instance-types/hpc7g/) Instances

## Security

See [CONTRIBUTING](CONTRIBUTING.md#security-issue-notifications) for more information.

## License

This library is licensed under the MIT-0 License. [See the LICENSE file](LICENSE).