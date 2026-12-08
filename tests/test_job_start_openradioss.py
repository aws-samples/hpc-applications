"""OpenRadioss: how its jobs are submitted.

Pins that apps/OpenRadioss gives every setting in the job's environment (VAR=value sbatch ...), never
in an sbatch --export list. Its launchers start MPI only after the starter, so they do not wait.

tests/job_start.py says why, and holds the checks. Every value is synthetic.

Run with:
    python -m pip install -r tests/requirements.txt
    python -m pytest tests/test_job_start_openradioss.py -q
"""
from __future__ import annotations

import job_start as js


def test_no_example_passes_its_settings_in_an_export_list():
    assert js.export_lists("apps/OpenRadioss") == []
