# Contributing Guidelines

Thank you for your interest in contributing to our project. Whether it's a bug report, new feature, correction, or additional
documentation, we greatly value feedback and contributions from our community.

Please read through this document before submitting any issues or pull requests to ensure we have all the necessary
information to effectively respond to your bug report or contribution.


## Reporting Bugs/Feature Requests

We welcome you to use the GitHub issue tracker to report bugs or suggest features.

When filing an issue, please check existing open, or recently closed, issues to make sure somebody else hasn't already
reported the issue. Please try to include as much information as you can. Details like these are incredibly useful:

* A reproducible test case or series of steps
* The version of our code being used
* Any modifications you've made relevant to the bug
* Anything unusual about your environment or deployment


## Contributing via Pull Requests
Contributions via pull requests are much appreciated. Before sending us a pull request, please ensure that:

1. You are working against the latest source on the *main* branch.
2. You check existing open, and recently merged, pull requests to make sure someone else hasn't addressed the problem already.
3. You open an issue to discuss any significant work - we would hate for your time to be wasted.

To send us a pull request, please:

1. Fork the repository.
2. Modify the source; please focus on the specific change you are contributing. If you also reformat all the code, it will be hard for us to focus on your change.
3. Ensure local tests pass.
4. Commit to your fork using clear commit messages.
5. Send us a pull request, answering any default questions in the pull request interface.
6. Pay attention to any automated CI failures reported in the pull request, and stay involved in the conversation.

GitHub provides additional document on [forking a repository](https://help.github.com/articles/fork-a-repo/) and
[creating a pull request](https://help.github.com/articles/creating-a-pull-request/).


## Changing a boot script
The ParallelCluster templates under [ParallelCluster/CloudFormation](ParallelCluster/CloudFormation) and the configs
under [ParallelCluster/config](ParallelCluster/config) run the boot scripts of
[ParallelCluster/post-install](ParallelCluster/post-install) as this repository held them at one commit. Each `Script`
line names that commit's full SHA:
`https://raw.githubusercontent.com/aws-samples/hpc-applications/<commit>/ParallelCluster/post-install/<file>`. So a pull
request that changes a boot script holds two commits:

1. The change to the script.
2. Every `Script` line moved to the full SHA of the first commit. On the five templates that take `EarlierStackUpdate`,
   the head node's line has two values: the `main` URL for `yes`, which stacks launched from earlier versions of the
   templates still name and which stays as it is, and the pinned URL. Keep the head node's earlier pinned URL
   selectable too: every stack launched from the earlier templates names it, and ParallelCluster refuses a stack
   update that changes a head node's `Script` line, so CloudFormation would roll back every update of those stacks.
   For example, give `EarlierStackUpdate` a further value that keeps the earlier commit's line on those five
   templates, and give the GPU template the same switch, since its head node's line is pinned too. The same pull
   request also says which value fits which head node's line, in
   [Updating a stack launched from an earlier version](ParallelCluster/README.md#updating-a-stack-launched-from-an-earlier-version)
   on the ParallelCluster page, and adapts `tests/test_boot_script_pins.py`.

We merge such a pull request with a merge commit, never a squash or a rebase, so that the commit the lines name stays
in the history of `main`. If you rebase the branch before the merge, its first commit gets a new SHA: move the lines
again. `python -m pytest tests/test_boot_script_pins.py` checks this in a clone with the repository's history (outside
a git checkout, its two history tests are skipped): every pinned line names the same commit, that commit is in the
branch's history, and it holds every script the lines name as the branch does.


## Contributing benchmark results
Benchmark results are contributions too. Twelve applications in this repository ship a recorder, and their benchmark
launch scripts save each successful run as a small JSON record. See [apps/BENCHMARK-RECORDERS.md](apps/BENCHMARK-RECORDERS.md)
for how to tag your runs and share them with the AI-Powered HPC dataset, which trains a model that predicts HPC
performance on AWS. To share a run, open a
[Benchmark results issue](https://github.com/aws-samples/hpc-applications/issues/new?template=benchmark-results.yml),
one per run, and attach the JSON record. The issue is public, and so are the JSON and its file's name: share only
public benchmark cases (or rename a confidential one in both first), and no licence server, licence key or customer name.
If you attach or paste something you should not have, the contribution workflow in
[apps/BENCHMARK-RECORDERS.md](apps/BENCHMARK-RECORDERS.md#contribution-workflow) says what to do.


## Finding contributions to work on
Looking at the existing issues is a great way to find something to contribute on. As our projects, by default, use the default GitHub issue labels (enhancement/bug/duplicate/help wanted/invalid/question/wontfix), looking at any 'help wanted' issues is a great place to start.


## Code of Conduct
This project has adopted the [Amazon Open Source Code of Conduct](https://aws.github.io/code-of-conduct).
For more information see the [Code of Conduct FAQ](https://aws.github.io/code-of-conduct-faq) or contact
opensource-codeofconduct@amazon.com with any additional questions or comments.


## Security issue notifications
If you discover a potential security issue in this project we ask that you notify AWS/Amazon Security via our [vulnerability reporting page](http://aws.amazon.com/security/vulnerability-reporting/). Please do **not** create a public github issue.


## Licensing

See the [LICENSE](LICENSE) file for our project's licensing. We will ask you to confirm the licensing of your contribution.
