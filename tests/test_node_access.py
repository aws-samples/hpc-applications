"""What the nodes of a cluster made from the repository's templates and configs may reach in the launching account.

A job runs on the cluster's nodes with their AWS permissions. The six ParallelCluster templates under
ParallelCluster/CloudFormation give the head node and every queue AmazonSSMManagedEC2InstanceDefaultPolicy (what
Systems Manager needs to manage a node, Session Manager and Run Command included, and no ssm:GetParameter) and only what
four optional parameters name: NodeReadBucket1 and NodeReadBucket2, S3 buckets the nodes may read (a read-only S3Access
entry each), NodeReadSecretArn, one Secrets Manager secret they may read (NodeReadSecretPolicy,
secretsmanager:GetSecretValue on that secret), and NodeReadParameterName, one Parameter Store parameter they may read
(NodeReadParameterPolicy, ssm:GetParameter on that parameter). Left empty, a parameter gives nothing, and its pattern
refuses a wildcard, a prefix or an ARN in place of a bucket name, anything but one full secret ARN, and anything but one
full parameter name. The two full-stack templates also attach the Active Directory template's
DomainCertificateSecretReadPolicy, which ad-certificate-setup.sh needs at every node boot.

No template attaches SecretsManagerReadWrite, which also allows cloudformation:CreateChangeSet and ExecuteChangeSet on
every stack of the account, AmazonSSMManagedInstanceCore, which also allows ssm:GetParameter and ssm:GetParameters on
every parameter of the account, or any other AWS managed policy but AmazonSSMManagedEC2InstanceDefaultPolicy, and no
S3Access entry has write access or names a bucket itself. The two PCS templates under PCS/CloudFormation (one file, kept
byte for byte equal) give their one role, which the login node and every compute node group share, the same: the SSM
default policy, what PCS and the nodes' user data need (pcs:RegisterComputeNodeGroupInstance, fsx:DescribeFileSystems)
and the four parameters. The five configs under ParallelCluster/config give the nodes no S3 bucket, no secret and no
parameter; the comment above the head node's Iam says how to add them. Only two instances that run no job keep
AmazonSSMManagedInstanceCore: the Active Directory template's domain admin node and the AMI template's build instance.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_node_access.py -q
"""
from __future__ import annotations

import re

import pytest
import yaml

import cfn_template as cfn

CLOUDFORMATION = cfn.REPO / "ParallelCluster" / "CloudFormation"
CONFIG = cfn.REPO / "ParallelCluster" / "config"
PCS = cfn.REPO / "PCS" / "CloudFormation"
CLUSTER_TEMPLATES = sorted(CLOUDFORMATION.glob("*.pc.yaml"))
PCS_TEMPLATES = sorted(PCS.glob("*.pcs.yaml"))
TEMPLATES = CLUSTER_TEMPLATES + PCS_TEMPLATES
CONFIGS = sorted(CONFIG.glob("*.yaml"))

PARAMETERS = ["NodeReadBucket1", "NodeReadBucket2", "NodeReadSecretArn", "NodeReadParameterName"]
SSM_DEFAULT = "arn:aws:iam::aws:policy/AmazonSSMManagedEC2InstanceDefaultPolicy"
SSM_CORE = "AmazonSSMManagedInstanceCore"
AWS_MANAGED = "arn:aws:iam::aws:policy/"
CERTIFICATE_POLICY = {"Fn::GetAtt": ["HPCActiveDirectoryStack", "Outputs.DomainCertificateSecretReadPolicy"]}
AD_CONFIG_POLICY = "REPLACE_WITH_AD_CERTIFICATE_SECRET_READ_POLICY_ARN"
NO_VALUE = {"Ref": "AWS::NoValue"}
SECRET_POLICY_ITEM = {"Fn::If": ["HasNodeReadSecret", {"Policy": {"Ref": "NodeReadSecretPolicy"}}, NO_VALUE]}
PARAMETER_POLICY_ITEM = {"Fn::If": ["HasNodeReadParameter", {"Policy": {"Ref": "NodeReadParameterPolicy"}},
                                    NO_VALUE]}
PARAMETER_ARN = {"Fn::Sub": "arn:${AWS::Partition}:ssm:${AWS::Region}:${AWS::AccountId}:parameter"
                            "${NodeReadParameterName}"}
S3_ACCESS = {"Fn::If": ["HasNodeReadBucket",
                        [{"Fn::If": ["HasNodeReadBucket1", {"BucketName": {"Ref": "NodeReadBucket1"}}, NO_VALUE]},
                         {"Fn::If": ["HasNodeReadBucket2", {"BucketName": {"Ref": "NodeReadBucket2"}}, NO_VALUE]}],
                        NO_VALUE]}
READ_ONLY = {"s3:Get*", "s3:List*", "secretsmanager:GetSecretValue", "ssm:GetParameter"}

BUCKETS_TAKEN = ["", "abc", "my-bucket", "my.bucket.2026", "0bucket9", "a" * 63]
BUCKETS_REFUSED = ["*", "bucket-*", "my-*-bucket", "?", "s3://x", "s3://my-bucket", "arn:aws:s3:::x",
                   "arn:aws:s3:::my-bucket", "My-Bucket", "MYBUCKET", "my_bucket", "my-bucket/prefix", "my-bucket/*",
                   "ab", "a" * 64, "-bucket", "bucket-", ".bucket", " my-bucket", "my-bucket ", "my-bucket,other"]
SECRETS_TAKEN = ["",
                 "arn:aws:secretsmanager:eu-north-1:123456789012:secret:optistruct/licence-AbC123",
                 "arn:aws:secretsmanager:us-east-2:123456789012:secret:my_token.v2@site+x=y-a1B2c3",
                 "arn:aws-us-gov:secretsmanager:us-gov-west-1:123456789012:secret:token-abcdef"]
SECRETS_REFUSED = ["*",
                   "arn:aws:secretsmanager:*:*:secret:*",
                   "arn:aws:secretsmanager:eu-north-1:123456789012:secret:*",
                   "arn:aws:secretsmanager:eu-north-1:123456789012:secret:licence-*",
                   "arn:aws:secretsmanager:eu-north-1:123456789012:secret:licence-AbC12?",
                   "arn:aws:secretsmanager:eu-north-1:*:secret:licence-AbC123",
                   "arn:aws:secretsmanager:*:123456789012:secret:licence-AbC123",
                   "arn:aws:secretsmanager:eu-north-1:123456789012:secret:licence",
                   "arn:aws:secretsmanager:eu-north-1:123456789012:secret:",
                   "arn:aws:secretsmanager:eu-north-1:123456789012",
                   "arn:aws:secretsmanager:eu-north-1:1234567890:secret:licence-AbC123",
                   "arn:aws:secretsmanager:eu-north-1:123456789012:secret:licence-AbC123 ",
                   "licence-AbC123",
                   "arn:aws:s3:::my-bucket",
                   "arn:aws:ssm:eu-north-1:123456789012:parameter/licence"]
PARAMETER_NAMES_TAKEN = ["", "/starccm/pod-key", "/my-app/licence-key", "/a", "/A1/b_2/c.3/d-4", "/licence.v2",
                         "/" + "/".join(["level"] * 15)]
PARAMETER_NAMES_REFUSED = ["*", "/*", "/starccm/*", "/starccm/pod-*", "/starccm/pod-key*", "/starccm/pod?key", "/",
                           "//starccm", "/starccm/", "/starccm//pod-key", "starccm/pod-key", "pod-key",
                           "arn:aws:ssm:eu-north-1:123456789012:parameter/starccm/pod-key", " /starccm/pod-key",
                           "/starccm/pod-key ", "/starccm pod-key", "/starccm/pod-key,/other", "/starccm:pod-key",
                           "/starccm/pod-key\n", "/starccm/${x}", "/starccm/[ab]"]


def ids(paths) -> list[str]:
    return [str(p.relative_to(cfn.REPO)) for p in paths]


def mappings(value):
    """Every mapping in `value`, at any depth, `value` itself included."""
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from mappings(v)
    elif isinstance(value, list):
        for v in value:
            yield from mappings(v)


def values_of(document, key: str):
    """Every value of `key` in `document`, at any depth."""
    for mapping in mappings(document):
        if key in mapping:
            yield mapping[key]


def as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def cluster_nodes(configuration: dict):
    """(name, node) for the head node and every Slurm queue of a ParallelCluster cluster configuration."""
    yield "HeadNode", configuration["HeadNode"]
    for queue in configuration["Scheduling"]["SlurmQueues"]:
        yield queue["Name"], queue


def template_cluster(path) -> dict:
    return cfn.load(path)["Resources"]["PclusterCluster"]["Properties"]["ClusterConfiguration"]


def condition_name(value) -> str:
    """The condition that `value` names: cfn_template reads `!Condition X` as {"Fn::Condition": "X"}, and the long
    form is {"Condition": "X"}."""
    assert isinstance(value, dict) and len(value) == 1 and set(value) <= {"Condition", "Fn::Condition"}, value
    return next(iter(value.values()))


def statements(template: dict):
    """Every statement of every IAM policy document of the template, both branches of an Fn::If statement included."""
    for resource in template["Resources"].values():
        properties = resource.get("Properties", {})
        if resource["Type"] == "AWS::IAM::Role":
            documents = [p["PolicyDocument"] for p in properties.get("Policies", [])]
        elif resource["Type"] in ("AWS::IAM::ManagedPolicy", "AWS::IAM::Policy"):
            documents = [properties["PolicyDocument"]]
        else:
            continue
        for document in documents:
            for statement in as_list(document["Statement"]):
                if set(statement) == {"Fn::If"}:
                    yield from (branch for branch in statement["Fn::If"][1:] if branch != NO_VALUE)
                else:
                    yield statement


def matches(parameter: dict, value: str) -> bool:
    """CloudFormation takes a value only when its AllowedPattern matches the whole value."""
    return re.fullmatch(parameter["AllowedPattern"], value) is not None


def test_these_are_the_templates_and_configs_that_make_a_cluster():
    assert [p.name for p in CLUSTER_TEMPLATES] == [
        "eu-north-1.GPU.pc.yaml", "eu-north-1.x86.full-stack.pc.yaml", "eu-north-1.x86.pc.yaml",
        "us-east-1.Arm.pc.yaml", "us-east-2.x86.full-stack.pc.yaml", "us-east-2.x86.pc.yaml"]
    assert [p.name for p in PCS_TEMPLATES] == ["eu-north-1.x86.pcs.yaml", "us-east-2.x86.pcs.yaml"]
    assert [p.name for p in CONFIGS] == ["eu-north-1.GPU.yaml", "eu-north-1.x86.yaml", "us-east-1.Arm.yaml",
                                         "us-east-2.x86.openzfs-ad.pc.yaml", "us-east-2.x86.yaml"]


# --- The four parameters, on all eight templates --------------------------------------------------------------------

@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_the_four_parameters_are_optional_strings_that_default_to_nothing(path):
    parameters = cfn.load(path)["Parameters"]
    for name in PARAMETERS:
        parameter = parameters[name]
        assert parameter["Type"] == "String", name
        assert parameter["Default"] == "", name
        assert parameter["Description"].startswith("Optional."), name
        assert parameter["ConstraintDescription"], name
        assert "AllowedValues" not in parameter and "NoEcho" not in parameter, name


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_a_bucket_parameter_takes_one_bucket_name_or_nothing(path):
    parameters = cfn.load(path)["Parameters"]
    first, second = parameters["NodeReadBucket1"], parameters["NodeReadBucket2"]
    assert first["AllowedPattern"] == second["AllowedPattern"]
    assert [v for v in BUCKETS_TAKEN if not matches(first, v)] == []
    assert [v for v in BUCKETS_REFUSED if matches(first, v)] == []


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_the_secret_parameter_takes_one_full_secret_arn_or_nothing(path):
    parameter = cfn.load(path)["Parameters"]["NodeReadSecretArn"]
    assert [v for v in SECRETS_TAKEN if not matches(parameter, v)] == []
    assert [v for v in SECRETS_REFUSED if matches(parameter, v)] == []


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_the_parameter_name_parameter_takes_one_full_parameter_name_or_nothing(path):
    """A name that starts with a slash, with no wildcard, so that the policy's ARN names that one parameter."""
    parameter = cfn.load(path)["Parameters"]["NodeReadParameterName"]
    assert [v for v in PARAMETER_NAMES_TAKEN if not matches(parameter, v)] == []
    assert [v for v in PARAMETER_NAMES_REFUSED if matches(parameter, v)] == []


def test_every_template_takes_the_same_values():
    kinds = {"NodeReadBucket1": "bucket", "NodeReadBucket2": "bucket", "NodeReadSecretArn": "secret",
             "NodeReadParameterName": "parameter"}
    patterns: dict[str, set[str]] = {}
    for path in TEMPLATES:
        for name in PARAMETERS:
            patterns.setdefault(kinds[name], set()).add(cfn.load(path)["Parameters"][name]["AllowedPattern"])
    assert {kind: len(found) for kind, found in patterns.items()} == {"bucket": 1, "secret": 1, "parameter": 1}


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_the_four_parameters_are_listed_together_and_labelled(path):
    interface = cfn.load(path)["Metadata"]["AWS::CloudFormation::Interface"]
    groups = {g["Label"]["default"]: g["Parameters"] for g in interface["ParameterGroups"]}
    assert groups["Node access"] == PARAMETERS
    for name in PARAMETERS:
        assert interface["ParameterLabels"][name]["default"], name


@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_a_condition_holds_only_when_its_parameter_names_something(path):
    conditions = cfn.load(path)["Conditions"]
    for condition, parameter in (("HasNodeReadBucket1", "NodeReadBucket1"), ("HasNodeReadBucket2", "NodeReadBucket2"),
                                 ("HasNodeReadSecret", "NodeReadSecretArn"),
                                 ("HasNodeReadParameter", "NodeReadParameterName")):
        assert conditions[condition] == {"Fn::Not": [{"Fn::Equals": [{"Ref": parameter}, ""]}]}, condition
    if path in CLUSTER_TEMPLATES:
        either = conditions["HasNodeReadBucket"]
        assert set(either) == {"Fn::Or"}
        assert [condition_name(c) for c in either["Fn::Or"]] == ["HasNodeReadBucket1", "HasNodeReadBucket2"]
    else:
        assert "HasNodeReadBucket" not in conditions


# --- The six ParallelCluster templates ------------------------------------------------------------------------------

@pytest.mark.parametrize("path", CLUSTER_TEMPLATES, ids=ids(CLUSTER_TEMPLATES))
def test_the_secret_policy_lets_the_nodes_read_the_named_secret_only(path):
    policy = cfn.load(path)["Resources"]["NodeReadSecretPolicy"]
    assert policy["Type"] == "AWS::IAM::ManagedPolicy"
    assert policy["Condition"] == "HasNodeReadSecret"
    assert "ManagedPolicyName" not in policy["Properties"], "a fixed name would keep two stacks from one account"
    assert policy["Properties"]["PolicyDocument"]["Statement"] == [
        {"Effect": "Allow", "Action": ["secretsmanager:GetSecretValue"], "Resource": {"Ref": "NodeReadSecretArn"}}]


@pytest.mark.parametrize("path", CLUSTER_TEMPLATES, ids=ids(CLUSTER_TEMPLATES))
def test_the_parameter_policy_lets_the_nodes_read_the_named_parameter_only(path):
    policy = cfn.load(path)["Resources"]["NodeReadParameterPolicy"]
    assert policy["Type"] == "AWS::IAM::ManagedPolicy"
    assert policy["Condition"] == "HasNodeReadParameter"
    assert "ManagedPolicyName" not in policy["Properties"], "a fixed name would keep two stacks from one account"
    assert policy["Properties"]["PolicyDocument"]["Statement"] == [
        {"Effect": "Allow", "Action": ["ssm:GetParameter"], "Resource": PARAMETER_ARN}]


@pytest.mark.parametrize("path", CLUSTER_TEMPLATES, ids=ids(CLUSTER_TEMPLATES))
def test_every_node_gets_session_manager_and_only_what_the_parameters_name(path):
    full_stack = path.name.endswith(".full-stack.pc.yaml")
    expected = [{"Policy": SSM_DEFAULT}, *([{"Policy": CERTIFICATE_POLICY}] if full_stack else []), SECRET_POLICY_ITEM,
                PARAMETER_POLICY_ITEM]
    nodes = list(cluster_nodes(template_cluster(path)))
    assert len(nodes) >= 2
    for name, node in nodes:
        iam = node["Iam"]
        assert set(iam) == {"AdditionalIamPolicies", "S3Access"}, name
        assert iam["AdditionalIamPolicies"] == expected, name
        assert iam["S3Access"] == S3_ACCESS, name


@pytest.mark.parametrize("path", CLUSTER_TEMPLATES, ids=ids(CLUSTER_TEMPLATES))
def test_no_s3_access_entry_writes_or_names_a_bucket_itself(path):
    entries = [m for value in values_of(cfn.load(path), "S3Access") for m in mappings(value) if "BucketName" in m]
    assert entries, "no S3Access entry found"
    for entry in entries:
        assert "EnableWriteAccess" not in entry and "KeyName" not in entry, entry
        assert entry["BucketName"] in ({"Ref": "NodeReadBucket1"}, {"Ref": "NodeReadBucket2"}), entry
    assert not any("EnableWriteAccess" in m for m in mappings(cfn.load(path)))


@pytest.mark.parametrize("path", CLUSTER_TEMPLATES, ids=ids(CLUSTER_TEMPLATES))
def test_the_nodes_get_no_aws_managed_policy_but_session_manager(path):
    policies = [m["Policy"] for value in values_of(cfn.load(path), "AdditionalIamPolicies") for m in mappings(value)
                if "Policy" in m]
    assert {p for p in policies if isinstance(p, str)} == {SSM_DEFAULT}
    assert [p for p in policies if not isinstance(p, str) and p not in (
        {"Ref": "NodeReadSecretPolicy"}, {"Ref": "NodeReadParameterPolicy"}, CERTIFICATE_POLICY)] == []
    assert "SecretsManagerReadWrite" not in path.read_text()
    assert SSM_CORE not in path.read_text()


# --- The two PCS templates ------------------------------------------------------------------------------------------

def read_bucket(parameter: str) -> dict:
    return {"Effect": "Allow", "Action": ["s3:Get*", "s3:List*"],
            "Resource": [{"Fn::Sub": "arn:${AWS::Partition}:s3:::${%s}" % parameter},
                         {"Fn::Sub": "arn:${AWS::Partition}:s3:::${%s}/*" % parameter}]}


PCS_STATEMENTS = [
    {"Effect": "Allow", "Action": ["pcs:RegisterComputeNodeGroupInstance"], "Resource": "*"},
    {"Effect": "Allow", "Action": ["fsx:DescribeFileSystems"], "Resource": "*"},
    {"Fn::If": ["HasNodeReadBucket1", read_bucket("NodeReadBucket1"), NO_VALUE]},
    {"Fn::If": ["HasNodeReadBucket2", read_bucket("NodeReadBucket2"), NO_VALUE]},
    {"Fn::If": ["HasNodeReadSecret", {"Effect": "Allow", "Action": ["secretsmanager:GetSecretValue"],
                                      "Resource": {"Ref": "NodeReadSecretArn"}}, NO_VALUE]},
    {"Fn::If": ["HasNodeReadParameter", {"Effect": "Allow", "Action": ["ssm:GetParameter"], "Resource": PARAMETER_ARN},
                NO_VALUE]},
]


def test_the_two_pcs_templates_are_one_file():
    assert PCS_TEMPLATES[0].read_bytes() == PCS_TEMPLATES[1].read_bytes()


@pytest.mark.parametrize("path", PCS_TEMPLATES, ids=ids(PCS_TEMPLATES))
def test_the_pcs_role_gets_session_manager_and_only_what_the_parameters_name(path):
    role = cfn.load(path)["Resources"]["PCSComputeRole"]["Properties"]
    assert role["ManagedPolicyArns"] == [SSM_DEFAULT]
    assert [p["PolicyName"] for p in role["Policies"]] == ["PCSComputeNodePolicy"]
    assert role["Policies"][0]["PolicyDocument"]["Statement"] == PCS_STATEMENTS


@pytest.mark.parametrize("path", PCS_TEMPLATES, ids=ids(PCS_TEMPLATES))
def test_the_pcs_role_reads_no_bucket_secret_or_parameter_on_every_resource_and_writes_none(path):
    for statement in statements(cfn.load(path)):
        actions, resources = as_list(statement["Action"]), as_list(statement["Resource"])
        data = [a for a in actions if a.startswith(("s3:", "secretsmanager:", "ssm:"))]
        assert not (data and "*" in resources), statement
        assert set(data) <= READ_ONLY, statement
    assert "SecretsManagerReadWrite" not in path.read_text()


@pytest.mark.parametrize("path", PCS_TEMPLATES, ids=ids(PCS_TEMPLATES))
def test_the_login_node_and_every_compute_node_group_share_one_profile(path):
    template = cfn.load(path)
    assert list(cfn.resources(template, "AWS::IAM::InstanceProfile")) == ["PCSInstanceProfile"]
    assert template["Resources"]["PCSInstanceProfile"]["Properties"]["Roles"] == [{"Ref": "PCSComputeRole"}]
    groups = cfn.resources(template, "AWS::PCS::ComputeNodeGroup")
    assert "NodeGroupLogin" in groups and len(groups) == 8
    for name, group in groups.items():
        assert group["Properties"]["IamInstanceProfileArn"] == {"Fn::GetAtt": ["PCSInstanceProfile", "Arn"]}, name


# --- Every template's policies (O1) ---------------------------------------------------------------------------------

@pytest.mark.parametrize("path", TEMPLATES, ids=ids(TEMPLATES))
def test_no_policy_of_the_template_lets_a_job_change_a_stack(path):
    """SecretsManagerReadWrite allows cloudformation:CreateChangeSet and ExecuteChangeSet on every stack, which
    CloudFormation runs with the stack's own service role. No policy document of the template grants a cloudformation:
    action, or every action, and no AWS managed policy but AmazonSSMManagedEC2InstanceDefaultPolicy is attached."""
    template = cfn.load(path)
    for statement in statements(template):
        actions = [a.lower() for a in as_list(statement["Action"])]
        assert not any(a == "*" or a.startswith("cloudformation:") for a in actions), statement
    attached = [arn for role in cfn.resources(template, "AWS::IAM::Role").values()
                for arn in role["Properties"].get("ManagedPolicyArns", [])]
    attached += [m["Policy"] for value in values_of(template, "AdditionalIamPolicies") for m in mappings(value)
                 if "Policy" in m and isinstance(m["Policy"], str)]
    assert {a for a in attached if a.startswith(AWS_MANAGED)} <= {SSM_DEFAULT}, attached


# Only these instances, which run no job, keep AmazonSSMManagedInstanceCore: by file name, wherever the file is.
KEEP_CORE = {"HPC-ActiveDirectory.yaml": "JoinRole", "create-pcs-image.yaml": "ImageBuilderRole"}


def test_only_the_two_instances_that_run_no_job_keep_ssm_core():
    """AmazonSSMManagedInstanceCore also allows ssm:GetParameter and ssm:GetParameters on every parameter of the
    account. Of the files under ParallelCluster and PCS, it is named only by the Active Directory template, for its
    domain admin node (JoinRole), and by the AMI template, for its build instance (ImageBuilderRole)."""
    seen = set()
    for path in sorted(cfn.REPO.glob("ParallelCluster/**/*.y*ml")) + sorted(cfn.REPO.glob("PCS/**/*.y*ml")):
        text = path.read_text()
        if SSM_CORE not in text:
            continue
        assert path.name in KEEP_CORE, path
        assert text.count(SSM_CORE) == 1, path
        roles = cfn.resources(cfn.load(path), "AWS::IAM::Role")
        holders = [name for name, role in roles.items() for arn in role["Properties"].get("ManagedPolicyArns", [])
                   if (arn if isinstance(arn, str) else arn.get("Fn::Sub", "")).endswith(":policy/" + SSM_CORE)]
        assert holders == [KEEP_CORE[path.name]], path
        seen.add(path.name)
    assert seen == set(KEEP_CORE)


# --- The five configs -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", CONFIGS, ids=ids(CONFIGS))
def test_a_config_gives_the_nodes_no_bucket_no_secret_and_no_parameter(path):
    config = yaml.safe_load(path.read_text())
    expected = [{"Policy": SSM_DEFAULT}, *([{"Policy": AD_CONFIG_POLICY}] if "openzfs-ad" in path.name else [])]
    nodes = list(cluster_nodes(config))
    assert len(nodes) >= 2
    for name, node in nodes:
        assert node["Iam"] == {"AdditionalIamPolicies": expected}, name
    code = "\n".join(line for line in path.read_text().splitlines() if not line.lstrip().startswith("#"))
    for word in ("S3Access", "EnableWriteAccess", "SecretsManagerReadWrite", "BucketName", SSM_CORE):
        assert word not in code, word


@pytest.mark.parametrize("path", CONFIGS, ids=ids(CONFIGS))
def test_a_configs_comment_says_how_to_add_a_bucket_a_secret_or_a_parameter(path):
    lines = path.read_text().splitlines()
    head_iam = lines.index("  Iam:")
    comment = []
    for line in reversed(lines[:head_iam]):
        if not line.startswith("  #"):
            break
        comment.insert(0, line)
    text = "\n".join(comment)
    assert "#   S3Access:" in text and "#     - BucketName: <bucket>" in text, text
    assert "read-only" in text and "secretsmanager:GetSecretValue on that secret only" in text, text
    assert "no Parameter Store parameter" in text and "ssm:GetParameter on that parameter only" in text, text
    assert "ParallelCluster/README.md" in text, text
