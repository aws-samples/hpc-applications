"""The Benchmark results form and the recorder guide say what to do about something attached or pasted by mistake.

Editing an issue does not remove what it held: GitHub keeps the earlier text in the issue's edit history. The form's
notice and the guide say how its author deletes that text from the history (edited, then Options, then Delete revision
from history), and to ask the maintainers to have it removed when it was in the issue's first text, or when a revision
cannot be deleted. A file attached to an issue is stored apart from it, at its own link, so none of those steps
necessarily deletes the file (GitHub's "About anonymized URLs"): both texts say so, and to ask GitHub Support, or the
maintainers, to have the attachment deleted.

These tests read .github/ISSUE_TEMPLATE/benchmark-results.yml and apps/BENCHMARK-RECORDERS.md only.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_results_form_remedy.py -q
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
FORM = REPO / ".github" / "ISSUE_TEMPLATE" / "benchmark-results.yml"
GUIDE = REPO / "apps" / "BENCHMARK-RECORDERS.md"
STEPS = ("Edit it out, then delete it from that history: choose **edited** at the top of the issue's text, "
         "select each edit that shows it, then **Options** and **Delete revision from history** (an issue's "
         "author can).")
FIRST_TEXT = ("If it was in the issue's first text, or a revision cannot be deleted, ask the maintainers in a "
              "comment to have it removed, without repeating what it was.")
# Neither text asks for the issue itself to be removed: an organization may not let its issues be deleted, while
# the maintainers can always edit an issue and delete its revisions.
REMOVE_THE_ISSUE = re.compile(r"\b(?:remove|delete) the issue\b")
HISTORY = "GitHub keeps the earlier text in the issue's edit history, which anyone can open."
FILE_STAYS = ("A file you attached is stored apart from the issue, at its own link, where anyone who has the link can "
              "open it without signing in. Editing it out, deleting a revision or deleting the issue does not "
              "necessarily delete the file.")
SUPPORT = ("So also ask GitHub Support, through its [support portal](https://support.github.com), to delete the "
           "attachment, or ask the maintainers in a comment to have it removed, without repeating what it was.")


def flat(text: str) -> str:
    """The text with every run of white space, line breaks included, as one space."""
    return re.sub(r"\s+", " ", text)


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value)


def form_text() -> str:
    """Every text of the form, as one line."""
    return flat(" ".join(strings(yaml.safe_load(FORM.read_text()))))


def says_an_attached_file_stays(text: str) -> None:
    """The text says that an attached file stays at its own link, and names GitHub Support, after the steps."""
    assert FILE_STAYS in text
    assert SUPPORT in text
    assert text.index(STEPS) < text.index(FIRST_TEXT) < text.index(FILE_STAYS) < text.index(SUPPORT)


def test_the_form_names_the_steps_that_delete_a_revision():
    assert STEPS in form_text()


def test_the_form_names_the_first_text_and_the_maintainers():
    text = form_text()
    assert FIRST_TEXT in text
    assert not REMOVE_THE_ISSUE.search(text), REMOVE_THE_ISSUE.search(text)


def test_the_guide_names_the_same_steps():
    text = flat(GUIDE.read_text())
    assert STEPS in text
    assert FIRST_TEXT in text
    assert not REMOVE_THE_ISSUE.search(text), REMOVE_THE_ISSUE.search(text)


def test_the_form_says_an_attached_file_stays_at_its_own_link():
    says_an_attached_file_stays(form_text())


def test_the_guide_says_an_attached_file_stays_at_its_own_link():
    says_an_attached_file_stays(flat(GUIDE.read_text()))


def test_the_form_parses():
    form = yaml.safe_load(FORM.read_text())
    assert isinstance(form, dict) and form["body"]


def test_both_still_say_that_the_history_keeps_the_text():
    for text in (form_text(), flat(GUIDE.read_text())):
        assert HISTORY in text
        assert "without repeating what it was" in text
