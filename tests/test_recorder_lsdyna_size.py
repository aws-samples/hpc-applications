"""The LS-DYNA recorder records the model's element count and the deck's termination time, from d3hsp.

A record held the model's size only when the caller gave it (--num-elements-million), and not the simulated time the
deck asked for, so two runs of one model to different end times read alike. apps/LS-Dyna/dynamodb/
record-benchmark.sh now reads LS-DYNA's d3hsp (--d3hsp FILE or D3HSP, the flag wins; default <run dir>/d3hsp) for
num_elements, the shell, solid, beam and thick shell elements it counts (the first "number of ... elements" line of
each, summed; none without the shell, solid and beam lines), num_elements_million from that count when no size is
given and the caller gives no num_elements, and termination_time_seconds, the deck's "termination time" line (the
dynamic relaxation one does not match), as a plain decimal. Nothing is read from a d3hsp that is not there, one
given that cannot be read gives a NOTE, and a --char or --metric of any of the three names given by the caller wins.

These tests run the LS-DYNA recorder with --no-put (the record is saved as a JSON file, and AWS is not called), with
the stubs of tests/recorder_harness.py. The d3hsp files are written by the tests, with synthetic values, in the
layout of LS-DYNA's own.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_recorder_lsdyna_size.py -q
"""

from __future__ import annotations

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

FIELDS = ("num_elements", "num_elements_million", "termination_time_seconds")
COUNTS = (("shell", 1200000), ("solid", 300000), ("beam", 5000), ("thick shell", 1000))
D3HSP_HELP = ("LS-DYNA's d3hsp (or D3HSP; default: <run dir>/d3hsp), read for num_elements (its shell, solid, beam "
              "and thick shell elements), num_elements_million from that count when none is given, and "
              "termination_time_seconds (the deck's termination time).")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


def d3hsp(path, counts=COUNTS, termination="1.2000E-01", again=()):
    """A d3hsp file: the dynamic relaxation's termination time, then the deck's (None: none), each (kind, count) of
    counts, then the counts of `again` (a second listing, as a later section prints)."""
    lines = [" ls-dyna smp d R13.1.0", "", "     termination time for dynamic relaxation.......    2.5000E+01"]
    if termination is not None:
        lines.append(f"     termination time..............................    {termination}")
    lines.append("")
    for kind, count in (*counts, *again):
        lines.append(f"     number of {kind} elements" + "." * (32 - len(kind)) + f"   {count:10d}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    return path


def record(work, tools, *args, env: dict | None = None):
    """Record the synthetic run with --no-put and the given arguments; the item saved, and the run's result."""
    result = rh.run_recorder("LS-Dyna", work, tools, "--no-put", *args, env=env)
    assert result.returncode == 0, result.stderr
    return result.saved_item(), result


def test_the_size_and_the_end_time_are_read_from_d3hsp(tmp_path, tools):
    d3hsp(tmp_path / "run" / "d3hsp")
    item, result = record(tmp_path, tools)
    assert item["num_elements"] == 1506000 and item["num_elements_million"] == 1.506, item
    assert item["termination_time_seconds"] == 0.12, item
    assert not any(field in result.stderr for field in FIELDS), result.stderr
    (saved_file,) = result.saved()
    raw = rh.raw_item(saved_file)
    assert raw["num_elements"] == {"N": "1506000"} and raw["termination_time_seconds"] == {"N": "0.12"}, raw


def test_a_given_size_is_kept(tmp_path, tools):
    d3hsp(tmp_path / "run" / "d3hsp")
    item, _ = record(tmp_path, tools, "--num-elements-million", "1.5")
    assert item["num_elements_million"] == 1.5 and item["num_elements"] == 1506000, item


def test_the_thick_shell_line_is_optional(tmp_path, tools):
    d3hsp(tmp_path / "run" / "d3hsp", counts=COUNTS[:3])
    item, _ = record(tmp_path, tools)
    assert item["num_elements"] == 1505000 and item["num_elements_million"] == 1.505, item


@pytest.mark.parametrize("left_out", ("shell", "solid", "beam"))
def test_a_missing_count_line_gives_no_count(left_out, tmp_path, tools):
    d3hsp(tmp_path / "run" / "d3hsp", counts=tuple(c for c in COUNTS if c[0] != left_out))
    item, _ = record(tmp_path, tools)
    assert "num_elements" not in item and "num_elements_million" not in item, item
    assert item["termination_time_seconds"] == 0.12, item


def test_the_first_counts_are_used(tmp_path, tools):
    d3hsp(tmp_path / "run" / "d3hsp", again=(("shell", 9), ("solid", 9), ("beam", 9)))
    item, _ = record(tmp_path, tools)
    assert item["num_elements"] == 1506000, item


def test_the_variable_and_the_flag_name_the_d3hsp(tmp_path, tools):
    first = d3hsp(tmp_path / "files" / "d3hsp-a", termination="5.0000E-02")
    second = d3hsp(tmp_path / "files" / "d3hsp-b", termination="1.0000E-01")
    item, _ = record(tmp_path / "variable", tools, env={"D3HSP": str(first)})
    assert item["termination_time_seconds"] == 0.05, item
    item, _ = record(tmp_path / "flag", tools, "--d3hsp", str(second), env={"D3HSP": str(first)})
    assert item["termination_time_seconds"] == 0.1, item


def test_a_d3hsp_given_that_cannot_be_read_gives_a_note(tmp_path, tools):
    missing = tmp_path / "files" / "d3hsp"
    item, result = record(tmp_path, tools, "--d3hsp", str(missing))
    assert not any(field in item for field in FIELDS), item
    assert (f"NOTE: num_elements and termination_time_seconds not recorded: cannot read '{missing}'."
            in result.stderr), result.stderr


def test_the_callers_names_win(tmp_path, tools):
    d3hsp(tmp_path / "count" / "run" / "d3hsp")
    item, result = record(tmp_path / "count", tools, "--char", "num_elements=7")
    assert str(item["num_elements"]) == "7" and "num_elements_million" not in item, item
    assert item["termination_time_seconds"] == 0.12, item
    assert result.saved()[0].read_text().count('"num_elements"') == 1
    d3hsp(tmp_path / "others" / "run" / "d3hsp")
    item, result = record(tmp_path / "others", tools, "--metric", "termination_time_seconds=0.5",
                          "--char", "num_elements_million=2")
    assert item["termination_time_seconds"] == 0.5 and str(item["num_elements_million"]) == "2", item
    assert item["num_elements"] == 1506000, item
    text = result.saved()[0].read_text()
    assert all(text.count(f'"{field}"') == 1 for field in FIELDS), text


def test_with_no_d3hsp_none_of_the_three_and_nothing_is_said(tmp_path, tools):
    """Guard: a record with no d3hsp is as before."""
    item, result = record(tmp_path, tools)
    assert not any(field in item for field in FIELDS), item
    assert not any(field in result.stderr for field in FIELDS), result.stderr


def test_the_dynamic_relaxation_line_does_not_match(tmp_path, tools):
    """Guard: a d3hsp whose only termination time is the dynamic relaxation's gives no termination time."""
    d3hsp(tmp_path / "run" / "d3hsp", termination=None)
    item, _ = record(tmp_path, tools)
    assert "termination_time_seconds" not in item, item


def test_help_places_the_option_under_num_elements_million(tmp_path, tools):
    result = rh.run(rh.recorder("LS-Dyna"), tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    (start,) = [i for i, line in enumerate(lines) if line.startswith("    --d3hsp FILE ")]
    previous = next(lines[i] for i in range(start - 1, -1, -1) if lines[i].startswith("    --"))
    assert previous.startswith("    --num-elements-million X "), previous
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith(" " * 30))
    entry = " ".join(line.strip() for line in lines[start:end])
    assert D3HSP_HELP in entry, entry
