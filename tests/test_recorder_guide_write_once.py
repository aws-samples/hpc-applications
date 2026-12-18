"""The recorder guide says that a row is written once, and how to replay a run that has a row.

Every recorder puts its row only when the table holds no row with its record_id (attribute_not_exists(record_id)).
The guide's --id row and its Notes say so: what the recorder prints when the table already holds the record_id, by
default and with --put; that a generated record_id holds the second it was made, so a run recorded again without --id
is a second row; and the two ways to replay a run that has a row, --no-put or its recorded --id.

These tests read apps/BENCHMARK-RECORDERS.md only.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_guide_write_once.py -q
"""

from __future__ import annotations

import re
from pathlib import Path

GUIDE = Path(__file__).resolve().parent.parent / "apps" / "BENCHMARK-RECORDERS.md"


def flat(text: str) -> str:
    """The text with every run of white space, line breaks included, as one space."""
    return re.sub(r"\s+", " ", text)


def id_row() -> str:
    rows = [line for line in GUIDE.read_text().splitlines() if line.startswith("| `--id ID` |")]
    assert len(rows) == 1, rows
    return rows[0]


def notes() -> str:
    """The Notes section, the guide's last, as one line."""
    text = GUIDE.read_text()
    return flat(text[text.index("\n## Notes\n"):])


def test_the_id_row_says_a_row_is_written_once_and_how_to_replay():
    row = id_row()
    assert "A row is written once" in row
    assert "to replay a run that has a row, give its record id here (the table then refuses the put)" in row
    assert "or use `--no-put`" in row


def test_the_notes_state_the_conditional_put():
    text = notes()
    assert "Each row is written once: the recorder's put is conditional on its `record_id`" in text
    assert "(`attribute_not_exists(record_id)`), so it never overwrites a row." in text


def test_the_notes_state_what_is_printed_when_the_table_holds_the_row():
    text = notes()
    assert "When the table already holds that `record_id`, nothing is written" in text
    assert "by default the recorder prints a `NOTE:` that says so, keeps the JSON and exits 0" in text
    assert "with `--put` it prints an `ERROR:` and exits 1." in text


def test_the_notes_state_the_second_row_and_the_two_ways_to_replay():
    text = notes()
    assert "A generated `record_id` holds the second it was made" in text
    assert "a run recorded again without `--id` is stored as a second row" in text
    assert "to replay a run that already has a row, use `--no-put`, or give its recorded `--id`, which the table" \
           " then refuses." in text


def test_no_line_says_that_re_running_never_overwrites():
    text = flat(GUIDE.read_text())
    assert "never destructively" not in text
    assert "re-running never" not in text


def test_the_notes_keep_the_default_table():
    assert "No `--source`? Rows default to `External_Community_<App>`." in notes()
