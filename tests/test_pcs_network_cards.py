"""The network interfaces of the PCS templates' launch templates, one network card at a time.
PCS/CloudFormation/eu-north-1.x86.pcs.yaml and us-east-2.x86.pcs.yaml (one file, kept byte for byte equal:
tests/test_node_access.py) give the hpc8a, hpc7a and hpc6id node groups PCSComputeLaunchTemplateHpc8a, with an EFA
interface on network card 0 and one on network card 1, and the hpc6a group PCSComputeLaunchTemplate, with one EFA
interface. AWS PCS checks a node group's launch template when it creates the group. EC2 takes the interface on
hpc6id.32xlarge's network card 1 at device index 0 only, and takes device index 0 on network card 1 for the hpc8a and
hpc7a types too, so on each network card the device indices start at 0 and are distinct.
Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_pcs_network_cards.py -q
"""
from __future__ import annotations
import pytest
import cfn_template as cfn
PCS_TEMPLATES = sorted((cfn.REPO / "PCS" / "CloudFormation").glob("*.pcs.yaml"))
def cards(interfaces) -> dict[int, list[int]]:
    """The device indices of each network card (the card index defaults to 0)."""
    found: dict[int, list[int]] = {}
    for interface in interfaces:
        found.setdefault(interface.get("NetworkCardIndex", 0), []).append(interface["DeviceIndex"])
    return found
@pytest.mark.parametrize("path", PCS_TEMPLATES, ids=[p.name for p in PCS_TEMPLATES])
def test_the_device_indices_on_each_network_card_start_at_0_and_are_distinct(path):
    templates = cfn.resources(cfn.load(path), "AWS::EC2::LaunchTemplate")
    with_interfaces = {name: cards(t["Properties"]["LaunchTemplateData"]["NetworkInterfaces"])
                       for name, t in templates.items()
                       if "NetworkInterfaces" in t["Properties"]["LaunchTemplateData"]}
    assert sorted(with_interfaces) == ["PCSComputeLaunchTemplate", "PCSComputeLaunchTemplateHpc8a"]
    assert with_interfaces["PCSComputeLaunchTemplateHpc8a"] == {0: [0], 1: [0]}
    for name, by_card in with_interfaces.items():
        for card, indices in by_card.items():
            assert sorted(indices) == list(range(len(indices))), (name, card, indices)
