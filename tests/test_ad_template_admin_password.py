"""Where the Active Directory template puts the directory's admin password.

ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml takes the password as its AdminPassword parameter (NoEcho).
It may go to the directory, to the custom resource Post (whose function masks it in its log), and to the
AdminPasswordSecret secret, from which the domain admin node reads it when it starts. It may not go into the node's
user data, which anyone allowed to describe the instance's attributes can read, nor anywhere else. Of the template's
roles and policies, only the node's role may read that secret: not the policy the cluster's nodes get.

The user data is checked as CloudFormation renders it, with a password made at random in memory for the parameter,
and as a script (bash -n).

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_ad_template_admin_password.py -q
"""
from __future__ import annotations

import re
import secrets
import shutil
import subprocess

import pytest

import cfn_template as cfn

TEMPLATE_PATH = cfn.REPO / "ParallelCluster" / "CloudFormation" / "HPC-ActiveDirectory.yaml"
TEMPLATE = cfn.load(TEMPLATE_PATH)
RESOURCES = TEMPLATE["Resources"]
PARAMETER = "AdminPassword"
SECRET = "AdminPasswordSecret"
BASH = shutil.which("bash")


def test_the_password_parameter_is_noecho():
    assert TEMPLATE["Parameters"][PARAMETER].get("NoEcho") is True


def test_only_the_directory_post_and_the_secret_are_given_the_password():
    users = {name: cfn.refs(resource) for name, resource in RESOURCES.items()}
    assert sorted(name for name, names in users.items() if PARAMETER in names) == ["AdminPasswordSecret", "Directory",
                                                                                   "Post"]
    assert RESOURCES["Directory"]["Properties"]["Password"] == {"Ref": PARAMETER}
    assert RESOURCES[SECRET]["Type"] == "AWS::SecretsManager::Secret"
    assert RESOURCES[SECRET]["Properties"]["SecretString"] == {"Ref": PARAMETER}
    for name, output in TEMPLATE.get("Outputs", {}).items():
        assert PARAMETER not in cfn.refs(output), name


def render_sub(sub, values: dict) -> str:
    """The text that Fn::Sub gives, with each variable from `values` (its own map's entries resolved through
    `values` too); ${!Name} gives ${Name}, as in CloudFormation."""
    text, variables = (sub[0], sub[1]) if isinstance(sub, list) else (sub, {})

    def value_of(expression):
        if isinstance(expression, dict) and set(expression) == {"Ref"}:
            return values[expression["Ref"]]
        if isinstance(expression, dict) and set(expression) == {"Fn::GetAtt"}:
            return values[".".join(expression["Fn::GetAtt"])]
        raise AssertionError(f"unexpected variable value {expression!r}")

    def substitute(match):
        name = match.group(1)
        if name.startswith("!"):
            return "${" + name[1:] + "}"
        return value_of(variables[name]) if name in variables else values[name]

    return re.sub(r"\$\{([^}]+)\}", substitute, text)


@pytest.fixture
def user_data():
    """The admin node's user data as CloudFormation would render it, with a random password for the parameter."""
    password = "Pw-" + secrets.token_urlsafe(18)
    values = {
        PARAMETER: password, "AWS::StackName": "synthetic-ad", "AWS::Region": "us-east-2",
        "Prep.DomainName": "corp.example.com", "Prep.DnsIpAddress1": "10.0.0.10", "Prep.DnsIpAddress2": "10.0.1.10",
        "DomainCertificateSecret": "arn:aws:secretsmanager:us-east-2:111122223333:secret:synthetic-cert",
        "DomainPrivateKeySecret": "arn:aws:secretsmanager:us-east-2:111122223333:secret:synthetic-key",
        SECRET: "arn:aws:secretsmanager:us-east-2:111122223333:secret:synthetic-admin-password",
    }
    sub = RESOURCES["AdDomainAdminNode"]["Properties"]["UserData"]["Fn::Base64"]["Fn::Sub"]
    return render_sub(sub, values), password, values


def test_the_user_data_does_not_hold_the_password(user_data):
    text, password, _ = user_data
    held = password in text
    assert not held, "the rendered user data holds the password"


def test_the_user_data_reads_the_password_from_the_secret(user_data):
    """One read, in the function that joins the domain, which returns its error when the read fails."""
    text, _, values = user_data
    reads = [line.strip() for line in text.splitlines() if "get-secret-value" in line]
    assert reads == ['ADMIN_PW=$(aws secretsmanager get-secret-value --secret-id "' + values[SECRET] + '" '
                     '--query SecretString --output text --region "us-east-2") || return'], reads


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_the_user_data_is_a_valid_script(user_data, tmp_path):
    text, _, _ = user_data
    script = tmp_path / "user-data.sh"
    script.write_text(text)
    proc = subprocess.run([BASH, "-n", str(script)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def grants_on(statement) -> list:
    resources = statement.get("Resource", [])
    return resources if isinstance(resources, list) else [resources]


def test_only_the_admin_nodes_role_may_read_the_secret():
    readers = []
    for name, resource in RESOURCES.items():
        if resource["Type"] == "AWS::IAM::Role":
            documents = [p["PolicyDocument"] for p in resource["Properties"].get("Policies", [])]
        elif resource["Type"] in ("AWS::IAM::ManagedPolicy", "AWS::IAM::Policy"):
            documents = [resource["Properties"]["PolicyDocument"]]
        else:
            continue
        for document in documents:
            for statement in document["Statement"]:
                actions = statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]]
                if any(r == {"Ref": SECRET} or r == "*" for r in grants_on(statement)) and \
                        any(a in ("secretsmanager:GetSecretValue", "secretsmanager:*", "*") for a in actions):
                    readers.append(name)
    assert readers == ["JoinRole"], readers
    assert RESOURCES["JoinProfile"]["Properties"]["Roles"] == [{"Ref": "JoinRole"}]
    assert RESOURCES["AdDomainAdminNode"]["Properties"]["IamInstanceProfile"] == {"Ref": "JoinProfile"}
