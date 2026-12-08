"""user000's password in the Active Directory template and the two full-stack templates that nest it.

ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml takes user000's password as a parameter of its own,
UserPassword: NoEcho, with no default, and the same length and pattern as AdminPassword. Post gives it to PostLambda,
which sets it for user000 on a create, and on an update only when UserPassword changed, so a password that user000 set
for itself is kept by any other update. On an update it is set first, so a UserPassword that the directory refuses
fails the update before ReadOnlyUser and its secret change. us-east-2.x86.full-stack.pc.yaml and
eu-north-1.x86.full-stack.pc.yaml take the same parameter, list it with the Active Directory parameters, and pass it to
the nested Active Directory stack; their AdminPassword is the directory's admin password only.

The behaviour is checked by running PostLambda's own code from the template with a stub directory and secret
(tests/ad_template_post.py).

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_ad_template_user000_password.py -q
"""
from __future__ import annotations

import pytest

import ad_template_post as post
import cfn_template as cfn

AD = post.TEMPLATE
CLOUDFORMATION = cfn.REPO / "ParallelCluster" / "CloudFormation"
FULL_STACK = sorted(CLOUDFORMATION.glob("*.full-stack.pc.yaml"))
TEMPLATES = [post.TEMPLATE_PATH, *FULL_STACK]
CONSTRAINTS = ("Type", "MinLength", "MaxLength", "AllowedPattern")


def test_there_are_two_full_stack_templates():
    assert [p.name for p in FULL_STACK] == ["eu-north-1.x86.full-stack.pc.yaml", "us-east-2.x86.full-stack.pc.yaml"]


@pytest.mark.parametrize("path", TEMPLATES, ids=[p.name for p in TEMPLATES])
def test_user000s_password_is_a_noecho_parameter_with_no_default(path):
    parameters = cfn.load(path)["Parameters"]
    user, admin = parameters["UserPassword"], parameters["AdminPassword"]
    assert user.get("NoEcho") is True
    assert "Default" not in user
    assert {k: user.get(k) for k in CONSTRAINTS} == {k: admin.get(k) for k in CONSTRAINTS}


@pytest.mark.parametrize("path", TEMPLATES, ids=[p.name for p in TEMPLATES])
def test_every_password_parameter_is_noecho_with_no_default(path):
    template = cfn.load(path)
    names = post.password_parameters(template)
    assert names, "the template has no password parameter"
    for name in names:
        assert template["Parameters"][name].get("NoEcho") is True, name
        assert "Default" not in template["Parameters"][name], name


def test_post_gives_user000_its_own_parameter():
    properties = AD["Resources"]["Post"]["Properties"]
    assert properties["UserPassword"] == {"Ref": "UserPassword"}
    assert properties["AdminPassword"] == {"Ref": "AdminPassword"}
    users = sorted(name for name, resource in AD["Resources"].items() if "UserPassword" in cfn.refs(resource))
    assert users == ["Post"], users
    for name, output in AD.get("Outputs", {}).items():
        assert "UserPassword" not in cfn.refs(output), name


@pytest.mark.parametrize("path", FULL_STACK, ids=[p.name for p in FULL_STACK])
def test_the_full_stack_template_passes_each_password_to_the_ad_stack_only(path):
    template = cfn.load(path)
    stack = template["Resources"]["HPCActiveDirectoryStack"]["Properties"]
    assert stack["TemplateURL"].endswith("/HPC-ActiveDirectory.yaml")
    assert stack["Parameters"]["UserPassword"] == {"Ref": "UserPassword"}
    assert stack["Parameters"]["AdminPassword"] == {"Ref": "AdminPassword"}
    for parameter in ("UserPassword", "AdminPassword"):
        users = sorted(name for name, resource in template["Resources"].items() if parameter in cfn.refs(resource))
        assert users == ["HPCActiveDirectoryStack"], (parameter, users)
        for name, output in template.get("Outputs", {}).items():
            assert parameter not in cfn.refs(output), (parameter, name)


@pytest.mark.parametrize("path", FULL_STACK, ids=[p.name for p in FULL_STACK])
def test_the_full_stack_template_gives_the_ad_stack_every_parameter_it_needs(path):
    stack = cfn.load(path)["Resources"]["HPCActiveDirectoryStack"]["Properties"]["Parameters"]
    required = {name for name, p in AD["Parameters"].items() if "Default" not in p}
    assert required <= set(stack), sorted(required - set(stack))
    assert set(stack) <= set(AD["Parameters"]), sorted(set(stack) - set(AD["Parameters"]))


@pytest.mark.parametrize("path", FULL_STACK, ids=[p.name for p in FULL_STACK])
def test_the_full_stack_template_lists_and_labels_the_parameter(path):
    template = cfn.load(path)
    interface = template["Metadata"]["AWS::CloudFormation::Interface"]
    groups = {g["Label"]["default"]: g["Parameters"] for g in interface["ParameterGroups"]}
    assert groups["Active Directory"] == ["DomainName", "AdminPassword", "UserPassword"]
    assert interface["ParameterLabels"]["UserPassword"]["default"]
    assert "seeded" not in template["Parameters"]["AdminPassword"]["Description"]


# --- What PostLambda does with it ---------------------------------------------------------------------------------

def test_a_create_gives_user000_its_own_password():
    passwords, world = post.new_passwords(), post.World()
    output = post.run(post.event("Create", post.post_properties(passwords)), world)
    assert post.statuses(world) == ["SUCCESS"]
    post.check(world.users["user000"] == passwords["UserPassword"] != passwords["AdminPassword"],
               "user000 does not have its own password")
    post.check(world.users["Admin"] == passwords["AdminPassword"], "Admin does not have the admin password")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_an_update_of_an_earlier_stack_gives_user000_its_own_password():
    """A stack made from an earlier version of the template: user000 has the admin password."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = post.World(users={name: admin for name in post.USERS}, secret=[admin])
    e = post.event("Update", post.post_properties(passwords), post.earlier_post_properties(admin))
    output = post.run(e, world)
    assert post.statuses(world) == ["SUCCESS"]
    post.check(world.users["user000"] == passwords["UserPassword"], "user000 does not have its own password")
    post.check(world.users["Admin"] == admin, "Admin's password changed")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_an_update_that_changes_the_parameter_gives_user000_the_new_password():
    earlier, world = post.new_passwords(), post.World()
    post.run(post.event("Create", post.post_properties(earlier)), world)
    new = {**earlier, "UserPassword": post.new_password()}
    output = post.run(post.event("Update", post.post_properties(new), post.post_properties(earlier)), world)
    assert post.statuses(world) == ["SUCCESS", "SUCCESS"]
    post.check(world.users["user000"] == new["UserPassword"], "user000 does not have the new password")
    post.assert_not_shown(world.passwords() | set(earlier.values()) | set(new.values()), output)


def test_an_update_that_keeps_the_parameter_keeps_user000s_own_password():
    """user000 set a password for itself; an update that leaves UserPassword as it was does not reset it."""
    passwords, world = post.new_passwords(), post.World()
    post.run(post.event("Create", post.post_properties(passwords)), world)
    own = post.new_password()
    world.users["user000"] = own
    calls = len(world.calls)
    properties = post.post_properties(passwords)
    output = post.run(post.event("Update", properties, properties), world)
    assert post.statuses(world) == ["SUCCESS", "SUCCESS"]
    post.check(world.users["user000"] == own, "user000's own password was reset")
    assert ("ds", "ResetUserPassword", "user000") not in world.calls[calls:]
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


def test_an_update_back_to_an_earlier_version_leaves_user000_as_it_is():
    passwords, world = post.new_passwords(), post.World()
    post.run(post.event("Create", post.post_properties(passwords)), world)
    admin = passwords["AdminPassword"]
    output = post.run(post.event("Update", post.earlier_post_properties(admin), post.post_properties(passwords)),
                      world)
    assert post.statuses(world) == ["SUCCESS", "SUCCESS"]
    post.check(world.users["user000"] == passwords["UserPassword"], "user000's password changed")
    post.assert_not_shown(world.passwords() | set(passwords.values()), output)


@pytest.mark.parametrize("stack", ["earlier-version", "this-version"])
def test_a_user000_password_the_directory_refuses_fails_the_update_before_read_only_user_changes(stack):
    """On an update, user000's password is set first, so a UserPassword that the directory refuses (one that contains
    user000, for example) fails the update before ReadOnlyUser and its secret change: on a stack made from an earlier
    version of the template, which would otherwise give them a new password, and on one made from this version."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    if stack == "earlier-version":
        world = post.World(users={name: admin for name in post.USERS}, secret=[admin])
        new, old = passwords, post.earlier_post_properties(admin)
    else:
        world = post.World()
        post.run(post.event("Create", post.post_properties(passwords)), world)
        new, old = {**passwords, "UserPassword": post.new_password()}, post.post_properties(passwords)
    before = (world.users["ReadOnlyUser"], dict(world.versions), dict(world.labels))
    calls = len(world.calls)
    world.failures[("ds", "ResetUserPassword", "user000")] = "InvalidPasswordException"
    output = post.run(post.event("Update", post.post_properties(new), old), world)
    assert post.statuses(world)[-1] == "FAILED"
    post.check(world.sent[-1][1] == "Update failed: InvalidPasswordException",
               "the reason is not 'Update failed: InvalidPasswordException'")
    post.check((world.users["ReadOnlyUser"], dict(world.versions), dict(world.labels)) == before,
               "ReadOnlyUser or its secret changed")
    assert world.calls[calls:] == [("ds", "ResetUserPassword", "user000")], "another call came first or followed"
    post.assert_not_shown(world.passwords() | set(passwords.values()) | set(new.values()), output)
