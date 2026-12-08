"""The Active Directory template's read-only account and its password.

ReadOnlyUser is the account that ParallelCluster's SSSD binds as to look users up (DirectoryService/DomainReadOnlyUser),
with the password that ReadOnlyPasswordSecret holds (DirectoryService/PasswordSecretArn). In
ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml, PostLambda gives it a password of its own: 32 letters and
digits made with Python's secrets module, with at least one upper-case letter, one lower-case letter and one digit, set
in the directory and then stored in the secret. Post gets no read-only password from the template, and the template
gives the secret no value, so CloudFormation never changes it.

On an update, PostLambda gives ReadOnlyUser and the secret a new password when the secret is empty or holds a password
that the template's parameters give: a stack made from an earlier version of the template holds the admin password
there. It then leaves a staging label on the secret's current version only. If the secret cannot be changed,
PostLambda reads it again, since a put whose response was lost may have gone through, and sets ReadOnlyUser back to the
password the secret holds when it can read the secret again and that password is not the new one. So, whatever
fails, the secret holds a password of its own only when the directory has it, and the update run again repairs any
other state; an update back to an earlier version of the template (a rollback) changes no password. A failure is
reported with the AWS error code, or the exception's type when it carries no AWS response. These tests run
PostLambda's own code from the template with a stub directory and secret (tests/ad_template_post.py), and check the
template's grants on the secret.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_ad_template_read_only_password.py -q
"""
from __future__ import annotations

import string
import types

import pytest

import ad_template_post as post
import cfn_template as cfn

RESOURCES = post.TEMPLATE["Resources"]
SECRET = "ReadOnlyPasswordSecret"
CHARACTERS = set(string.ascii_letters + string.digits)

# Every Secrets Manager action that changes a secret's value, labels, policy or existence.
WRITES = {"secretsmanager:PutSecretValue", "secretsmanager:UpdateSecret", "secretsmanager:UpdateSecretVersionStage",
          "secretsmanager:DeleteSecret", "secretsmanager:RestoreSecret", "secretsmanager:PutResourcePolicy",
          "secretsmanager:DeleteResourcePolicy", "secretsmanager:RotateSecret", "secretsmanager:CancelRotateSecret"}


def created_world() -> post.World:
    """The directory and the secret as the domain admin node leaves them, before Post: the users exist, the two that
    the node creates have no password yet, Admin has the admin password, and the secret is empty."""
    return post.World()


def earlier_world(admin: str) -> post.World:
    """A stack made from an earlier version of the template: every account has the admin password, and so does the
    secret's only version."""
    return post.World(users={name: admin for name in post.USERS}, secret=[admin])


def upgrade_event(passwords: dict, admin: str) -> dict:
    """The update of such a stack to this version of the template."""
    return post.event("Update", post.post_properties(passwords), post.earlier_post_properties(admin))


def rollback_event(passwords: dict, admin: str) -> dict:
    """The rollback of that update: CloudFormation sends Post the earlier template's properties again."""
    return post.event("Update", post.earlier_post_properties(admin), post.post_properties(passwords))


def in_step(world: post.World) -> bool:
    return world.current is not None and world.users["ReadOnlyUser"] == world.current


def read_only_resets(world: post.World) -> int:
    return world.operations("ds").count(("ResetUserPassword", "ReadOnlyUser"))


def holds_its_own_only_in_step(world: post.World, passwords: dict) -> bool:
    """The secret holds a password of its own, one that no parameter gives, only when ReadOnlyUser has it. Any other
    state has the secret empty or on a parameter's password, which the next update replaces."""
    own = world.current is not None and world.current not in set(passwords.values())
    return not own or in_step(world)


def repaired_by_the_next_update(world: post.World, passwords: dict, admin: str) -> str:
    """After a failed update of an earlier stack: CloudFormation rolls it back, which changes no password, and the
    update is run again, which leaves ReadOnlyUser and the secret in step on a password of their own, with no staging
    label on the admin password. Returns what the two runs printed or logged."""
    world.failures.clear()
    world.failures_after.clear()
    before = (dict(world.users), dict(world.versions), dict(world.labels))
    output = post.run(rollback_event(passwords, admin), world)
    assert post.statuses(world)[-1] == "SUCCESS"
    post.check((dict(world.users), dict(world.versions), dict(world.labels)) == before,
               "the rollback changed something")
    output += post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world)[-1] == "SUCCESS"
    post.check(generated_password_ok(world.current) and in_step(world),
               "the update run again left the directory and the secret out of step")
    held = admin in world.labelled_values()
    assert not held, "a staging label still reads the admin password"
    return output


def generated_password_ok(value) -> bool:
    return (isinstance(value, str) and len(value) == 32 and set(value) <= CHARACTERS
            and any(c.isupper() for c in value) and any(c.islower() for c in value)
            and any(c.isdigit() for c in value))


# --- The template -------------------------------------------------------------------------------------------------

def test_post_is_given_no_read_only_password():
    properties = RESOURCES["Post"]["Properties"]
    assert "ReadOnlyPassword" not in properties
    assert properties["PasswordSecretArn"] == {"Ref": SECRET}


def test_the_template_gives_the_secret_no_value():
    """The secret's value is set by Post only, never by CloudFormation, so the secret and the directory change
    together: no SecretString, and no GenerateSecretString (which CloudFormation regenerates on an update)."""
    properties = RESOURCES[SECRET]["Properties"]
    assert RESOURCES[SECRET]["Type"] == "AWS::SecretsManager::Secret"
    assert "SecretString" not in properties and "GenerateSecretString" not in properties, sorted(properties)


def statements(resource: dict) -> list:
    if resource["Type"] == "AWS::IAM::Role":
        documents = [p["PolicyDocument"] for p in resource["Properties"].get("Policies", [])]
    elif resource["Type"] in ("AWS::IAM::ManagedPolicy", "AWS::IAM::Policy"):
        documents = [resource["Properties"]["PolicyDocument"]]
    else:
        return []
    return [s for document in documents for s in document["Statement"] if s.get("Effect", "Allow") == "Allow"]


def as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def grants_on(name: str) -> dict:
    """Role or policy name -> the actions it allows on the secret `name` (through a Ref to it, or a wildcard)."""
    found: dict[str, set] = {}
    for resource_name, resource in RESOURCES.items():
        for statement in statements(resource):
            if any(r == {"Ref": name} or r == "*" for r in as_list(statement.get("Resource", []))):
                found.setdefault(resource_name, set()).update(as_list(statement["Action"]))
    return found


def test_post_role_may_read_write_describe_and_relabel_the_secret():
    assert grants_on(SECRET)["PostRole"] == {"secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue",
                                             "secretsmanager:DescribeSecret",
                                             "secretsmanager:UpdateSecretVersionStage"}


def test_only_post_role_may_change_the_secret_and_no_grant_names_a_wildcard():
    grants = grants_on(SECRET)
    writers = sorted(name for name, actions in grants.items()
                     if actions & WRITES or "secretsmanager:*" in actions or "*" in actions)
    assert writers == ["PostRole"], writers
    for resource_name, resource in RESOURCES.items():
        for statement in statements(resource):
            if any(a.startswith("secretsmanager:") or a == "*" for a in as_list(statement["Action"])):
                assert "*" not in as_list(statement.get("Resource", [])), resource_name


def test_the_secret_may_be_read_by_post_role_and_the_cluster_nodes_policy_only():
    readers = {name for name, actions in grants_on(SECRET).items()
               if actions & {"secretsmanager:GetSecretValue", "secretsmanager:*", "*"}}
    assert "PostRole" in readers
    assert readers <= {"PostRole", "DomainCertificateSecretReadPolicy"}, sorted(readers)


# --- A create -----------------------------------------------------------------------------------------------------

def test_a_create_gives_read_only_user_a_new_password_in_the_directory_and_the_secret():
    passwords, world = post.new_passwords(), created_world()
    output = post.run(post.event("Create", post.post_properties(passwords)), world)
    assert post.statuses(world) == ["SUCCESS"]
    post.check(generated_password_ok(world.current), "the secret does not hold a password of the expected kind")
    post.check(in_step(world), "ReadOnlyUser's password is not the one its secret holds")
    post.check(world.current not in passwords.values(), "ReadOnlyUser was given a parameter's password")
    post.check(world.labelled_values() == [world.current], "a label reads another value than the current one")
    assert world.operations("ds")[0] == ("ResetUserPassword", "ReadOnlyUser")
    order = [op for op in world.operations() if op in {("ResetUserPassword", "ReadOnlyUser"), ("PutSecretValue", None)}]
    assert order == [("ResetUserPassword", "ReadOnlyUser"), ("PutSecretValue", None)], "the directory is set first"
    assert world.stopped == [post.INSTANCE_ID]
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_each_create_makes_a_different_password_of_the_expected_kind():
    made = []
    for _ in range(50):
        world = created_world()
        post.run(post.event("Create", post.post_properties(post.new_passwords())), world)
        made.append(world.current)
    post.check(all(generated_password_ok(value) for value in made), "a password is not of the expected kind")
    post.check(len(set(made)) == len(made), "a password was made twice")


def test_a_draw_without_every_kind_of_character_is_drawn_again():
    """secrets.choice is replaced by a stub that first gives 32 lower-case letters, then a mix: the password stored
    is the mix, so a draw that lacks a kind of character is not used."""
    mix = list("A1" + "b" * 30)
    picks = iter(["a"] * 32 + mix)
    stub = types.ModuleType("secrets")
    stub.choice = lambda sequence: next(picks)
    world = created_world()
    post.run(post.event("Create", post.post_properties(post.new_passwords())), world, modules={"secrets": stub})
    post.check(world.current == "".join(mix), "the draw that lacks a kind of character was used")


# --- An update ----------------------------------------------------------------------------------------------------

def test_an_update_of_an_earlier_stack_gives_read_only_user_a_new_password():
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["SUCCESS"]
    post.check(generated_password_ok(world.current) and world.current != admin, "the secret has no new password")
    post.check(in_step(world), "ReadOnlyUser's password is not the one its secret holds")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_after_that_update_no_label_reads_the_admin_password():
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    post.run(upgrade_event(passwords, admin), world)
    held = admin in world.labelled_values()
    assert not held, "a staging label still reads the admin password"
    assert set(world.labels) == {"AWSCURRENT"}
    assert ("UpdateSecretVersionStage", "AWSPREVIOUS") in world.operations("secretsmanager")


def test_an_update_of_a_stack_from_the_first_version_fills_its_new_secret():
    """The first version of the template (4a60430d) had no ReadOnlyPasswordSecret: the update creates it empty."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = post.World(users={name: admin for name in post.USERS})
    e = post.event("Update", post.post_properties(passwords), post.earlier_post_properties(admin, with_secret=False))
    output = post.run(e, world)
    assert post.statuses(world) == ["SUCCESS"]
    post.check(generated_password_ok(world.current) and in_step(world), "the new secret has no password in step")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_an_update_leaves_a_password_of_its_own_as_it_is():
    passwords = post.new_passwords()
    world = created_world()
    post.run(post.event("Create", post.post_properties(passwords)), world)
    kept, calls = world.current, len(world.calls)
    properties = post.post_properties(passwords)
    output = post.run(post.event("Update", properties, properties), world)
    assert post.statuses(world) == ["SUCCESS", "SUCCESS"]
    post.check(world.current == kept and in_step(world), "the password of its own was changed")
    assert ("ResetUserPassword", "ReadOnlyUser") not in [(c[1], c[2]) for c in world.calls[calls:]]
    assert ("PutSecretValue", None) not in [(c[1], c[2]) for c in world.calls[calls:]]
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_an_update_removes_a_label_an_earlier_attempt_left():
    """A secret whose current version holds a password of its own, and whose earlier version (the admin password)
    still has AWSPREVIOUS: the update removes the label and changes no password."""
    passwords = post.new_passwords()
    admin, own = passwords["AdminPassword"], post.new_password()
    world = post.World(users={"Admin": admin, "ReadOnlyUser": own, "user000": admin}, secret=[admin, own])
    properties = post.post_properties(passwords)
    output = post.run(post.event("Update", properties, properties), world)
    assert post.statuses(world) == ["SUCCESS"]
    post.check(world.current == own and in_step(world), "the password of its own was changed")
    post.check(world.labelled_values() == [own], "an earlier version still has a label")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_an_update_back_to_an_earlier_version_of_the_template_changes_nothing():
    """A rollback of the update to this version, if this code serves it: the request gives the earlier template's
    properties, with ReadOnlyPassword. No directory or Secrets Manager call is made, so it succeeds whatever the role
    may still do; the domain admin node's stop is its only call."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    post.run(upgrade_event(passwords, admin), world)
    before, calls = (dict(world.users), dict(world.versions), dict(world.labels)), len(world.calls)
    for operation in ("GetSecretValue", "PutSecretValue", "DescribeSecret", "UpdateSecretVersionStage"):
        world.failures[("secretsmanager", operation)] = "AccessDeniedException"
    world.failures[("ds", "ResetUserPassword")] = "AccessDeniedException"
    e = post.event("Update", post.earlier_post_properties(admin), post.post_properties(passwords))
    output = post.run(e, world)
    assert post.statuses(world)[-1] == "SUCCESS"
    post.check((dict(world.users), dict(world.versions), dict(world.labels)) == before,
               "the rollback changed something")
    assert world.calls[calls:] == [("ec2", "StopInstances", None)], "the rollback made another call"
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_delete_changes_nothing():
    passwords = post.new_passwords()
    world = created_world()
    post.run(post.event("Create", post.post_properties(passwords)), world)
    before = (dict(world.users), dict(world.versions), dict(world.labels), len(world.calls))
    output = post.run(post.event("Delete", post.post_properties(passwords)), world)
    assert post.statuses(world) == ["SUCCESS", "SUCCESS"]
    post.check((dict(world.users), dict(world.versions), dict(world.labels), len(world.calls)) == before,
               "the delete changed something")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


# --- Failures: the directory and the secret stay in step ----------------------------------------------------------

def test_a_secret_that_cannot_be_changed_sets_read_only_user_back():
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures[("secretsmanager", "PutSecretValue")] = "InternalServiceError"
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(world.sent[0][1] == "Update failed: InternalServiceError",
               "the reason is not 'Update failed: InternalServiceError'")
    post.check(world.current == admin and in_step(world), "the directory and the secret are out of step")
    assert read_only_resets(world) == 2
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_put_that_went_through_before_its_error_leaves_both_on_the_new_password():
    """The put stored the new password and its response was lost: the function reads the secret again, finds the
    new password there, and leaves ReadOnlyUser on it."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures_after[("secretsmanager", "PutSecretValue")] = "ReadTimeoutError"
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(generated_password_ok(world.current) and in_step(world), "the directory and the secret are out of step")
    assert read_only_resets(world) == 1, "ReadOnlyUser was reset again"
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_put_that_went_through_and_a_secret_that_cannot_be_read_again_leave_both_on_the_new_password():
    """The put stored the new password and its response was lost, and the secret cannot be read again: ReadOnlyUser
    keeps the new password, which is the one the secret holds."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures_after[("secretsmanager", "PutSecretValue")] = "ReadTimeoutError"
    world.failures[("secretsmanager", "GetSecretValue")] = [None, "ThrottlingException"]  # the second read fails
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(world.sent[0][1] == "Update failed: ReadTimeoutError",
               "the reason is not 'Update failed: ReadTimeoutError', the put's error")
    post.check(generated_password_ok(world.current) and in_step(world), "the directory and the secret are out of step")
    assert read_only_resets(world) == 1, "ReadOnlyUser was set back"
    output += repaired_by_the_next_update(world, passwords, admin)
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_failed_put_and_a_secret_that_cannot_be_read_again_are_repaired_by_the_next_update():
    """The put failed before its effect, and the secret cannot be read again: ReadOnlyUser keeps the new password,
    and the secret the admin password, which the update run again replaces."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures[("secretsmanager", "PutSecretValue")] = "InternalServiceError"
    world.failures[("secretsmanager", "GetSecretValue")] = [None, "ThrottlingException"]  # the second read fails
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(world.sent[0][1] == "Update failed: InternalServiceError",
               "the reason is not 'Update failed: InternalServiceError', the put's error")
    post.check(world.current == admin and generated_password_ok(world.users["ReadOnlyUser"]),
               "the secret changed, or ReadOnlyUser was set back")
    assert world.operations("secretsmanager").count(("GetSecretValue", None)) == 2
    assert read_only_resets(world) == 1, "ReadOnlyUser was set back"
    output += repaired_by_the_next_update(world, passwords, admin)
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_reset_whose_response_was_lost_is_repaired_by_the_next_update():
    """ReadOnlyUser's reset went through and its response was lost: the secret still holds the admin password, which
    the update run again replaces."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures_after[("ds", "ResetUserPassword", "ReadOnlyUser")] = "ReadTimeoutError"
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(world.sent[0][1] == "Update failed: ReadTimeoutError",
               "the reason is not 'Update failed: ReadTimeoutError'")
    post.check(world.current == admin and generated_password_ok(world.users["ReadOnlyUser"]),
               "the secret changed, or ReadOnlyUser kept the admin password")
    output += repaired_by_the_next_update(world, passwords, admin)
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


# One or two failed calls in the update of an earlier stack: (when, call, codes). "before": the call fails before its
# effect; "after": it has its effect and its response is lost. The codes are one per call, None for a call that works:
# [None, code] lets the first read (or reset) work and fails the second.
READ = ("secretsmanager", "GetSecretValue")
PUT = ("secretsmanager", "PutSecretValue")
RESET = ("ds", "ResetUserPassword", "ReadOnlyUser")
FAILED_CALLS = {
    "first-read": [("before", READ, ["ThrottlingException"])],
    "reset": [("before", RESET, ["InternalServiceError"])],
    "reset-response-lost": [("after", RESET, ["ReadTimeoutError"])],
    "put": [("before", PUT, ["InternalServiceError"])],
    "put-response-lost": [("after", PUT, ["ReadTimeoutError"])],
    "put-and-read-again": [("before", PUT, ["InternalServiceError"]), ("before", READ, [None, "ThrottlingException"])],
    "put-response-lost-and-read-again": [("after", PUT, ["ReadTimeoutError"]),
                                         ("before", READ, [None, "ThrottlingException"])],
    "put-and-set-back": [("before", PUT, ["InternalServiceError"]), ("before", RESET, [None, "InternalServiceError"])],
    "put-and-set-back-response-lost": [("before", PUT, ["InternalServiceError"]),
                                       ("after", RESET, [None, "ReadTimeoutError"])],
    "describe": [("before", ("secretsmanager", "DescribeSecret"), ["InternalServiceError"])],
    "label-removal": [("before", ("secretsmanager", "UpdateSecretVersionStage"), ["InternalServiceError"])],
}


@pytest.mark.parametrize("calls", list(FAILED_CALLS.values()), ids=list(FAILED_CALLS))
def test_whatever_fails_the_secret_holds_its_own_password_only_in_step_and_the_next_update_repairs_the_rest(calls):
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    for when, call, codes in calls:
        (world.failures if when == "before" else world.failures_after)[call] = list(codes)
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(holds_its_own_only_in_step(world, passwords),
               "the secret holds a password of its own that ReadOnlyUser does not have")
    output += repaired_by_the_next_update(world, passwords, admin)
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_an_error_that_carries_no_aws_response_is_reported_with_its_type():
    """botocore's timeouts and connection errors carry no AWS response (a ReadTimeoutError's is None): the function
    still answers CloudFormation, and the reason names the exception's type."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures[("secretsmanager", "PutSecretValue")] = "ReadTimeoutError"
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(world.sent[0][1] == "Update failed: ReadTimeoutError",
               "the reason is not 'Update failed: ReadTimeoutError'")
    post.check(world.current == admin and in_step(world), "the directory and the secret are out of step")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_directory_that_cannot_be_changed_leaves_both_as_they_were():
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures[("ds", "ResetUserPassword", "ReadOnlyUser")] = "InvalidPasswordException"
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(world.sent[0][1] == "Update failed: InvalidPasswordException",
               "the reason is not 'Update failed: InvalidPasswordException'")
    post.check(world.current == admin and in_step(world), "the directory or the secret changed")
    assert ("PutSecretValue", None) not in world.operations("secretsmanager")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_secret_that_cannot_be_read_leaves_both_as_they_were():
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures[("secretsmanager", "GetSecretValue")] = "AccessDeniedException"
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(world.sent[0][1] == "Update failed: AccessDeniedException",
               "the reason is not 'Update failed: AccessDeniedException'")
    post.check(world.current == admin and in_step(world), "the directory or the secret changed")
    assert read_only_resets(world) == 0
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_a_create_that_fails_reports_its_error_code_only():
    passwords, world = post.new_passwords(), created_world()
    world.failures[("ds", "ResetUserPassword", "ReadOnlyUser")] = "InvalidPasswordException"
    output = post.run(post.event("Create", post.post_properties(passwords)), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(world.sent[0][1] == "Create failed: InvalidPasswordException",
               "the reason is not 'Create failed: InvalidPasswordException'")
    post.check(world.current is None and world.stopped == [], "the failed create stored a password or went on")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


@pytest.mark.parametrize("operation", ["DescribeSecret", "UpdateSecretVersionStage"])
def test_a_label_that_cannot_be_removed_fails_with_both_in_step(operation):
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = earlier_world(admin)
    world.failures[("secretsmanager", operation)] = "InternalServiceError"
    output = post.run(upgrade_event(passwords, admin), world)
    assert post.statuses(world) == ["FAILED"]
    post.check(generated_password_ok(world.current) and in_step(world), "the directory and the secret are out of step")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)
    # The next update finishes it.
    world.failures.clear()
    properties = post.post_properties(passwords)
    post.run(post.event("Update", properties, properties), world)
    assert post.statuses(world)[-1] == "SUCCESS"
    held = admin in world.labelled_values()
    post.check(not held and in_step(world), "a label still reads the admin password, or the two are out of step")
