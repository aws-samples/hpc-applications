"""The GROMACS uploader and its scanner say what they do, with no planning document's wording.

record_to_dynamodb.sh's header points to apps/Gromacs/dynamodb/README.md for the table schema and for how to enable
the call site in the benchmark scripts, its GPU variables are for GPU runs only, and its GPU block's comment says what
the block does. scan_sweep.sh pulls the means of a scaling sweep and points to the SCALING_SWEEP.md runbooks. Neither
names a planning phase, a hand-off, an internal cluster copy or a path on a cluster's file system.

These tests read the two scripts, and run them with a synthetic job's environment against the stub table of
tests/recorder_harness.py. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_gromacs_dynamodb_wording.py -q
"""

from __future__ import annotations

import re

import pytest

import recorder_harness as rh

pytestmark = pytest.mark.skipif(rh.BASH is None, reason="needs bash")

UPLOADER = rh.REPO / "apps/Gromacs/dynamodb/record_to_dynamodb.sh"
SCANNER = rh.REPO / "apps/Gromacs/dynamodb/scan_sweep.sh"
PLANNING = {"phase-number": r"Phase [0-9]", "hook": r"Phase 3 hook", "hand-off": r"hand-off",
            "internal-copy": r"internal cluster copy", "cluster-path": r"/fsx/gromacs"}
USAGE = ("#   ./scan_sweep.sh                       # latest sweep (last 24 hours)",
         "#   ./scan_sweep.sh --since 2026-05-26    # all rows on/after the date",
         "#   ./scan_sweep.sh --raw                 # dump every matching row as JSON")


@pytest.fixture(scope="session")
def tools(tmp_path_factory):
    return rh.host_tools(tmp_path_factory.mktemp("host-tools"))


@pytest.mark.parametrize("script", [UPLOADER, SCANNER], ids=["uploader", "scanner"])
@pytest.mark.parametrize("pattern", list(PLANNING.values()), ids=list(PLANNING))
def test_no_planning_document_wording(script, pattern):
    hits = [line for line in script.read_text().splitlines() if re.search(pattern, line)]
    assert hits == [], hits


def test_the_uploaders_header_points_to_the_readme_for_the_schema_and_the_call_site():
    text = UPLOADER.read_text()
    assert ("# See apps/Gromacs/dynamodb/README.md for the full table schema and for\n"
            "# how to enable the call site in the benchmark scripts.\n") in text
    assert "# Optional env vars (GPU runs only):\n" in text


def test_the_gpu_blocks_comment_says_what_it_does():
    text = UPLOADER.read_text()
    assert ("# GPU runs: append gpu_count and cuda_version only when BOTH are set.\n"
            "# When either is unset (CPU runs), GPU_FIELDS stays empty and the\n") in text


def test_the_scanner_names_a_scaling_sweep_and_the_runbooks():
    text = SCANNER.read_text()
    assert "# Pull means of a scaling sweep from the Gromacs_Benchmarks table.\n" in text
    assert "(see the SCALING_SWEEP.md runbooks)" in text


@pytest.mark.parametrize("env, fields", [({"GPU_COUNT": "4", "CUDA_VERSION": "12.4"},
                                          {"gpu_count": 4, "cuda_version": "12.4"}),
                                         ({"GPU_COUNT": "4"}, {}), ({"CUDA_VERSION": "12.4"}, {}), ({}, {})],
                         ids=["both", "count-only", "cuda-only", "neither"])
def test_the_gpu_fields_are_still_written_only_when_both_are_set(env, fields, tmp_path, tools):
    """A guard: it holds on the previous script too."""
    result = rh.run_uploader("gromacs", tmp_path, tools, env=env)
    assert result.returncode == 0, result.stderr
    item = rh.uploader_item("gromacs", tmp_path)
    assert {k: item[k] for k in ("gpu_count", "cuda_version") if k in item} == fields


def test_the_scanners_help_still_prints_its_usage_lines(tmp_path, tools):
    """A guard: it holds on the previous script too."""
    result = rh.run(SCANNER, tmp_path, tools, "--help")
    assert result.returncode == 0, result.stderr
    for line in USAGE:
        assert line in result.stdout.splitlines(), result.stdout
