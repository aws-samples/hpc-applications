#!/usr/bin/env python3
"""
Generate the two charts of apps/CodeSaturne/README.md: code_saturne 9.2.0 on the
saturne-open-cases BENCH_F128_02 case (51,620,640 cells) on 1, 2 and 4 fully
populated nodes, as relative performance (higher is faster).

- code_saturne-bench_f128_02-AMD-Hpc8aVsHpc7a-Scaling.png: hpc8a.96xlarge and
  hpc7a.96xlarge, one panel per setting (case defaults; PT-Scotch + multigrid
  bottom merge), both panels against one reference: 1 x hpc7a.96xlarge with the
  case defaults = 1.00.
- code_saturne-bench_f128_02-Graviton-c9g-Scaling.png: c9g.48xlarge with both
  settings, against 1 x c9g.48xlarge with the case defaults = 1.00.

Each line's last point is labelled with its value and its parallel efficiency
against the same instance type and setting on one node; the dotted lines are
ideal scaling from that node.

Timing basis: the average wall time per time step over steps 2-41 (timer_stats.csv,
read by apps/CodeSaturne/cs_step_time.py). Per configuration (instance type,
setting, node count) the mean over its runs is taken; relative performance =
the reference's mean / the configuration's mean, rounded to 4 decimals. Only
relative values and run counts are embedded here.

Usage (from this directory):
    python3 generate_charts.py
"""
import matplotlib
matplotlib.use("Agg")  # write the PNG without a display
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator

# ---------------------------------------------------------------------------
# Measured data. code_saturne 9.2.0 built with GCC 16 by the scripts of
# apps/CodeSaturne; 42 time steps, no checkpoints; 192 MPI ranks per node, one
# OpenMP thread each, Open MPI 5.0.11 over EFA; AWS runs of December 2026,
# On-Demand: hpc8a and hpc7a in eu-north-1 without a placement group, c9g in
# us-east-2 (2 and 4 nodes in a cluster placement group).
# Runs per point: 4 with the case defaults (the first run of each of 4 jobs),
# 8 with PT-Scotch (both runs of each of 4 jobs).
# chart: {(instance type, setting): {nodes: (relative performance, runs)}}
# ---------------------------------------------------------------------------
DATA = {
    "AMD": {
        ("hpc8a.96xlarge", "base"): {1: (1.4431, 4), 2: (2.7757, 4), 4: (5.0898, 4)},
        ("hpc7a.96xlarge", "base"): {1: (1.0000, 4), 2: (1.9167, 4), 4: (3.3198, 4)},
        ("hpc8a.96xlarge", "dev"): {1: (1.3805, 8), 2: (2.8022, 8), 4: (5.5445, 8)},
        ("hpc7a.96xlarge", "dev"): {1: (0.9802, 8), 2: (1.9321, 8), 4: (3.6317, 8)},
    },
    "Graviton": {
        ("c9g.48xlarge", "base"): {1: (1.0000, 4), 2: (1.9710, 4), 4: (3.7521, 4)},
        ("c9g.48xlarge", "dev"): {1: (0.9600, 8), 2: (1.9901, 8), 4: (3.9701, 8)},
    },
}
# --- end of data ---
SETTINGS = {
    "base": "case defaults (Morton partitioning)",
    "dev": "PT-Scotch + multigrid bottom merge",
}
# chart: output, title, reference text, figure size, y top, panels as
# (panel title, [(series, legend label, colour, marker, label offset in points)])
CHARTS = {
    "AMD": (
        "code_saturne-bench_f128_02-AMD-Hpc8aVsHpc7a-Scaling.png",
        "code_saturne BENCH_F128_02 (51.6M cells) on hpc8a and hpc7a: scaling with full nodes",
        "1 x hpc7a.96xlarge, case defaults = 1.00",
        (16, 5.8),
        8,
        [(SETTINGS[s], [(("hpc8a.96xlarge", s), "hpc8a.96xlarge (192 ranks/node)", "#232F3E", "o", 0),
                        (("hpc7a.96xlarge", s), "hpc7a.96xlarge (192)", "#FF9900", "s", 0)])
         for s in SETTINGS],
    ),
    "Graviton": (
        "code_saturne-bench_f128_02-Graviton-c9g-Scaling.png",
        "code_saturne BENCH_F128_02 (51.6M cells) on c9g: scaling with full nodes",
        "1 x c9g.48xlarge, case defaults = 1.00",
        (9, 6.2),
        5,
        [("c9g.48xlarge (Graviton5, 192 ranks/node)",
          [(("c9g.48xlarge", "base"), "case defaults (Morton partitioning)", "#4E79A7", "o", -7),
           (("c9g.48xlarge", "dev"), "PT-Scotch + multigrid bottom merge", "#F28E2B", "D", 7)])],
    ),
}
NOTES = {
    "AMD": [
        "Average wall time per time step, steps 2-41 (timer_stats.csv). Mean of n runs per point: n=4 with the case "
        + "defaults, n=8 with PT-Scotch. Dotted: ideal scaling from each type's single node.",
        "Labels: the 4-node value and its parallel efficiency against the same type and setting on one node. 192 MPI "
        + "ranks per node, one OpenMP thread each, Open MPI 5.0.11 over EFA; eu-north-1, no placement group; "
        + "AWS runs of December 2026.",
    ],
    "Graviton": [
        "Average wall time per time step, steps 2-41 (timer_stats.csv). Mean of n runs per point:",
        "n=4 with the case defaults, n=8 with PT-Scotch. Dotted: ideal scaling from each setting's single node.",
        "Labels: the 4-node value and its parallel efficiency against the same setting on one node.",
        "192 MPI ranks per node, one OpenMP thread each, Open MPI 5.0.11 over EFA; us-east-2,",
        "2 and 4 nodes in a cluster placement group; AWS runs of December 2026.",
    ],
}
NODES = [1, 2, 4]
DPI = 150


def efficiency(points):
    """Speed-up over the series' own single node, divided by the node count."""
    one = points[1][0]
    return {n: rel / one / n for n, (rel, _) in points.items()}


def scaling_chart(chart):
    output, title, reference, size, ytop, panels = CHARTS[chart]
    fig, axes = plt.subplots(1, len(panels), figsize=size, sharey=True, squeeze=False)
    axes = axes[0]
    for ax, (panel_title, series) in zip(axes, panels):
        for key, label, colour, marker, dy in series:
            points = DATA[chart][key]
            nodes = sorted(points)
            rel = [points[n][0] for n in nodes]
            ax.plot([nodes[0], nodes[-1]], [rel[0], rel[0] * nodes[-1] / nodes[0]], ":", color=colour,
                    linewidth=1.2, alpha=0.7, zorder=1)
            ax.plot(nodes, rel, "-", color=colour, linewidth=2, label=label, zorder=2)
            for xv, yv in zip(nodes, rel):
                single = points[xv][1] == 1
                ax.plot([xv], [yv], marker=marker, markersize=7, color=colour, markeredgecolor=colour,
                        markeredgewidth=1.5, markerfacecolor="white" if single else colour, zorder=3)
            eff = efficiency(points)
            ax.annotate(f"{rel[-1]:.2f} ({100 * eff[nodes[-1]]:.0f}%)", (nodes[-1], rel[-1]),
                        xytext=(7, dy), textcoords="offset points", ha="left", va="center",
                        fontsize=8.5, fontweight="bold", color=colour)
            if points[1][0] == 1.0:
                ax.annotate("= 1.00", (1, 1.0), xytext=(6, -11), textcoords="offset points", fontsize=8,
                            color=colour)
        ax.set_xscale("log", base=2)
        ax.xaxis.set_major_locator(FixedLocator(NODES))
        ax.xaxis.set_minor_locator(NullLocator())
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{int(v)}"))
        ax.set_xlim(0.8, 8)
        ax.set_yscale("log", base=2)
        ax.yaxis.set_major_locator(FixedLocator([v for v in (1, 2, 4, 8) if v <= ytop]))
        ax.yaxis.set_minor_locator(NullLocator())
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
        ax.set_ylim(0.8, ytop)
        ax.grid(True, which="major", linestyle="--", alpha=0.5)
        ax.set_title(f"{panel_title}\n(reference: {reference})", fontsize=10.5)
        ax.set_xlabel("Number of nodes (every node fully populated)")
    axes[0].set_ylabel("Relative performance (higher is faster)")
    handles = [Line2D([], [], color=c, marker=m, linewidth=2, label=lbl) for _, lbl, c, m, _ in panels[0][1]]
    handles.append(Line2D([], [], color="gray", linestyle=":", linewidth=1.2, label="ideal scaling from 1 node"))
    axes[0].legend(handles=handles, loc="upper left", fontsize=9)
    # The notes give the run counts: re-check them when runs change.
    for (_, setting), pts in DATA[chart].items():
        assert {runs for _, runs in pts.values()} == {{"base": 4, "dev": 8}[setting]}, (chart, setting, pts)
    notes = NOTES[chart]
    fig.text(0.01, 0.005, "\n".join(notes), fontsize=9, style="italic", color="dimgray", ha="left", va="bottom")
    fig.suptitle(title, fontsize=13, fontweight="bold")
    plt.tight_layout(rect=(0, 0.025 * len(notes) + 0.02, 1, 1))
    plt.savefig(output, dpi=DPI, metadata={"Software": None})
    plt.close(fig)
    print(f"Wrote {output}")


for name in CHARTS:
    scaling_chart(name)

# ---------------------------------------------------------------------------
# Also print the relative table
# ---------------------------------------------------------------------------
for name, (_, _, reference, _, _, _) in CHARTS.items():
    print(f"\n=== {name}: relative performance ({reference}), runs, parallel efficiency ===")
    for (itype, setting), points in DATA[name].items():
        eff = efficiency(points)
        print(f"   {itype:<16}{SETTINGS[setting]:<38}" + "".join(
            f"{n:>3}N {rel:6.2f} ({runs}r, {100 * eff[n]:3.0f}%)" for n, (rel, runs) in sorted(points.items())))
