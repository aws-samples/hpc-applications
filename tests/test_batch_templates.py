"""The AWS Batch templates under Batch/CloudFormation: what Batch/README.md says they do.

us-east-2.batch.yaml and eu-north-1.batch.yaml, the templates of the Launch buttons, are one file, kept byte for byte
equal, as the two PCS templates are. Its job role, which the jobs run with, gives only what four optional
parameters name: NodeReadBucket1 and NodeReadBucket2 (s3:Get* and s3:List* on a bucket and its objects),
NodeReadSecretArn (secretsmanager:GetSecretValue on one secret) and NodeReadParameterName (ssm:GetParameter on one
parameter). They default to empty, which gives nothing, and take the values the PCS templates' parameters of the same
names take. The role has no S3 write and no action that changes a stack. AWS Batch jobs run in host network mode,
so a job can use the instances' role, as a Slurm job can use the node role of the PCS templates; that role has no
AWS managed policy, and each of its actions acts only on the stack's own ECS clusters, the ECR repositories whose
names start with ImageRepositoryPrefix and the stack's log group, but the two that take no resource. The launch
template of the compute environments requires IMDSv2 and sets the metadata hop limit to 1. batch-queue.yaml reads
only outputs that the environment template exports, the launch template version among them, so that every compute
environment uses the same version and none the template's $Default. Every compute environment sets ReplaceComputeEnvironment
false, so a stack update updates it in place, and both role names keep the Region. create-batch-image.yaml builds only a full
commit ID, checked out detached and checked, or one S3 object version checked against its sha256. It sits beside
the environment templates, and the upload workflow publishes Batch/CloudFormation to the template bucket, from which
every template the Batch templates nest comes.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_batch_templates.py -q
"""
from __future__ import annotations

import re

import pytest

import cfn_template as cfn

BATCH = cfn.REPO / "Batch" / "CloudFormation"
ENVIRONMENTS = sorted(BATCH.glob("*.batch.yaml"))
QUEUE = BATCH / "batch-queue.yaml"
PCS_TEMPLATE = cfn.REPO / "PCS" / "CloudFormation" / "us-east-2.x86.pcs.yaml"
WORKFLOW = cfn.REPO / ".github" / "workflows" / "main.yml"
BUCKET = "https://hpc-applications-best-practice.s3.eu-west-1.amazonaws.com/"
UPLOADED = [cfn.REPO / "ParallelCluster" / "CloudFormation", cfn.REPO / "PCS" / "CloudFormation", BATCH]
NO_VALUE = {"Ref": "AWS::NoValue"}

# Each parameter, the condition that gates its statement, and the actions the statement may give
PARAMETERS = {
    "NodeReadBucket1": ("HasNodeReadBucket1", {"s3:Get*", "s3:List*"}),
    "NodeReadBucket2": ("HasNodeReadBucket2", {"s3:Get*", "s3:List*"}),
    "NodeReadSecretArn": ("HasNodeReadSecret", {"secretsmanager:GetSecretValue"}),
    "NodeReadParameterName": ("HasNodeReadParameter", {"ssm:GetParameter"}),
}


def environment() -> dict:
    return cfn.load(ENVIRONMENTS[0])


def job_statements(template: dict) -> list:
    """The statements of the job role's policies, each as written (an Fn::If of its condition)."""
    policies = template["Resources"]["BatchJobRole"]["Properties"]["Policies"]
    condition, documents, otherwise = policies["Fn::If"]
    assert condition == "HasJobAccess" and otherwise == NO_VALUE
    return [s for document in documents for s in document["PolicyDocument"]["Statement"]]


def test_the_two_environment_templates_are_one_file():
    assert [p.name for p in ENVIRONMENTS] == ["eu-north-1.batch.yaml", "us-east-2.batch.yaml"]
    assert ENVIRONMENTS[0].read_bytes() == ENVIRONMENTS[1].read_bytes()


@pytest.mark.parametrize("name", PARAMETERS)
def test_the_job_access_parameters_are_optional_and_take_what_the_pcs_ones_take(name):
    parameter = environment()["Parameters"][name]
    pcs = cfn.load(PCS_TEMPLATE)["Parameters"][name]
    assert parameter["Default"] == ""
    assert (parameter["Type"], parameter["AllowedPattern"]) == (pcs["Type"], pcs["AllowedPattern"])
    condition = environment()["Conditions"][PARAMETERS[name][0]]
    assert condition == {"Fn::Not": [{"Fn::Equals": [{"Ref": name}, ""]}]}


def test_the_job_role_gives_only_what_the_parameters_name():
    template = environment()
    gated = {}
    for statement in job_statements(template):
        condition, granted, otherwise = statement["Fn::If"]
        assert otherwise == NO_VALUE
        gated[condition] = granted
    assert set(gated) == {condition for condition, _ in PARAMETERS.values()}
    for name, (condition, actions) in PARAMETERS.items():
        granted = gated[condition]
        assert granted["Effect"] == "Allow"
        assert set(cfn_list(granted["Action"])) == actions
        assert cfn.refs(granted["Resource"]) == {name}
    access = template["Conditions"]["HasJobAccess"]["Fn::Or"]
    assert {c["Fn::Condition"] if "Fn::Condition" in c else c["Condition"] for c in access} == set(gated)
    role = template["Resources"]["BatchJobRole"]["Properties"]
    assert "ManagedPolicyArns" not in role


def test_the_job_role_has_no_s3_write_and_no_stack_change():
    actions = [a for s in job_statements(environment()) for a in cfn_list(s["Fn::If"][1]["Action"])]
    assert actions and all(a.split(":", 1)[0] in {"s3", "secretsmanager", "ssm"} for a in actions)
    assert all(a.split(":", 1)[1].startswith(("Get", "List")) for a in actions)


def instance_statements(template: dict) -> list:
    role = template["Resources"]["BatchInstanceRole"]["Properties"]
    return [s for policy in role["Policies"] for s in policy["PolicyDocument"]["Statement"]]


def test_the_instance_role_has_no_managed_policy():
    role = environment()["Resources"]["BatchInstanceRole"]["Properties"]
    assert "ManagedPolicyArns" not in role
    assert role["Policies"]


def test_the_instance_role_gives_only_the_listed_actions_on_the_stacks_own_resources():
    """Each action of the instance role, and what it may act on: only the two that take no resource are on '*'."""
    cluster = "arn:${AWS::Partition}:ecs:${AWS::Region}:${AWS::AccountId}:"
    clusters = [cluster + "cluster/AWSBatch-${AWS::StackName}-*", cluster + "cluster/${AWS::StackName}-*_Batch_*"]
    instances = [cluster + "container-instance/AWSBatch-${AWS::StackName}-*/*",
                 cluster + "container-instance/${AWS::StackName}-*_Batch_*/*"]
    repositories = ["arn:${AWS::Partition}:ecr:${AWS::Region}:${AWS::AccountId}:repository/${ImageRepositoryPrefix}*"]
    expected = {
        "ecs:DiscoverPollEndpoint": ["*"],
        "ecr:GetAuthorizationToken": ["*"],
        "ecs:RegisterContainerInstance": clusters,
        "ecs:SubmitAttachmentStateChanges": clusters,
        "ecs:SubmitContainerStateChange": clusters,
        "ecs:SubmitTaskStateChange": clusters,
        "ecs:Poll": instances,
        "ecs:StartTelemetrySession": instances,
        "ecr:BatchCheckLayerAvailability": repositories,
        "ecr:BatchGetImage": repositories,
        "ecr:GetDownloadUrlForLayer": repositories,
        "logs:CreateLogStream": [{"Fn::GetAtt": ["JobLogGroup", "Arn"]}],
        "logs:PutLogEvents": [{"Fn::GetAtt": ["JobLogGroup", "Arn"]}],
    }
    granted = {}
    for statement in instance_statements(environment()):
        assert statement["Effect"] == "Allow" and set(statement) == {"Effect", "Action", "Resource"}
        resources = [r["Fn::Sub"] if isinstance(r, dict) and "Fn::Sub" in r else r
                     for r in cfn_list(statement["Resource"])]
        for action in cfn_list(statement["Action"]):
            assert action not in granted, action
            granted[action] = resources
    assert granted == expected


def test_the_ecs_cluster_patterns_cover_every_compute_environment():
    """AWS Batch names a compute environment's ECS cluster after it, so every compute environment of the stack and
    of batch-queue.yaml is named <stack>-<instance type>."""
    names = [r["Properties"]["ComputeEnvironmentName"]
             for r in cfn.resources(environment(), "AWS::Batch::ComputeEnvironment").values()]
    assert len(names) == 6
    assert all(n["Fn::Sub"].startswith("${AWS::StackName}-") for n in names)
    queue = cfn.resources(cfn.load(QUEUE), "AWS::Batch::ComputeEnvironment")["ComputeEnvironment"]
    separator, parts = queue["Properties"]["ComputeEnvironmentName"]["Fn::Join"]
    assert separator == "-" and parts[0] == {"Ref": "EnvironmentStack"} and len(parts) == 2


def test_the_default_image_prefix_covers_the_repository_of_the_image_readme():
    parameter = environment()["Parameters"]["ImageRepositoryPrefix"]
    assert parameter["Default"] == "hpc-applications/"
    pattern = re.compile(parameter["AllowedPattern"])
    assert pattern.fullmatch(parameter["Default"]) and pattern.fullmatch("hpc-applications/quantlib")
    assert not any(pattern.fullmatch(p) for p in ["", "*", "hpc-applications/*", "/", "a//b"])
    readme = (cfn.REPO / "Batch" / "image" / "README.md").read_text()
    assert "RepositoryName=hpc-applications/<application>" in readme


def test_every_compute_environment_uses_the_launch_template_version_of_the_built_in_ones():
    """batch-queue.yaml imports the version, so a custom queue never falls back to the template's $Default."""
    template = environment()
    latest = {"Fn::GetAtt": ["BatchLaunchTemplate", "LatestVersionNumber"]}
    for name, ce in cfn.resources(template, "AWS::Batch::ComputeEnvironment").items():
        assert ce["Properties"]["ComputeResources"]["LaunchTemplate"]["Version"] == latest, name
    output = template["Outputs"]["LaunchTemplateVersion"]
    assert output["Value"] == latest
    assert output["Export"]["Name"] == {"Fn::Sub": "${AWS::StackName}-LaunchTemplateVersion"}
    queue = cfn.resources(cfn.load(QUEUE), "AWS::Batch::ComputeEnvironment")["ComputeEnvironment"]
    launch_template = queue["Properties"]["ComputeResources"]["LaunchTemplate"]
    assert launch_template["Version"] == {"Fn::ImportValue": {"Fn::Sub": "${EnvironmentStack}-LaunchTemplateVersion"}}


def test_the_image_build_takes_only_a_full_commit_or_one_checked_archive_version():
    template = cfn.load(BATCH / "create-batch-image.yaml")
    assert "SourceVersion" not in template["Parameters"]
    commit = template["Parameters"]["SourceCommit"]
    assert "Default" not in commit
    pattern = re.compile(commit["AllowedPattern"])
    assert pattern.fullmatch("554365c04125864475501f4d1c79cd3a8a74b713")
    assert not any(pattern.fullmatch(v) for v in ["main", "554365c", "v1.0", "554365C04125864475501F4D1C79CD3A8A74B713"])
    projects = cfn.resources(template, "AWS::CodeBuild::Project").values()
    specs = {p["Properties"]["Source"]["BuildSpec"] for p in projects}
    assert len(specs) == 1
    spec = specs.pop()
    assert 'git fetch -q --depth 1 "$SOURCE_REPOSITORY" "$SOURCE_COMMIT"' in spec
    assert "checkout -q --detach FETCH_HEAD" in spec
    assert '[ "$(git rev-parse HEAD)" = "$SOURCE_COMMIT" ] || die' in spec
    assert spec.index('--version-id "$SOURCE_S3_VERSION_ID"') < spec.index("sha256sum -c -") < spec.index("tar xzf")
    assert "git clone" not in spec and "s3 cp" not in spec
    for project in projects:
        variables = {v["Name"]: v["Value"] for v in project["Properties"]["Environment"]["EnvironmentVariables"]}
        assert variables["SOURCE_COMMIT"] == {"Ref": "SourceCommit"}
        assert {"SOURCE_S3_URI", "SOURCE_S3_VERSION_ID", "SOURCE_SHA256"} <= set(variables)
    statements = template["Resources"]["BuildRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    s3 = [a for s in statements if "Fn::If" in s for a in cfn_list(s["Fn::If"][1]["Action"])]
    assert s3 == ["s3:GetObjectVersion"]
    readme = (cfn.REPO / "Batch" / "image" / "README.md").read_text()
    assert "QuantLib" not in readme and "SourceCommit=$(git rev-parse" in readme


def test_every_compute_environment_is_updated_in_place():
    """A named compute environment cannot be replaced by a stack update, so none may need replacing."""
    found = 0
    for path in sorted(BATCH.glob("*.yaml")):
        for name, ce in cfn.resources(cfn.load(path), "AWS::Batch::ComputeEnvironment").items():
            assert ce["Properties"].get("ReplaceComputeEnvironment") is False, f"{path.name}: {name}"
            found += 1
    assert found == 6 * len(ENVIRONMENTS) + 1


def test_the_role_names_keep_the_region():
    """IAM role names are global: with the Region in them, one stack name serves both Regions."""
    for role in ("BatchInstanceRole", "BatchJobRole"):
        name = environment()["Resources"][role]["Properties"]["RoleName"]["Fn::Sub"]
        assert name.endswith("-${AWS::StackName}-${AWS::Region}"), role


def test_the_launch_template_requires_imdsv2_and_sets_hop_limit_1():
    data = environment()["Resources"]["BatchLaunchTemplate"]["Properties"]["LaunchTemplateData"]
    options = data["MetadataOptions"]
    assert options["HttpTokens"] == "required"
    assert options["HttpPutResponseHopLimit"] == 1


def test_the_queue_template_reads_only_what_the_environment_exports():
    exports = {o["Export"]["Name"]["Fn::Sub"] for o in environment()["Outputs"].values() if "Export" in o}
    assert all(e.startswith("${AWS::StackName}-") for e in exports)
    exported = {e[len("${AWS::StackName}-"):] for e in exports}
    imports = [v["Fn::Sub"] for v in values_of(cfn.load(QUEUE), "Fn::ImportValue")]
    assert imports and all(i.startswith("${EnvironmentStack}-") for i in imports)
    assert {i[len("${EnvironmentStack}-"):] for i in imports} <= exported


def test_the_image_template_sits_beside_the_environment_templates():
    assert (BATCH / "create-batch-image.yaml").is_file()
    assert sorted(p.name for p in BATCH.glob("*.yaml")) == [
        "batch-queue.yaml", "create-batch-image.yaml", "eu-north-1.batch.yaml", "us-east-2.batch.yaml"]


def test_the_workflow_uploads_the_batch_templates_and_every_nested_one():
    assert WORKFLOW.read_text().count("SOURCE_DIR: 'Batch/CloudFormation'") == 1
    nested = [stack["Properties"]["TemplateURL"] for path in sorted(BATCH.glob("*.yaml"))
              for stack in cfn.resources(cfn.load(path), "AWS::CloudFormation::Stack").values()]
    assert nested
    for url in nested:
        assert url.startswith(BUCKET)
        assert any((directory / url[len(BUCKET):]).is_file() for directory in UPLOADED), url


def cfn_list(value) -> list:
    return value if isinstance(value, list) else [value]


def values_of(document, key: str):
    """Every value of `key` in `document`, at any depth."""
    if isinstance(document, dict):
        for k, v in document.items():
            if k == key:
                yield v
            yield from values_of(v, key)
    elif isinstance(document, list):
        for v in document:
            yield from values_of(v, key)
