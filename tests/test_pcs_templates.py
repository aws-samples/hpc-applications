"""The PCS cluster templates' nested AMI stack: a template that the upload workflow publishes, nested as CloudFormation
takes it.
With CustomAmi set to AUTO, PCS/CloudFormation/eu-north-1.x86.pcs.yaml and us-east-2.x86.pcs.yaml (one file, kept
byte for byte equal: tests/test_node_access.py) nest create-pcs-image.yaml, the EC2 Image Builder template, from the
bucket that holds the templates of the Launch links. The upload workflow (.github/workflows/main.yml) copies two
directories to the root of that bucket: the one its SOURCE_DIR secret names, ParallelCluster/CloudFormation, which
holds the ParallelCluster templates and the templates they nest, and PCS/CloudFormation. So every template nested from
that bucket sits at the root of one of the two, and the outputs a parent reads from a nested stack are outputs of the
nested template. A nested stack (AWS::CloudFormation::Stack) takes NotificationARNs, Parameters, Tags, TemplateURL and
TimeoutInMinutes, and no Capabilities: the capabilities acknowledged for the parent stack cover the stacks it nests.
The cluster runs the Slurm version of its SlurmVersion parameter: 26.05 by default, or 25.11, the versions AWS PCS
creates clusters with. The AMI template takes the same values, and the cluster passes its own, so that an AUTO AMI
holds the cluster's version: its installer, PATH, MANPATH and ld.so lines name ${SlurmVersion}, never a fixed version.
EC2 Image Builder names take no dots, so the component and recipe names carry the version in a dashed form (26-05),
from the SlurmVersions mapping; a change of version then makes new ones beside the old names.
Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_pcs_templates.py -q
"""
from __future__ import annotations
import re
from pathlib import Path
import pytest
import cfn_template as cfn
BUCKET = "https://hpc-applications-best-practice.s3.eu-west-1.amazonaws.com/"
WORKFLOW = cfn.REPO / ".github" / "workflows" / "main.yml"
PCS = cfn.REPO / "PCS" / "CloudFormation"
UPLOADED = [cfn.REPO / "ParallelCluster" / "CloudFormation", PCS]
PCS_TEMPLATES = sorted(PCS.glob("*.pcs.yaml"))
AMI_TEMPLATE = PCS / "create-pcs-image.yaml"
STACK_PROPERTIES = {"NotificationARNs", "Parameters", "Tags", "TemplateURL", "TimeoutInMinutes"}
SLURM_VERSIONS = ["25.11", "26.05"]
SLURM_DEFAULT = "26.05"
DASHED = {"Fn::FindInMap": ["SlurmVersions", {"Ref": "SlurmVersion"}, "dashed"]}
def nested_stacks():
    """(parent, logical id, properties) of every nested stack in the two uploaded directories' templates."""
    for directory in UPLOADED:
        for path in sorted(directory.glob("*.yaml")):
            for name, stack in cfn.resources(cfn.load(path), "AWS::CloudFormation::Stack").items():
                yield path, name, stack.get("Properties", {})
def published(url) -> Path | None:
    """The file of the repository that a nested TemplateURL of the bucket names, or None."""
    if not isinstance(url, str) or not url.startswith(BUCKET):
        return None
    for directory in UPLOADED:
        if (directory / url[len(BUCKET):]).is_file():
            return directory / url[len(BUCKET):]
    return None
def get_atts(value):
    if isinstance(value, dict):
        if set(value) == {"Fn::GetAtt"}:
            yield value
        else:
            for v in value.values():
                yield from get_atts(v)
    elif isinstance(value, list):
        for v in value:
            yield from get_atts(v)
def test_every_template_nested_from_the_bucket_is_one_the_workflow_uploads():
    workflow = WORKFLOW.read_text()
    assert workflow.count("SOURCE_DIR: ${{ secrets.SOURCE_DIR }}") == 1
    assert workflow.count("SOURCE_DIR: 'PCS/CloudFormation'") == 1
    nested = [(path.name, name, properties["TemplateURL"]) for path, name, properties in nested_stacks()
              if isinstance(properties["TemplateURL"], str) and properties["TemplateURL"].startswith(BUCKET)]
    assert {url[len(BUCKET):] for _, _, url in nested} >= {
        "HPC-Networking.yaml", "HPC-Storage.yaml", "HPC-Storage-OpenZFS.yaml", "HPC-ActiveDirectory.yaml",
        "create-pcs-image.yaml"}
    assert [(parent, name, url) for parent, name, url in nested if published(url) is None] == []
def test_the_ami_template_sits_beside_the_cluster_templates():
    assert AMI_TEMPLATE.is_file()
    assert sorted(p.name for p in (cfn.REPO / "PCS" / "ami").iterdir()) == ["README.md"]
    for path in PCS_TEMPLATES:
        stack = cfn.load(path)["Resources"]["HPCAmiStack"]
        assert stack["Condition"] == "BuildAmi"
        assert published(stack["Properties"]["TemplateURL"]) == AMI_TEMPLATE
def test_no_nested_stack_sets_a_property_cloudformation_does_not_take():
    extra = [(str(path.relative_to(cfn.REPO)), name, sorted(set(stack.get("Properties", {})) - STACK_PROPERTIES))
             for path in cfn.templates()
             for name, stack in cfn.resources(cfn.load(path), "AWS::CloudFormation::Stack").items()]
    assert [entry for entry in extra if entry[2]] == []
def test_a_nested_stack_gets_the_parameters_its_template_declares_and_needs():
    checked = 0
    for path, name, properties in nested_stacks():
        nested = published(properties["TemplateURL"])
        if nested is None:
            continue
        declared = cfn.load(nested).get("Parameters", {})
        passed = set(properties.get("Parameters", {}))
        required = {p for p, spec in declared.items() if "Default" not in spec}
        assert passed <= set(declared), (path.name, name, sorted(passed - set(declared)))
        assert required <= passed, (path.name, name, sorted(required - passed))
        checked += 1
    assert checked == sum(1 for _, _, p in nested_stacks()
                          if isinstance(p["TemplateURL"], str) and p["TemplateURL"].startswith(BUCKET))
def test_the_outputs_a_cluster_reads_from_the_ami_stack_are_the_ami_templates():
    outputs = set(cfn.load(AMI_TEMPLATE)["Outputs"])
    for path in PCS_TEMPLATES:
        read = {value["Fn::GetAtt"][1].split(".", 1)[1] for value in get_atts(cfn.load(path)["Resources"])
                if value["Fn::GetAtt"][0] == "HPCAmiStack"}
        assert read == {"AmiId"}
        assert read <= outputs
# --- The Slurm version: the cluster's, and the AMI's ------------------------------------------------------------------
def ids(paths) -> list[str]:
    return [p.name for p in paths]
@pytest.mark.parametrize("path", PCS_TEMPLATES, ids=ids(PCS_TEMPLATES))
def test_the_cluster_takes_the_slurm_versions_aws_pcs_creates_clusters_with(path):
    template = cfn.load(path)
    parameter = template["Parameters"]["SlurmVersion"]
    assert parameter["Type"] == "String"
    assert parameter["AllowedValues"] == SLURM_VERSIONS
    assert parameter["Default"] == SLURM_DEFAULT
    assert template["Resources"]["PCSCluster"]["Properties"]["Scheduler"] == {
        "Type": "SLURM", "Version": {"Ref": "SlurmVersion"}}
@pytest.mark.parametrize("path", PCS_TEMPLATES, ids=ids(PCS_TEMPLATES))
def test_the_cluster_passes_its_slurm_version_to_the_ami_stack(path):
    stack = cfn.load(path)["Resources"]["HPCAmiStack"]["Properties"]
    assert stack["Parameters"] == {"SlurmVersion": {"Ref": "SlurmVersion"}}
def test_the_ami_template_takes_the_cluster_templates_slurm_versions():
    ami = cfn.load(AMI_TEMPLATE)
    parameter = ami["Parameters"]["SlurmVersion"]
    assert parameter["Type"] == "String"
    assert parameter["AllowedValues"] == SLURM_VERSIONS
    assert parameter["Default"] == SLURM_DEFAULT
    assert ami["Mappings"]["SlurmVersions"] == {v: {"dashed": v.replace(".", "-")} for v in SLURM_VERSIONS}
def test_the_ami_installs_the_slurm_version_it_is_given_and_puts_it_on_the_paths():
    component = cfn.load(AMI_TEMPLATE)["Resources"]["PcsAgentSlurmComponent"]["Properties"]
    data = component["Data"]["Fn::Sub"]
    assert isinstance(data, str)
    lines = [line.strip() for line in data.splitlines()]
    installer = [line for line in lines if "aws-pcs-slurm" in line]
    paths = [line for line in lines if "/opt/aws/pcs/scheduler/" in line]
    assert len(installer) == 4 and len(paths) == 3
    assert "aws-pcs-slurm-${SlurmVersion}-installer-latest.tar.gz" in installer[0]
    assert "- cd aws-pcs-slurm-${SlurmVersion}-installer" in installer
    for line in paths:
        assert "/opt/aws/pcs/scheduler/slurm-${SlurmVersion}/" in line
    assert re.findall(r"\d+\.\d+", " ".join(installer + paths)) == []
def test_the_image_builder_names_carry_the_slurm_version():
    resources = cfn.load(AMI_TEMPLATE)["Resources"]
    component = resources["PcsAgentSlurmComponent"]["Properties"]["Name"]["Fn::Sub"]
    recipe = resources["PCSImageRecipe"]["Properties"]["Name"]["Fn::Sub"]
    assert component == ["PcsAgentSlurm-${SlurmDashed}-${AWS::StackName}", {"SlurmDashed": DASHED}]
    assert recipe == ["pcs-ami-intelmpi-${Distro}-${Architecture}-slurm-${SlurmDashed}-${AWS::StackName}",
                      {"SlurmDashed": DASHED}]
    for name in ("PCSInfrastructureConfiguration", "PCSDistributionConfiguration"):
        assert resources[name]["Properties"]["Name"] == {"Fn::GetAtt": ["PCSImageRecipe", "Name"]}
    ami = resources["PCSDistributionConfiguration"]["Properties"]["Distributions"][0]["AmiDistributionConfiguration"]
    assert "-slurm-${SlurmVersion} " in ami["Name"]["Fn::Sub"]
    assert "Slurm ${SlurmVersion}" in ami["Description"]["Fn::Sub"]
    for version in SLURM_VERSIONS:
        assert "." not in cfn.load(AMI_TEMPLATE)["Mappings"]["SlurmVersions"][version]["dashed"]
