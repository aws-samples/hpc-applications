"""The Benchmark results form offers every application that has a recorder, NAMD included.

The form's Application menu lists the applications that the recorder guide says recorders are available for, one per
recorder under apps/, in alphabetical order, and an answer stays required.

These tests read .github/ISSUE_TEMPLATE/benchmark-results.yml, apps/BENCHMARK-RECORDERS.md and the list of recorders
(apps/*/dynamodb/record-benchmark.sh) only.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_results_form_namd.py -q
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
FORM = REPO / ".github" / "ISSUE_TEMPLATE" / "benchmark-results.yml"
GUIDE = REPO / "apps" / "BENCHMARK-RECORDERS.md"


def menu() -> dict:
    form = yaml.safe_load(FORM.read_text())
    menus = [item for item in form["body"] if item.get("type") == "dropdown" and item.get("id") == "application"]
    assert len(menus) == 1, menus
    return menus[0]


def options() -> list[str]:
    return menu()["attributes"]["options"]


def guide_applications() -> list[str]:
    """The applications the guide's "Recorders are available for" sentence lists."""
    text = re.sub(r"\s+", " ", GUIDE.read_text())
    listed = re.search(r"Recorders are available for: \*\*(.+?)\*\*\.", text).group(1)
    return [name.strip() for name in listed.split(",")]


def test_namd_is_an_option():
    assert "NAMD" in options()


def test_the_options_are_the_applications_the_guide_lists():
    assert sorted(options()) == sorted(guide_applications())


def test_one_option_per_recorder():
    recorders = sorted(REPO.glob("apps/*/dynamodb/record-benchmark.sh"))
    assert len(options()) == len(set(options())) == len(recorders)


def test_the_options_are_in_alphabetical_order():
    assert options() == sorted(options(), key=str.casefold)


def test_the_menu_stays_required():
    assert menu()["validations"]["required"] is True
