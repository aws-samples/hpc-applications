"""Read the repository's CloudFormation templates for the stub tests.

`load(path)` parses a template with its short-form intrinsic functions (`!Ref`, `!Sub`, `!GetAtt`, ...), each read as
the long form, a one-key dict: `!Ref X` is {"Ref": "X"}, `!GetAtt A.B` is {"Fn::GetAtt": ["A", "B"]}, `!Sub ...` is
{"Fn::Sub": ...}. `resources(template, type)` gives the resources of one type, by logical id. `refs(value)` gives every
resource or parameter that a value refers to, through Ref, Fn::GetAtt and the variables of Fn::Sub, so a test can ask
which resources use a parameter.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]


class _Loader(yaml.SafeLoader):
    """A safe loader that reads CloudFormation's short-form tags."""


def _intrinsic(loader: _Loader, suffix: str, node: yaml.Node) -> dict:
    name = "Ref" if suffix == "Ref" else f"Fn::{suffix}"
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
        if suffix == "GetAtt":
            value = value.split(".", 1)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    return {name: value}


_Loader.add_multi_constructor("!", _intrinsic)


def load(path: Path) -> dict:
    loader = _Loader(Path(path).read_text())  # _Loader is a SafeLoader subclass
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()


def templates() -> list[Path]:
    """Every CloudFormation template in the repository: the YAML files with a Resources section."""
    found = []
    for path in sorted(REPO.rglob("*.yaml")) + sorted(REPO.rglob("*.yml")):
        if ".git" in path.parts or "tests" in path.parts:
            continue
        try:
            template = load(path)
        except yaml.YAMLError:
            continue
        if isinstance(template, dict) and "AWSTemplateFormatVersion" in template and "Resources" in template:
            found.append(path)
    return found


def resources(template: dict, resource_type: str) -> dict:
    return {name: r for name, r in template["Resources"].items() if r.get("Type") == resource_type}


_SUB_VARIABLE = re.compile(r"\$\{([^!}][^}]*)\}")


def refs(value) -> set[str]:
    """The names that `value` refers to through Ref, Fn::GetAtt and Fn::Sub (its ${Name} and ${Name.Attr} variables
    that its own variable map does not define, and the values of that map), at any depth. Pseudo parameters
    (AWS::...) are left out."""
    found: set[str] = set()
    if isinstance(value, dict):
        if set(value) == {"Ref"}:
            found.add(value["Ref"])
        elif set(value) == {"Fn::GetAtt"}:
            target = value["Fn::GetAtt"]
            found.add(target[0] if isinstance(target, list) else str(target).split(".", 1)[0])
        elif set(value) == {"Fn::Sub"}:
            sub = value["Fn::Sub"]
            text, variables = (sub[0], sub[1]) if isinstance(sub, list) else (sub, {})
            for name in _SUB_VARIABLE.findall(text):
                if name.split(".", 1)[0] not in variables:
                    found.add(name.split(".", 1)[0])
            found |= refs(variables)
        else:
            for v in value.values():
                found |= refs(v)
    elif isinstance(value, list):
        for v in value:
            found |= refs(v)
    return {name for name in found if not name.startswith("AWS::")}
