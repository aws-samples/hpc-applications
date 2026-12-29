"""YAML is read only with PyYAML's safe loaders.

tests/cfn_template.py reads the CloudFormation templates with a SafeLoader subclass that knows the short-form
intrinsic functions (`!Ref`, `!GetAtt`, `!Sub`, ...). These tests check three things:

- no Python file in the repository calls `yaml.load`, `yaml.load_all`, `yaml.unsafe_load` or `yaml.full_load`, or
  names one of PyYAML's loaders that construct Python objects (`Loader`, `UnsafeLoader`, `FullLoader` and their C
  versions), and no shell script calls one of those functions;
- a template with a `!!python/...` tag is refused, so reading a template never runs code;
- every short-form intrinsic function still loads as its long form, `!GetAtt` with a dotted name included.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_yaml_safe_load.py -q
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
import yaml

import cfn_template as cfn

UNSAFE_CALLS = {"load", "load_all", "unsafe_load", "unsafe_load_all", "full_load", "full_load_all"}
UNSAFE_LOADERS = {"Loader", "UnsafeLoader", "FullLoader", "CLoader", "CUnsafeLoader", "CFullLoader"}
SHELL_SUFFIXES = {".sh", ".bash", ".sbatch"}
SHELL_CALL = re.compile(r"\byaml\.(?:" + "|".join(sorted(UNSAFE_CALLS)) + r")\s*\(")
SKIPPED_PARTS = {".git", ".venv", "venv", "node_modules", "__pycache__"}


def repository_files(suffixes: set[str]) -> list[Path]:
    return sorted(path for path in cfn.REPO.rglob("*")
                  if path.suffix in suffixes and path.is_file() and not SKIPPED_PARTS & set(path.parts))


def unsafe_uses(source: str) -> list[str]:
    """Every call of an unsafe PyYAML function, and every reference to an unsafe loader, in Python source."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "yaml":
            if node.attr in UNSAFE_CALLS | UNSAFE_LOADERS:
                found.append(f"line {node.lineno}: yaml.{node.attr}")
        elif isinstance(node, ast.ImportFrom) and node.module == "yaml":
            for alias in node.names:
                if alias.name in UNSAFE_CALLS | UNSAFE_LOADERS:
                    found.append(f"line {node.lineno}: from yaml import {alias.name}")
    return found


@pytest.mark.parametrize("source, expected", [
    ("import yaml\nyaml.load(text, Loader=MyLoader)\n", ["line 2: yaml.load"]),
    ("import yaml\nyaml.unsafe_load(text)\n", ["line 2: yaml.unsafe_load"]),
    ("import yaml\nclass L(yaml.FullLoader):\n    pass\n", ["line 2: yaml.FullLoader"]),
    ("from yaml import UnsafeLoader\n", ["line 1: from yaml import UnsafeLoader"]),
    ("import yaml\nyaml.safe_load(text)\nclass L(yaml.SafeLoader):\n    pass\n", []),
])
def test_the_scan_finds_what_it_looks_for(source, expected):
    assert unsafe_uses(source) == expected


def test_no_python_file_loads_yaml_unsafely():
    found = {}
    for path in repository_files({".py"}):
        uses = unsafe_uses(path.read_text(encoding="utf-8"))
        if uses:
            found[str(path.relative_to(cfn.REPO))] = uses
    assert found == {}


def test_no_shell_script_loads_yaml_unsafely():
    found = [str(path.relative_to(cfn.REPO)) for path in repository_files(SHELL_SUFFIXES)
             if SHELL_CALL.search(path.read_text(encoding="utf-8", errors="replace"))]
    assert found == []


@pytest.mark.parametrize("tag", [
    "!!python/object/apply:os.getcwd []",
    "!!python/object/new:os.getcwd []",
    "!!python/name:os.getcwd",
    "!!python/module:os",
])
def test_a_python_tag_is_refused(tmp_path, tag):
    path = tmp_path / "template.yaml"
    path.write_text(f"AWSTemplateFormatVersion: '2010-09-09'\nResources:\n  R:\n    Type: AWS::X::Y\n"
                    f"    Properties:\n      Value: {tag}\n")
    with pytest.raises(yaml.constructor.ConstructorError):
        cfn.load(path)


SHORT_FORMS = {
    "!Ref P": {"Ref": "P"},
    "!GetAtt Bucket.Arn": {"Fn::GetAtt": ["Bucket", "Arn"]},
    "!GetAtt Stack.Outputs.VpcId": {"Fn::GetAtt": ["Stack", "Outputs.VpcId"]},
    "!GetAtt [Bucket, Arn]": {"Fn::GetAtt": ["Bucket", "Arn"]},
    "!Sub '${AWS::StackName}-${P}'": {"Fn::Sub": "${AWS::StackName}-${P}"},
    "!Sub ['${A}-x', {A: !Ref P}]": {"Fn::Sub": ["${A}-x", {"A": {"Ref": "P"}}]},
    "!If [A, !Ref P, !Ref 'AWS::NoValue']": {"Fn::If": ["A", {"Ref": "P"}, {"Ref": "AWS::NoValue"}]},
    "!Join ['-', [a, !Ref P]]": {"Fn::Join": ["-", ["a", {"Ref": "P"}]]},
    "!Equals [!Ref P, 'yes']": {"Fn::Equals": [{"Ref": "P"}, "yes"]},
    "!Not [!Condition A]": {"Fn::Not": [{"Fn::Condition": "A"}]},
    "!And [!Condition A, !Condition B]": {"Fn::And": [{"Fn::Condition": "A"}, {"Fn::Condition": "B"}]},
    "!Or [!Condition A, !Condition B]": {"Fn::Or": [{"Fn::Condition": "A"}, {"Fn::Condition": "B"}]},
    "!Select [0, !Split [',', 'a,b']]": {"Fn::Select": [0, {"Fn::Split": [",", "a,b"]}]},
    "!FindInMap [M, !Ref 'AWS::Region', K]": {"Fn::FindInMap": ["M", {"Ref": "AWS::Region"}, "K"]},
    "!ImportValue Shared-VpcId": {"Fn::ImportValue": "Shared-VpcId"},
    "!Base64 'echo hi'": {"Fn::Base64": "echo hi"},
    "!GetAZs ''": {"Fn::GetAZs": ""},
    "!Cidr [10.0.0.0/16, 4, 8]": {"Fn::Cidr": ["10.0.0.0/16", 4, 8]},
    "!Transform {Name: 'AWS::Include', Parameters: {Location: 's3://b/k'}}":
        {"Fn::Transform": {"Name": "AWS::Include", "Parameters": {"Location": "s3://b/k"}}},
}


@pytest.mark.parametrize("short_form", sorted(SHORT_FORMS))
def test_every_short_form_still_loads(tmp_path, short_form):
    path = tmp_path / "template.yaml"
    path.write_text(f"Value: {short_form}\n")
    assert cfn.load(path) == {"Value": SHORT_FORMS[short_form]}


def test_every_template_still_loads():
    templates = cfn.templates()
    assert len(templates) >= 13
    for path in templates:
        assert "Resources" in cfn.load(path), path
