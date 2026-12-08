# Abaqus

[Abaqus](https://www.3ds.com/products-services/simulia/products/abaqus/) is a software suite for finite element analysis and computer-aided engineering developed by [Dassault System](https://www.3ds.com/) (DS).

Abaqus is part of the [Simulia](https://www.3ds.com/products-services/simulia/) product suite. It consists of various core software products aimed at accelerating the process of evaluating the performance, reliability, and safety of materials and products before committing to physical prototypes.

This repository focuses on 2 specific software:

 * Abaqus/Standard (or Implicit), a general-purpose finite-element analyzer that employs an implicit integration scheme (traditional).
 * Abaqus/Explicit, a special-purpose finite-element analyzer that employs an explicit integration scheme to solve highly nonlinear systems with many complex contacts under transient loads.

# Versions

In this repository we will provide best practices for the following Abaqus versions 2021 (and newer)


# Installation

The Abaqus installer only supports a few selected types of Linux operating systems. [ `RHEL` `CentOS` and `SUSE`] <br>
Abaqus is typically distributed as `tar` files.<br>
For example Abaqus 2021 is comprised of 5 tar files named like `2021.AM_SIM_Abaqus_Extend.AllOS.1-5.tar ... 2021.AM_SIM_Abaqus_Extend.AllOS.5-5.tar` .<br>
Uncompress them with `tar xvf 2021.AM_SIM_Abaqus_Extend.AllOS.1-5.tar ... 2021.AM_SIM_Abaqus_Extend.AllOS.5-5.tar` .<br>
In order to install Abaqus go into `AM_SIM_Abaqus_Extend.AllOS/1`; The Abaqus installation process is interactive and can be done via terminal by running `./StartTUI.sh` or via graphical interface `./StartGUI.sh`
<br><br>
The Installer will ask you to choose the installation directory and will suggest `/usr/SIMULIA/EstProducts/<Abaqus_version>`, please change that to you shared Filesystem ([Amazon FSx for Lustre](https://aws.amazon.com/fsx/lustre/)), like `/fsx/SIMULIA/EstProducts/<Abaqus_version>`
<br>
Same for the `CAE commands directory path`, please change the suggested dir `/var/DassaultSystemes/SIMULIA/Commands` to `/fsx/DassaultSystemes/SIMULIA/Commands`
<br>
and for the `SIMULIA Established Products` please change `/var/DassaultSystemes/SIMULIA/CAE/plugins/<Abaqus_version>` to `/fsx/DassaultSystemes/SIMULIA/CAE/plugins/<Abaqus_version>`
<br><br>
Even if it works, at the moment [Amazon Linux 2](https://aws.amazon.com/amazon-linux-2/) (AL2) is not one of the supported Operating Systems. 
<br> If you are planning to install Abaqus on AL2 (or in general on an un-supported operating system) you need to work around the installer.

```bash
export DSY_Force_OS=linux_a64
export DSYAuthOS_`lsb_release --short --id | sed 's/ //g'`=1

..
...
#then

./StartTUI.sh 

```

**_NOTE:_**  For the full Abaqus installation guide, please refer to the official documentation.

#  Key settings & tips (performance related ones) :

  * Abaqus is a memory and (for Standard/Implicit simulations) IO bound code. So the best instance types are the ones with high memory per-core ratio (8:1 or 16:1). This would allow `in-core` simulations.
  * Abaqus Standard/Implicit can also benefit from fast IO, see below how to use the local NVMe disk (when available) of some AWS EC2 instances for the Abaqus scratch.
    * For Abaqus Standard/Implicit simulations, choose an instance type with both a high memory per-core ratio and local NVMe disks, such as [Hpc6id](https://aws.amazon.com/ec2/instance-types/hpc6i) (16 GiB of memory per core).
    * For Abaqus Explicit simulations, [Hpc7a](https://aws.amazon.com/ec2/instance-types/hpc7a) was the fastest of the AMD-based instance types in the charts below.
  

Abaqus key settings are stored and managed in the Abaqus configuration file **abaqus_v6.env** file. 

This file needs to be stored in the job execution directory. 
Below you can find an **abaqus_v6.env** file example:

```bash
license_server_type=DSLS
dsls_license_config="/fsx/DassaultSystemes/Licenses/DSLicSrv.txt"
mp_rsh_command='ssh -n -l %U %H %C'
mp_host_list=[['compute-od-1-dy-hpc6id-32xlarge-2',64],['compute-od-1-dy-hpc6id-32xlarge-3',64]]
mp_host_split=4
mp_mpi_implementation = IMPI
verbose=0
cpus=128
mp_mpirun_path = {IMPI: "/opt/intel/mpi/2021.6.0/bin/mpirun"}
mp_mpirun_options='-bootstrap ssh'
scratch="/scratch"
mp_mode = MPI
standard_parallel = ALL
```

The most important parameters are:
  * `mp_host_list` This variable defines the host (and the amount of available core per host) to be used for the simulation.
  * `cpus` This variable defines the total number of core being used. It might be different from the total amount of cores available from `mp_host_list`
  * `mp_mpi_implementation` This variable defines the MPI library being used
  * `mp_mpirun_path` while this one contains the path of a custom MPI library.
  * `mp_mpirun_options` This variable contains the MPI parameters to pass to the MPI executable.
  * `mp_host_split` Should be set to an integer equal to the desired number of MPI processes to run on each node.
  * `scratch` This variable defines the path of the scratch directory being used in the Implicit simulation only. This is typically set to the local NVME disk or on FSx for Lustre.

The job script, [`Abaqus.sbatch`](Abaqus.sbatch), takes its settings in the job's environment (`MP_HOST_SPLIT=4 sbatch Abaqus.sbatch <input file>`): sbatch passes its environment to the job. With an `--export` list instead (`sbatch --export=ALL,MP_HOST_SPLIT=4 ...`, or any other value but `ALL` or `NIL`, `NONE` included), Slurm loads your login environment on the job's first node with `su - <user>`, which opens and closes a systemd-logind session there. On nodes where systemd-logind removes a user's IPC objects once the user's last session has ended (`RemoveIPC=yes`, its default), your files in `/dev/shm` on that node are removed about 10 seconds later ([logind.conf](https://www.freedesktop.org/software/systemd/man/latest/logind.conf.html), `RemoveIPC=` and `UserStopDelaySec=`), including the shared memory that MPI creates for the ranks on the node. So before Abaqus starts its MPI processes (`mp_mode = MPI`), the script waits while systemd-logind closes such a session (`loginctl show-user <uid> -p State` reads `closing`), at most 30 seconds, and prints how long it waited; with no such session it does not wait.


**_NOTE:_**  For the full Abaqus guide please refer to the official documentation.


# Performance

This section shows the benchmark results of Abaqus 2024 running common datasets for Standard/Implicit and Explicit simulations: `s4e` , `s9` , `e14_DropTest_v0` , and `e13` <br>
For more information about these benchmarks please refer to the Abaqus offical documentation.<br>

**_NOTE:_**  The benchmark results are based on wallclock time normalized.

## s4e

<br><br>
This chart shows the per-core performance of Abaqus 2024 running a Standard/Implicit simulation using the s4e dataset on older and newer generation of AMD-Based AWS EC2 Instances, [Hpc6a](https://aws.amazon.com/ec2/instance-types/hpc6a/) (`hpc6a.48xlarge`) and [Hpc7a](https://aws.amazon.com/ec2/instance-types/hpc7a/) (`hpc7a.48xlarge`).
![Abaqus 2024 X core Performance on AMD-based instances](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/Abaqus/Abaqus-s4e-Hpc7aVsHpc6a.png)
<br><br>
This chart shows the per-core performance of Abaqus 2024 running a Standard/Implicit simulation using the s4e dataset on all the different sizes of the AWS EC2 [Hpc7a](https://aws.amazon.com/ec2/instance-types/hpc7a/) Instances.
![Abaqus 2024 X core Performance on AMD-based instances](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/Abaqus/Abaqus-s4e-Hpc7a.png)
<br><br>
This chart shows the per-core performance of Abaqus 2024 running a Standard/Implicit simulation using the s4e dataset on older and newer generation of Intel-based AWS EC2 Instances, [Hpc6id](https://aws.amazon.com/ec2/instance-types/hpc6i/) (`hpc6id.32xlarge`) and [R7i](https://aws.amazon.com/ec2/instance-types/r7i/) (`r7i.48xlarge`).
![Abaqus 2024 X core Performance on Intel-based instances](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/Abaqus/Abaqus-s4e-Hpc6id.png)

## s9

<br><br>
This chart shows the per-core performance of Abaqus 2024 running a Standard/Implicit simulation using the s9 dataset on older and newer generation of AMD-Based AWS EC2 Instances, [Hpc6a](https://aws.amazon.com/ec2/instance-types/hpc6a/) (`hpc6a.48xlarge`) and [Hpc7a](https://aws.amazon.com/ec2/instance-types/hpc7a/) (`hpc7a.48xlarge`).
![Abaqus 2024 X core Performance on AMD-based instances](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/Abaqus/Abaqus-s9-Hpc6aVsHpc7a.png)
<br><br>
This chart shows the per-core performance of Abaqus 2024 running a Standard/Implicit simulation using the s9 dataset on all the different sizes of the AWS EC2 [Hpc7a](https://aws.amazon.com/ec2/instance-types/hpc7a/) Instances.
![Abaqus 2024 X core Performance on AMD-based instances](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/Abaqus/Abaqus-s9-Hpc7a.png)


## e14_DropTest_v0

<br><br>
This chart shows the per-core performance of Abaqus 2024 running an Explicit simulation using the e14_DropTest_v0 dataset on older and newer generation of AMD-Based AWS EC2 Instances, [Hpc6a](https://aws.amazon.com/ec2/instance-types/hpc6a/) (`hpc6a.48xlarge`) and [Hpc7a](https://aws.amazon.com/ec2/instance-types/hpc7a/) (`hpc7a.48xlarge`).
![Abaqus 2024 X core Performance on AMD-based instances](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/Abaqus/Abaqus-e14_DropTest_v0-1-Hpc6avsHpc7a.png)
<br><br>
This chart shows the per-core performance of Abaqus 2024 running an Explicit simulation using the e14_DropTest_v0 dataset on all the different sizes of the AWS EC2 [Hpc7a](https://aws.amazon.com/ec2/instance-types/hpc7a/) Instances.
![Abaqus 2024 X core Performance on AMD-based instances](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/Abaqus/Abaqus-e14_DropTest_v0-1-Hpc7a.png)


## e13

<br><br>
This chart shows the per-core performance of Abaqus 2024 running an Explicit simulation using the e13 dataset on older and newer generation of AMD-Based AWS EC2 Instances, [Hpc6a](https://aws.amazon.com/ec2/instance-types/hpc6a/) (`hpc6a.48xlarge`) and [Hpc7a](https://aws.amazon.com/ec2/instance-types/hpc7a/) (`hpc7a.48xlarge`).
![Abaqus 2024 X core Performance on AMD-based instances](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/Abaqus/Abaqus-e13-Hpc6aVsHpc7a.png)
<br><br>
This chart shows the per-core performance of Abaqus 2024 running an Explicit simulation using the e13 dataset on all the different sizes of the AWS EC2 [Hpc7a](https://aws.amazon.com/ec2/instance-types/hpc7a/) Instances.
![Abaqus 2024 X core Performance on AMD-based instances](https://github.com/aws-samples/hpc-applications/blob/main/Doc/img/Abaqus/Abaqus-e13-Hpc7a.png)
