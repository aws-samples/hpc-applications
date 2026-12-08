"""What the Active Directory template's PostLambda writes to its log.

ParallelCluster/CloudFormation/HPC-ActiveDirectory.yaml gives its custom resource Post the passwords of the
template's password parameters, and PostLambda prints the event it receives, logs what it does, and makes
ReadOnlyUser's password. These tests run PostLambda's own code, as the template holds it, with stubs of boto3 and of
cfnresponse (the stub prints what the real one prints: the response body), through tests/ad_template_post.py. Each
event is built from the template's own Post properties, with a password made at random in memory for each password
parameter, so a property added to Post later is in the event too. No password may appear, whole or as an 8-character
piece, in anything the function prints or logs: not a parameter's, not ReadOnlyUser's (made by the function), and not
one an earlier version of the template gave (in OldResourceProperties on an update): on a create, an update, an update
back to an earlier version, a failure, and a delete.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_ad_template_postlambda_log.py -q
"""
from __future__ import annotations

import ad_template_post as post
import cfn_template as cfn

TEMPLATE = post.TEMPLATE


def every_password(world: post.World, *more: dict) -> set:
    return world.passwords() | {v for d in more for v in d.values()}


def test_post_is_given_each_password_under_a_key_the_mask_covers():
    """The premise of the other tests: each password parameter reaches the function only under keys whose names
    contain "password", which the function masks when it prints the event, and Post gets no read-only password."""
    properties = TEMPLATE["Resources"]["Post"]["Properties"]
    for parameter in post.password_parameters():
        keys = [k for k, v in properties.items() if parameter in cfn.refs(v)]
        assert keys, f"{parameter} does not reach Post"
        assert all("password" in k.lower() for k in keys), keys
    assert "ReadOnlyPassword" not in properties


def test_a_create_prints_no_password_and_does_its_work():
    passwords, world = post.new_passwords(), post.World()
    output = post.run(post.event("Create", post.post_properties(passwords)), world)
    post.assert_not_shown(every_password(world, passwords), output)
    assert "[REDACTED]" in output
    post.check(world.current is not None and world.users["ReadOnlyUser"] == world.current,
               "the directory and the secret are out of step")
    assert [user for op, user in world.operations("ds")] == ["ReadOnlyUser", "user000", "Admin"]
    post.check(world.users["Admin"] == passwords["AdminPassword"], "Admin does not have the admin password")
    assert world.stopped == [post.INSTANCE_ID]
    assert post.statuses(world) == ["SUCCESS"]


def test_an_update_of_an_earlier_stack_prints_no_password():
    """The update of a stack made from an earlier version: OldResourceProperties carry the admin password as
    AdminPassword, ReadOnlyPassword and UserPassword, and the function makes ReadOnlyUser a new password."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = post.World(users={name: admin for name in post.USERS}, secret=[admin])
    output = post.run(post.event("Update", post.post_properties(passwords), post.earlier_post_properties(admin)),
                      world)
    post.assert_not_shown(every_password(world, passwords), output)
    assert post.statuses(world) == ["SUCCESS"]


def test_an_update_prints_neither_the_new_nor_the_earlier_passwords():
    new, earlier = post.new_passwords(), post.new_passwords()
    world = post.World()
    post.run(post.event("Create", post.post_properties(earlier)), world)
    output = post.run(post.event("Update", post.post_properties(new), post.post_properties(earlier)), world)
    post.assert_not_shown(every_password(world, new, earlier), output)
    assert post.statuses(world) == ["SUCCESS", "SUCCESS"]


def test_an_update_back_to_an_earlier_version_prints_no_password():
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = post.World()
    post.run(post.event("Create", post.post_properties(passwords)), world)
    output = post.run(post.event("Update", post.earlier_post_properties(admin), post.post_properties(passwords)),
                      world)
    post.assert_not_shown(every_password(world, passwords), output)
    assert post.statuses(world) == ["SUCCESS", "SUCCESS"]


def test_a_failure_prints_no_password():
    """A secret that cannot be changed: the function sets ReadOnlyUser back and reports the error's code."""
    passwords = post.new_passwords()
    admin = passwords["AdminPassword"]
    world = post.World(users={name: admin for name in post.USERS}, secret=[admin])
    world.failures[("secretsmanager", "PutSecretValue")] = "InternalServiceError"
    output = post.run(post.event("Update", post.post_properties(passwords), post.earlier_post_properties(admin)),
                      world)
    post.assert_not_shown(every_password(world, passwords), output)
    assert post.statuses(world) == ["FAILED"]


def test_a_delete_prints_no_password():
    passwords, world = post.new_passwords(), post.World()
    post.run(post.event("Create", post.post_properties(passwords)), world)
    calls = len(world.calls)
    output = post.run(post.event("Delete", post.post_properties(passwords)), world)
    post.assert_not_shown(every_password(world, passwords), output)
    assert len(world.calls) == calls
    assert post.statuses(world) == ["SUCCESS", "SUCCESS"]


def test_a_password_key_is_masked_in_any_case_and_at_any_depth():
    """Keys that contain "password" in another case, and inside lists and dicts nested in the properties."""
    passwords = post.new_passwords()
    nested, listed, cased = (post.new_password() for _ in range(3))
    world = post.World()
    post.run(post.event("Create", post.post_properties(passwords)), world)
    properties = post.post_properties(passwords)
    properties["Extra"] = {"Users": [{"Name": "synthetic-user", "ServicePassword": listed},
                                     {"Nested": {"adminPASSWORD": nested}}],
                           "PASSWORD": cased}
    output = post.run(post.event("Update", properties, post.post_properties(passwords)), world)
    post.assert_not_shown(every_password(world, passwords) | {nested, listed, cased}, output)
    assert "synthetic-user" in output, "values under other keys are printed as before"


def test_no_other_function_is_given_a_password():
    """The template's other custom resources print or log their events as they are, so none of them may carry a
    password parameter; nor may any function's own configuration."""
    for parameter in post.password_parameters():
        for name, resource in TEMPLATE["Resources"].items():
            if resource.get("Type", "").startswith("Custom::") and name != "Post":
                assert parameter not in cfn.refs(resource.get("Properties", {})), (parameter, name)
        for name, function in cfn.resources(TEMPLATE, "AWS::Lambda::Function").items():
            assert parameter not in cfn.refs(function.get("Properties", {})), (parameter, name)
