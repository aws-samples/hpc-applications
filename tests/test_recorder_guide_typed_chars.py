"""The recorder guide says how --char values are stored: as text, or as numbers and true or false under some names.

Every recorder types its --char values by their name. The guide's --char row says that a value is stored as text, but
as a number (a plain decimal, such as 12 or 0.5; NAMD's also 1.5e-3) or as true or false (true, false, on, off, yes or
no, in any case) under the names the recorder's --help lists on its --char line, and that under those names another
value is left out, with a WARN:. The note under the application table says the same in short. Neither says "string".

These tests read apps/BENCHMARK-RECORDERS.md only.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_guide_typed_chars.py -q
"""

from __future__ import annotations

from pathlib import Path

GUIDE = Path(__file__).resolve().parent.parent / "apps" / "BENCHMARK-RECORDERS.md"
METRIC_ROW = "| `--metric NAME=VALUE` | Any extra **numeric** performance metric (repeatable). |"


def char_row() -> str:
    rows = [line for line in GUIDE.read_text().splitlines() if line.startswith("| `--char NAME=VALUE` |")]
    assert len(rows) == 1, rows
    return rows[0]


def test_the_char_row_says_how_values_are_stored():
    row = char_row()
    assert "Any extra dataset characteristic (repeatable). Stored as text, but as a number" in row
    assert "(a plain decimal, such as `12` or `0.5`; NAMD's also `1.5e-3`)" in row
    assert "or as true or false (`true`, `false`, `on`, `off`, `yes` or `no`, in any case)" in row
    assert "under the names the recorder's `--help` lists for each on its `--char` line" in row
    assert "under those names another value is left out, with a `WARN:`." in row


def test_the_char_row_no_longer_says_string():
    assert "string" not in char_row().lower()


def test_the_note_says_text_numbers_and_true_or_false():
    lines = GUIDE.read_text().splitlines()
    assert "> `--char name=value` (text, or numbers and true or false under the names `--help` lists)." in lines
    assert "> `--char name=value` (strings)." not in lines


def test_the_metric_row_is_unchanged():
    assert METRIC_ROW in GUIDE.read_text().splitlines()
