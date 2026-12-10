"""The Active Directory template's domain admin node: its setup on a first node and on a replacement node, and its stop.

In ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml, the first domain admin node (AdDomainAdminNode) joins the
directory, creates ReadOnlyUser, user000 and the domain certificate, and stores the certificate and its key in two
secrets. The node's image is the latest Amazon Linux 2 image, which CloudFormation resolves again at each stack
update, so an update replaces the node when a newer image is out, and the new node runs the user data again. Before
anything else, the node asks Secrets Manager how many current versions the domain certificate secret has
(DescribeSecret, which returns no value):
- none on a first node, which then reads the admin password, joins the domain and makes the users and the
  certificate; if it cannot read the password or join, the setup stops before it makes anything, with no signal. The
  first node creates ReadOnlyUser, the account that ParallelCluster's SSSD binds as, on the domain controller that
  adcli info names, and sets DONT_EXPIRE_PASSWORD (65536) in its userAccountControl there, as Admin over Kerberos (the
  password reaches kinit on its standard input only), so that the directory's password policy, which expires passwords
  after 42 days, does not expire ReadOnlyUser's; it reads the flag back. If any of that fails, the setup stops before
  it makes user000 or the certificate, with no signal. user000 keeps the policy;
- one on a replacement node, which leaves the users and the certificate as they are, joins the domain when the admin
  password still works (the directory's password policy expires passwords, the admin password included), is left out
  of the domain otherwise, with one line in its log, and signals either way;
- any other answer, or an error, stops the setup before the domain join, with no signal.
The node's role (JoinRole) may describe that secret, and may read no value of it or of the private key's secret.

Post stops the node on a create, and at the end of every update, a rollback included, since an update may have
replaced the node or restarted it to apply new user data. On an update, a stop that fails is tried again, six times in
all, ten seconds apart; a node that still cannot be stopped is left running, with the error code in the log, and the
update is not failed for it.

The user data runs with stubs of the commands it calls (tests/ad_template_user_data.py), and PostLambda's own code with
a stub directory and secret (tests/ad_template_post.py).

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_ad_template_admin_node.py -q
"""
from __future__ import annotations

import pytest

import ad_template_post as post
import ad_template_user_data as node

REPLACEMENT_ID = "synthetic-AdDomainAdminNode-replacement"
CERTIFICATE = "DomainCertificateSecret"
PRIVATE_KEY = "DomainPrivateKeySecret"

needs_bash = pytest.mark.skipif(node.BASH is None, reason="needs bash")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return node.host_tools(tmp_path_factory.mktemp("host-tools"))


def assert_reads_only_the_admin_password(result: node.Result) -> None:
    """The node reads the value of the admin password's secret only, and of neither certificate secret."""
    reads = result.operations("aws secretsmanager get-secret-value")
    assert reads == ["aws secretsmanager get-secret-value AdminPasswordSecret"], reads


def assert_nothing_secret_shown(result: node.Result) -> None:
    """Neither the admin password nor the private key, nor an 8-character piece of either, is in anything the script
    or its stubs printed or logged."""
    post.assert_not_shown([result.admin_password, result.private_key], result.output)


def assert_makes_nothing(result: node.Result) -> None:
    """The node creates no user, changes none, makes no certificate and puts no secret."""
    assert result.operations("adcli") == [] and result.operations("openssl") == []
    assert [c for c in result.calls if c.startswith(("kinit", "ldapsearch", "ldapmodify", "kdestroy"))] == []
    assert result.operations("aws secretsmanager put-secret-value") == []


def setup_order(result: node.Result) -> list:
    """The setup's calls that matter for its order: Secrets Manager, the domain join, the users and the change of
    ReadOnlyUser's userAccountControl, the certificate and the signal (a refused call keeps only its operation and
    secret)."""
    return [c.split(":")[0] for c in result.calls
            if c.startswith(("aws secretsmanager", "realm", "adcli", "kinit", "ldapsearch", "ldapmodify", "kdestroy",
                             "openssl", "cfn-signal"))]


NEVER_EXPIRES = 0x10000  # DONT_EXPIRE_PASSWORD in userAccountControl
CREATED = 514  # NORMAL_ACCOUNT | ACCOUNTDISABLE: adcli creates a user disabled, and Post's password reset enables it
FIRST_DC = node.DOMAIN_CONTROLLERS[0]
READ_ONLY_USER_STEPS = [
    "adcli info corp.example.com", "adcli create-user ReadOnlyUser", "kinit Admin@CORP.EXAMPLE.COM",
    f"ldapsearch ReadOnlyUser on {FIRST_DC}", f"ldapmodify ReadOnlyUser userAccountControl {CREATED | NEVER_EXPIRES}",
    f"ldapsearch ReadOnlyUser on {FIRST_DC}", "kdestroy"]


LEFT_OUT = "The node could not join the domain and is left out of it: to join it, run sudo realm join -U Admin " \
           "corp.example.com with the directory's admin password"


# --- The node's role ------------------------------------------------------------------------------------------------

def test_the_node_may_describe_the_certificate_secret_and_read_no_value_of_it():
    grants = sorted(tuple(g) for g in node.node_role_grants())
    assert grants == sorted([
        ("GetSecretValue", node.ARNS["AdminPasswordSecret"]),
        ("PutSecretValue", node.ARNS[CERTIFICATE]),
        ("PutSecretValue", node.ARNS[PRIVATE_KEY]),
        ("DescribeSecret", node.ARNS[CERTIFICATE]),
    ]), grants
    statements = [s for p in node.TEMPLATE["Resources"]["JoinRole"]["Properties"]["Policies"]
                  for s in p["PolicyDocument"]["Statement"]]
    describe = [s for s in statements if "secretsmanager:DescribeSecret" in node.as_list(s["Action"])]
    assert describe == [{"Action": ["secretsmanager:DescribeSecret"], "Effect": "Allow",
                         "Resource": {"Ref": CERTIFICATE}}], describe


# --- The user data ------------------------------------------------------------------------------------------------

@needs_bash
def test_a_first_node_creates_the_users_and_the_certificate_and_signals(tmp_path, tools):
    result = node.run(node.first_node(), tmp_path, tools)
    assert result.returncode == 0, result.calls
    assert result.signal == "0"
    assert result.operations("aws secretsmanager describe-secret") == [
        "aws secretsmanager describe-secret DomainCertificateSecret"]
    assert result.operations("adcli") == ["adcli info corp.example.com", "adcli create-user ReadOnlyUser",
                                          "adcli create-user user000"]
    assert result.users == ["Admin", "ReadOnlyUser", "user000"]
    assert result.operations("aws secretsmanager put-secret-value") == [
        "aws secretsmanager put-secret-value DomainPrivateKeySecret",
        "aws secretsmanager put-secret-value DomainCertificateSecret"]
    post.check(result.puts.get(PRIVATE_KEY) == result.private_key, "the key secret did not get the key")
    post.check(result.puts.get(CERTIFICATE) == "SYNTHETIC CERTIFICATE\n",
               "the certificate secret did not get the certificate")
    assert list(result.labels[CERTIFICATE].values()) == [["AWSCURRENT"]]
    assert setup_order(result) == [
        "aws secretsmanager describe-secret DomainCertificateSecret",
        "aws secretsmanager get-secret-value AdminPasswordSecret", "realm join corp.example.com",
        *READ_ONLY_USER_STEPS, "adcli create-user user000", "openssl req",
        "aws secretsmanager put-secret-value DomainPrivateKeySecret",
        "aws secretsmanager put-secret-value DomainCertificateSecret", "cfn-signal 0 AdDomainAdminNode"]
    assert result.left_in_working_directory == [] and result.left_in_tmp == []
    assert_reads_only_the_admin_password(result)
    assert_nothing_secret_shown(result)


@needs_bash
def test_a_first_node_sets_read_only_users_password_never_to_expire_and_leaves_user000_to_the_policy(tmp_path, tools):
    """ReadOnlyUser gets DONT_EXPIRE_PASSWORD on the domain controller it was created on, which the node names to
    adcli and to every LDAP call, so the change does not wait for replication. The flag is added to what adcli set,
    and the node removes its Kerberos ticket. user000 keeps the directory's policy."""
    result = node.run(node.first_node(), tmp_path, tools)
    assert result.signal == "0"
    assert result.accounts["ReadOnlyUser"] == (FIRST_DC, CREATED | NEVER_EXPIRES)
    assert result.accounts["user000"][1] & NEVER_EXPIRES == 0, result.accounts
    assert [c for c in result.calls if c.startswith("ldapmodify")] == [
        f"ldapmodify ReadOnlyUser userAccountControl {CREATED | NEVER_EXPIRES}"]
    assert result.left_in_tmp == [], "the Kerberos ticket's file is left"
    assert_nothing_secret_shown(result)


def test_the_admin_password_reaches_every_command_on_its_standard_input_only():
    """The rendered user data names $ADMIN_PW in its read from Secrets Manager and in four pipes into a command's
    standard input: sudo realm join, adcli create-user (ReadOnlyUser), kinit and adcli create-user (user000). No LDAP
    call takes a password: each binds with Kerberos (-Y GSSAPI), with no simple bind (-x, -D, -w, -W, -y)."""
    lines = [line.strip() for line in node.render().splitlines()]
    uses = [line for line in lines if "ADMIN_PW" in line]
    assert uses[0].startswith("ADMIN_PW=$(aws secretsmanager get-secret-value "), uses
    assert all(line.startswith('echo "$ADMIN_PW" | ') for line in uses[1:]), uses
    commands = [line.split("|", 1)[1].split()[0] for line in uses[1:]]
    assert commands == ["sudo", "adcli", "kinit", "adcli"], commands
    assert uses[1].startswith('echo "$ADMIN_PW" | sudo realm join '), uses[1]
    ldap = [line for line in lines if "ldapsearch" in line or "ldapmodify" in line]
    assert len(ldap) == 2, ldap
    for line in ldap:
        assert "-Y GSSAPI" in line and "ldap://" in line, line
        assert not any(f" {option} " in f" {line} " for option in ("-x", "-D", "-w", "-W", "-y")), line


FAILURES = {
    "no-domain-controller": ("no_domain_controller", ["adcli info corp.example.com"], ["Admin"]),
    "kerberos-refused": ("kerberos_refused", READ_ONLY_USER_STEPS[:2] + ["kinit refused"], ["Admin", "ReadOnlyUser"]),
    "modify-refused": ("modify_refused", READ_ONLY_USER_STEPS[:4] + ["ldapmodify ReadOnlyUser"],
                       ["Admin", "ReadOnlyUser"]),
    "modify-not-kept": ("modify_not_kept", READ_ONLY_USER_STEPS[:6], ["Admin", "ReadOnlyUser"]),
}


@needs_bash
@pytest.mark.parametrize("failure", list(FAILURES))
def test_a_first_node_that_cannot_keep_read_only_users_password_from_expiring_stops_with_no_signal(failure, tmp_path,
                                                                                                   tools):
    """No domain controller named, a refused kinit, a refused change, or a read-back without the flag: the setup
    stops there (bash -e), before user000 and the certificate, and sends no signal, so CloudFormation fails the node's
    creation once its creation policy runs out."""
    flag, steps, users = FAILURES[failure]
    world = node.first_node()
    setattr(world, flag, True)
    result = node.run(world, tmp_path, tools)
    assert result.returncode != 0
    assert result.signal is None
    assert setup_order(result) == [
        "aws secretsmanager describe-secret DomainCertificateSecret",
        "aws secretsmanager get-secret-value AdminPasswordSecret", "realm join corp.example.com", *steps]
    assert result.users == users
    assert result.operations("openssl") == [] and result.operations("aws secretsmanager put-secret-value") == []
    assert_nothing_secret_shown(result)


def test_the_node_installs_the_sasl_plugin_that_a_kerberos_ldap_bind_needs():
    """ldapsearch and ldapmodify load Cyrus SASL's GSSAPI plugin for -Y GSSAPI, from the cyrus-sasl-gssapi package,
    which cfn-init installs with the clients that the setup calls."""
    init = node.TEMPLATE["Resources"]["AdDomainAdminNode"]["Metadata"]["AWS::CloudFormation::Init"]
    packages = init["install_dependencies"]["packages"]["yum"]
    assert {"cyrus-sasl-gssapi", "krb5-workstation", "openldap-clients", "adcli"} <= set(packages), sorted(packages)


REPLACEMENT_LABELS = {
    "one-version": {"synthetic-certificate-v1": ["AWSCURRENT"]},
    "two-versions": {"synthetic-certificate-v1": ["AWSPREVIOUS"], "synthetic-certificate-v2": ["AWSCURRENT"]},
}


@needs_bash
@pytest.mark.parametrize("labels", list(REPLACEMENT_LABELS.values()), ids=list(REPLACEMENT_LABELS))
def test_a_replacement_node_joins_leaves_the_users_and_the_certificate_as_they_are_and_signals(labels, tmp_path,
                                                                                               tools):
    result = node.run(node.replacement_node(labels), tmp_path, tools)
    assert result.returncode == 0, result.calls
    assert result.signal == "0"
    assert setup_order(result) == [
        "aws secretsmanager describe-secret DomainCertificateSecret",
        "aws secretsmanager get-secret-value AdminPasswordSecret", "realm join corp.example.com",
        "cfn-signal 0 AdDomainAdminNode"]
    assert_makes_nothing(result)
    assert result.users == ["Admin", "ReadOnlyUser", "user000"]
    assert result.labels[CERTIFICATE] == labels
    assert result.labels[PRIVATE_KEY] == {"synthetic-private-key-v1": ["AWSCURRENT"]}
    assert result.left_in_working_directory == []
    post.check("The node joined the domain" in result.output and LEFT_OUT not in result.output,
               "the log does not say that the node joined the domain")
    assert_reads_only_the_admin_password(result)
    assert_nothing_secret_shown(result)


@needs_bash
def test_a_replacement_node_whose_join_is_refused_is_left_out_of_the_domain_and_signals(tmp_path, tools):
    """The directory's password policy expires passwords, the admin password included: a replacement node whose join
    is refused says so in its log, makes nothing, and signals, so the update goes on to Post."""
    world = node.replacement_node()
    world.join_refused = True
    result = node.run(world, tmp_path, tools)
    assert result.returncode == 0, result.calls
    assert result.signal == "0"
    assert setup_order(result) == [
        "aws secretsmanager describe-secret DomainCertificateSecret",
        "aws secretsmanager get-secret-value AdminPasswordSecret", "realm refused", "cfn-signal 0 AdDomainAdminNode"]
    assert_makes_nothing(result)
    assert result.users == ["Admin", "ReadOnlyUser", "user000"]
    assert result.labels[CERTIFICATE] == {"synthetic-certificate-v1": ["AWSCURRENT"]}
    post.check(LEFT_OUT in result.output and "The node joined the domain" not in result.output,
               "the log does not say that the node is left out of the domain")
    assert_reads_only_the_admin_password(result)
    assert_nothing_secret_shown(result)


@needs_bash
@pytest.mark.parametrize("code", ["AccessDeniedException", "InternalServiceError"])
def test_a_replacement_node_that_cannot_read_the_admin_password_is_left_out_of_the_domain_and_signals(code, tmp_path,
                                                                                                    tools):
    """No password, no join attempt: the node says so in its log, makes nothing, and signals."""
    world = node.replacement_node()
    world.fail = {"GetSecretValue": code}
    result = node.run(world, tmp_path, tools)
    assert result.returncode == 0, result.calls
    assert result.signal == "0"
    assert setup_order(result) == [
        "aws secretsmanager describe-secret DomainCertificateSecret",
        "aws secretsmanager get-secret-value AdminPasswordSecret", "cfn-signal 0 AdDomainAdminNode"]
    assert result.operations("realm") == []
    assert_makes_nothing(result)
    post.check(LEFT_OUT in result.output, "the log does not say that the node is left out of the domain")
    assert_nothing_secret_shown(result)


@needs_bash
def test_a_first_node_whose_join_is_refused_makes_nothing_and_sends_no_signal(tmp_path, tools):
    """A first node must join the domain to create the users: a refused join ends the script (bash -e) before it
    makes anything, so the node sends no signal and CloudFormation fails the node's creation."""
    world = node.first_node()
    world.join_refused = True
    result = node.run(world, tmp_path, tools)
    assert result.returncode != 0
    assert result.signal is None
    assert setup_order(result) == [
        "aws secretsmanager describe-secret DomainCertificateSecret",
        "aws secretsmanager get-secret-value AdminPasswordSecret", "realm refused"]
    assert_makes_nothing(result)
    assert result.users == ["Admin"]
    assert result.labels[CERTIFICATE] == {} and result.labels[PRIVATE_KEY] == {}
    post.check(LEFT_OUT not in result.output, "a first node says it is left out of the domain")
    assert_nothing_secret_shown(result)


@needs_bash
@pytest.mark.parametrize("code", ["AccessDeniedException", "InternalServiceError"])
def test_a_first_node_that_cannot_read_the_admin_password_makes_nothing_and_sends_no_signal(code, tmp_path, tools):
    world = node.first_node()
    world.fail = {"GetSecretValue": code}
    result = node.run(world, tmp_path, tools)
    assert result.returncode != 0
    assert result.signal is None
    assert setup_order(result) == [
        "aws secretsmanager describe-secret DomainCertificateSecret",
        "aws secretsmanager get-secret-value AdminPasswordSecret"]
    assert result.operations("realm") == []
    assert_makes_nothing(result)
    assert_nothing_secret_shown(result)


@needs_bash
@pytest.mark.parametrize("code", ["AccessDeniedException", "InternalServiceError"])
@pytest.mark.parametrize("make_node", [node.first_node, node.replacement_node], ids=["first", "replacement"])
def test_a_node_that_cannot_describe_the_certificate_secret_makes_nothing_and_sends_no_signal(make_node, code,
                                                                                             tmp_path, tools):
    """An error from DescribeSecret ends the script before the domain join (bash -e), so the node reads no password,
    makes nothing and sends no signal, and CloudFormation fails the node's creation once its creation policy runs
    out."""
    world = make_node()
    world.fail = {"DescribeSecret": code}
    result = node.run(world, tmp_path, tools)
    assert result.returncode != 0
    assert result.signal is None
    assert setup_order(result) == ["aws secretsmanager describe-secret DomainCertificateSecret"]
    assert result.operations("aws secretsmanager describe-secret") == [
        f"aws secretsmanager describe-secret DomainCertificateSecret: {code}"]
    assert_makes_nothing(result)
    assert_nothing_secret_shown(result)


@needs_bash
def test_an_unexpected_count_of_current_versions_stops_the_node_before_the_domain_join(tmp_path, tools):
    """Secrets Manager labels one version at most AWSCURRENT; any other count than 0 or 1 stops the setup before the
    node reads the admin password."""
    world = node.replacement_node({"synthetic-certificate-v1": ["AWSCURRENT"],
                                   "synthetic-certificate-v2": ["AWSCURRENT"]})
    result = node.run(world, tmp_path, tools)
    assert result.returncode == 1
    assert result.signal is None
    assert setup_order(result) == ["aws secretsmanager describe-secret DomainCertificateSecret"]
    assert_makes_nothing(result)
    assert_nothing_secret_shown(result)


@needs_bash
def test_the_node_makes_no_secrets_manager_call_its_role_does_not_allow(tmp_path, tools):
    """The stub refuses any call that JoinRole does not allow: a first and a replacement node make none."""
    for name, world in (("first", node.first_node()), ("replacement", node.replacement_node())):
        result = node.run(world, tmp_path / name, tools)
        denied = [c for c in result.calls if c.endswith(": denied")]
        assert denied == [], (name, denied)


# --- Post stops the node ------------------------------------------------------------------------------------------

def earlier_world(admin: str) -> post.World:
    """A stack made from an earlier version of the template: every account has the admin password, and so does the
    read-only password's secret."""
    return post.World(users={name: admin for name in post.USERS}, secret=[admin])


def replaced(properties: dict) -> dict:
    """Post's properties once an update has replaced the domain admin node."""
    return {**properties, "AdminNodeInstanceId": REPLACEMENT_ID}


def in_step(world: post.World) -> bool:
    return world.current is not None and world.users["ReadOnlyUser"] == world.current


def test_a_create_stops_the_node_once():
    passwords, world = post.new_passwords(), post.World()
    output = post.run(post.event("Create", post.post_properties(passwords)), world)
    assert post.statuses(world) == ["SUCCESS"]
    assert world.stopped == [post.INSTANCE_ID]
    assert world.operations("ec2") == [("StopInstances", None)] and world.slept == []
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_an_update_that_replaces_the_node_stops_the_new_node_last():
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    output = post.run(post.event("Update", replaced(post.post_properties(passwords)),
                                 post.earlier_post_properties(admin)), world)
    assert post.statuses(world) == ["SUCCESS"]
    assert world.stopped == [REPLACEMENT_ID]
    assert world.calls[-1] == ("ec2", "StopInstances", None), "the stop is not the update's last call"
    post.check(in_step(world) and world.current != admin, "ReadOnlyUser and its secret have no new password in step")
    post.check(world.users["user000"] == passwords["UserPassword"], "user000 does not have its own password")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_an_update_that_restarts_the_node_stops_it():
    """An update that keeps the node, and restarts it to apply new user data: Post stops the same node."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    post.run(post.event("Update", post.post_properties(passwords), post.earlier_post_properties(admin)), world)
    assert post.statuses(world) == ["SUCCESS"]
    assert world.stopped == [post.INSTANCE_ID]


def test_every_update_of_a_stack_of_this_version_stops_the_node():
    passwords, world = post.new_passwords(), post.World()
    post.run(post.event("Create", post.post_properties(passwords)), world)
    properties = post.post_properties(passwords)
    post.run(post.event("Update", properties, properties), world)
    post.run(post.event("Update", replaced(properties), properties), world)
    assert post.statuses(world) == ["SUCCESS", "SUCCESS", "SUCCESS"]
    assert world.stopped == [post.INSTANCE_ID, post.INSTANCE_ID, REPLACEMENT_ID]


def test_a_rollback_stops_the_node_it_goes_back_to_and_changes_no_password():
    """The rollback of an update that replaced the node: CloudFormation sends the earlier template's properties,
    which name the earlier node, and keeps that node. Post stops it, and calls nothing else."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    new = replaced(post.post_properties(passwords))
    post.run(post.event("Update", new, post.earlier_post_properties(admin)), world)
    before, calls = (dict(world.users), dict(world.versions), dict(world.labels)), len(world.calls)
    output = post.run(post.event("Update", post.earlier_post_properties(admin), new), world)
    assert post.statuses(world) == ["SUCCESS", "SUCCESS"]
    assert world.calls[calls:] == [("ec2", "StopInstances", None)]
    assert world.stopped[-1] == post.INSTANCE_ID
    post.check((dict(world.users), dict(world.versions), dict(world.labels)) == before,
               "the rollback changed a password")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_failed_update_stops_nothing_and_its_rollback_stops_the_node():
    """A UserPassword that the directory refuses fails the update at its first call; the rollback stops the node."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures[("ds", "ResetUserPassword", "user000")] = "InvalidPasswordException"
    new = replaced(post.post_properties(passwords))
    post.run(post.event("Update", new, post.earlier_post_properties(admin)), world)
    assert post.statuses(world) == ["FAILED"]
    assert world.operations("ec2") == []
    world.failures.clear()
    post.run(post.event("Update", post.earlier_post_properties(admin), new), world)
    assert post.statuses(world) == ["FAILED", "SUCCESS"]
    assert world.stopped == [post.INSTANCE_ID]


def test_a_stop_that_fails_is_tried_again_ten_seconds_apart():
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures[("ec2", "StopInstances")] = ["UnauthorizedOperation", "IncorrectInstanceState", None]
    output = post.run(post.event("Update", replaced(post.post_properties(passwords)),
                                 post.earlier_post_properties(admin)), world)
    assert post.statuses(world) == ["SUCCESS"]
    assert world.operations("ec2") == [("StopInstances", None)] * 3
    assert world.stopped == [REPLACEMENT_ID]
    assert world.slept == [10, 10]
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_node_that_cannot_be_stopped_is_left_running_and_the_update_completes():
    """Six refused stops: the update still reports SUCCESS, since the stop changes no password, and the log names the
    error code only."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures[("ec2", "StopInstances")] = "UnauthorizedOperation"
    output = post.run(post.event("Update", replaced(post.post_properties(passwords)),
                                 post.earlier_post_properties(admin)), world)
    assert post.statuses(world) == ["SUCCESS"]
    assert world.operations("ec2") == [("StopInstances", None)] * 6
    assert world.stopped == [] and world.slept == [10] * 5
    post.check("The domain admin node could not be stopped (UnauthorizedOperation): it is left running" in output,
               "the log does not name the stop's error code")
    post.check(in_step(world) and world.current != admin, "ReadOnlyUser and its secret have no new password in step")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_rollback_whose_stop_is_refused_still_succeeds():
    """A rollback must not fail: with every call refused, the stop is tried six times, and the rollback reports
    SUCCESS with no password changed."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    new = replaced(post.post_properties(passwords))
    post.run(post.event("Update", new, post.earlier_post_properties(admin)), world)
    before = (dict(world.users), dict(world.versions), dict(world.labels))
    for operation in ("GetSecretValue", "PutSecretValue", "DescribeSecret", "UpdateSecretVersionStage"):
        world.failures[("secretsmanager", operation)] = "AccessDeniedException"
    world.failures[("ds", "ResetUserPassword")] = "AccessDeniedException"
    world.failures[("ec2", "StopInstances")] = "UnauthorizedOperation"
    output = post.run(post.event("Update", post.earlier_post_properties(admin), new), world)
    assert post.statuses(world) == ["SUCCESS", "SUCCESS"]
    assert world.operations("ec2") == [("StopInstances", None)] * 7  # the update's stop, then six refused
    post.check((dict(world.users), dict(world.versions), dict(world.labels)) == before,
               "the rollback changed a password")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_delete_stops_nothing():
    passwords, world = post.new_passwords(), post.World()
    post.run(post.event("Create", post.post_properties(passwords)), world)
    post.run(post.event("Delete", post.post_properties(passwords)), world)
    assert world.stopped == [post.INSTANCE_ID] and world.operations("ec2") == [("StopInstances", None)]
