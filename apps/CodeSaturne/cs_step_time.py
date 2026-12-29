#!/usr/bin/env python3
"""Average time step of code_saturne BENCH_F128_02 runs, from timer_stats.csv.

    python3 cs_step_time.py <run dir> [<run dir> ...] [--csv out.csv]

A run dir is what the benchmark scripts (x86/ and Arm/) write for one job:
meta.env, node/<host>/node.env (and topology.json where the instance type has
one), and BENCH_F128_02/RESU/run<N>/ with timer_stats.csv and run_solver.log.
node.env may also carry ami= and placement_group= (placement group name, or none): the benchmark
scripts do not record them (they read the instance type from DMI, which needs no network call and works
under the tested image's metadata restrictions), so add them from your EC2 records if you want them.
Prints one CSV row per run (columns in COLUMNS) to stdout or to --csv, and
exits non-zero if any run lacks a time step of the window.

timer_stats.csv: per time step, the "total" column is the wall time of the step
on rank 0. In code_saturne 9.2 row 0 is empty and row 1 holds the setup (mesh
read, partitioning; its "linear solvers" column is 0), so time step i is on
row i+1. In 9.0 and 9.1 row 0 is the setup and time step i is on row i. The
parser detects which, indexes by real time step and reports the setup as its
own column. The window is time steps 2-41: step 1 is left out because at 2 or
more nodes it also holds the first EFA connections. The number of time steps
is checked against the TIME STEP NUMBER lines of run_solver.log.
"""
import csv
import glob
import itertools
import json
import os
import re
import statistics
import sys

FIRST, LAST = 2, 41
COLUMNS = ["instance_type", "region", "placement", "topology_shared_layers", "arm", "version", "nodes", "ranks",
           "launcher", "job", "run", "avg_step_s", "setup_s", "cells", "steps_in_log", "case_commit", "ami"]


def kv(path):
    out = {}
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if "=" in line:
                k, v = line.split("=", 1)
                out[k] = v
    return out


def node_env(path):
    """node.env holds space-separated key=value pairs on one line; cpu= runs to the end."""
    out = {}
    line = open(path).read().strip()
    head, _, cpu = line.partition(" cpu=")
    for tok in head.split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k] = v
    out["cpu"] = cpu
    return out


def step_times(path):
    """{time step: seconds}, setup seconds"""
    with open(path) as f:
        rows = [r for r in csv.reader(f) if r]
    hdr = [h.strip() for h in rows[0]]
    c, ls = hdr.index("total"), hdr.index("linear solvers")
    v = {}
    for r in rows[1:]:
        try:
            v[int(float(r[0]))] = (float(r[c]), float(r[ls]))
        except (ValueError, IndexError):
            continue
    shift = 1 if (0 in v and 1 in v and v[0][0] == 0.0 and v[1][1] == 0.0) else 0
    steps = {row - shift: t for row, (t, _) in v.items() if row - shift >= 1}
    return steps, v[shift][0]


def steps_in_log(path):
    n = 0
    if os.path.exists(path):
        for line in open(path, errors="replace"):
            m = re.search(r"TIME STEP NUMBER\s+(\d+)", line)
            if m:
                n = max(n, int(m.group(1)))
    return n


def shared_layers(jobdir):
    """Fewest network topology layers that any two nodes of the job share (None for 1 node or no data)."""
    nets = []
    for p in sorted(glob.glob(os.path.join(jobdir, "node", "*", "topology.json"))):
        try:
            inst = json.load(open(p))["Instances"][0]
        except (ValueError, KeyError, IndexError):
            return None
        nets.append(inst["NetworkNodes"])
    if len(nets) < 2:
        return None
    return min(sum(1 for _ in itertools.takewhile(lambda x: x[0] == x[1], zip(a, b)))
               for a, b in itertools.combinations(nets, 2))


def cells_of(log):
    if not os.path.exists(log):
        return ""
    found = {line.split()[-1] for line in open(log, errors="replace") if "Number of cells:" in line}
    return " ".join(sorted(found))


def parse_job(jobdir):
    meta = kv(os.path.join(jobdir, "meta.env"))
    nodes = [node_env(p) for p in sorted(glob.glob(os.path.join(jobdir, "node", "*", "node.env")))]
    n0 = nodes[0] if nodes else {}
    base = {
        "instance_type": n0.get("instance_type", ""), "region": n0.get("region", ""),
        "placement": n0.get("placement_group", ""),
        "topology_shared_layers": shared_layers(jobdir),
        "arm": "dev" if meta.get("dev_settings") == "1" else "base",
        "version": meta.get("code_saturne", "").split()[-1] if meta.get("code_saturne") else "",
        "nodes": meta.get("nodes", ""), "ranks": meta.get("ranks", ""), "launcher": meta.get("launcher", ""),
        "job": meta.get("job_id", ""), "case_commit": meta.get("case_commit", ""), "ami": n0.get("ami", ""),
    }
    rows, errors = [], []
    for rd in sorted(glob.glob(os.path.join(jobdir, "BENCH_F128_02", "RESU", "run*"))):
        ts = os.path.join(rd, "timer_stats.csv")
        if not os.path.exists(ts):
            errors.append(f"{rd}: no timer_stats.csv")
            continue
        steps, setup = step_times(ts)
        nlog = steps_in_log(os.path.join(rd, "run_solver.log"))
        win = [steps.get(i) for i in range(FIRST, LAST + 1)]
        if None in win:
            errors.append(f"{rd}: time steps {FIRST}-{LAST} incomplete ({len(steps)} steps in timer_stats.csv)")
            continue
        if nlog and nlog < LAST:
            errors.append(f"{rd}: run_solver.log reaches time step {nlog} only")
            continue
        rows.append(dict(base, run=os.path.basename(rd)[3:], avg_step_s=f"{statistics.fmean(win):.4f}",
                         setup_s=f"{setup:.2f}", cells=cells_of(os.path.join(rd, "run_solver.log")),
                         steps_in_log=nlog))
    return rows, errors


def main():
    args = sys.argv[1:]
    out = None
    if "--csv" in args:
        i = args.index("--csv")
        out = args[i + 1]
        del args[i:i + 2]
    if not args:
        sys.exit(__doc__)
    rows, errors = [], []
    for d in args:
        r, e = parse_job(d)
        rows += r
        errors += e
    f = open(out, "w", newline="") if out else sys.stdout
    w = csv.DictWriter(f, fieldnames=COLUMNS)
    w.writeheader()
    w.writerows(rows)
    if out:
        f.close()
    for e in errors:
        print("ERROR:", e, file=sys.stderr)
    sys.exit(1 if errors or not rows else 0)


if __name__ == "__main__":
    main()
