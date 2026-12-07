#!/usr/bin/env python3
"""
Generate the NAMD charts of apps/NAMD/README.md ("Performance"), each with the instance types of one CPU vendor:
1. NAMD-AMD-SingleNode.png and NAMD-Intel-SingleNode.png: one node of each of three types on the five benchmark
   systems, as relative performance against one node of the vendor's reference type (hpc7a.96xlarge for AMD,
   c8i.96xlarge for Intel) at 8 cores per process (= 1.00, higher is faster).
2. NAMD-AMD-Scaling.png and NAMD-Intel-Scaling.png: STMV, F1-ATPase and 20STMV on 1 to 16 nodes, at 8 and at 4 cores
   per process: relative performance (the same reference) next to the parallel efficiency against one node of the same
   type at 8 cores per process.
3. NAMD-AMD-ProcessesPerNode.png and NAMD-Intel-ProcessesPerNode.png: ApoA1, F1-ATPase and STMV on one and on two
   nodes of hpc8a.96xlarge or c8i.96xlarge at each number of processes per node, against one node of the same type at
   24 processes per node.
No chart compares instance types of different CPU vendors.

Timing basis: NAMD's own speed, the days/ns of its last "Benchmark time:" line in a run of 1,000 steps, as
x86/namd-benchmark.sbatch reports it. Per configuration (system, instance type, node count, processes per node) the
median over its runs is taken; relative performance = the reference's median days/ns over the configuration's. Only
relative values and run counts are embedded here.

Usage (from this directory):
    python3 generate_charts.py
"""
import matplotlib

matplotlib.use("Agg")  # write the PNGs without a display
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator

# ---------------------------------------------------------------------------
# Measured data: relative performance and run count per point. NAMD 3.0.2 built
# by x86/build_namd_x86.sbatch with each type's target (AVX-512 with NAMD's
# tile-list kernels on every type but hpc6a.48xlarge, whose AVX2 build has none),
# Charm++ mpi-linux-x86_64-smp on Open MPI 4.1.7, launched by
# x86/namd-benchmark.sbatch with 1,000 steps. AWS runs of November 2026 in
# eu-north-1: ParallelCluster 3.16.0, EFA installer 1.49.0, Amazon Linux 2023;
# c8i.96xlarge and r8i.96xlarge with simultaneous multithreading off. Every node
# full (192 cores, 96 on hpc6a.48xlarge, 64 on hpc6id.32xlarge). On more than one
# node, Open MPI over EFA, with the launcher's two EFA settings
# (FI_EFA_MR_CACHE_ENABLE=0, FI_EFA_INTER_MAX_MEDIUM_MESSAGE_SIZE=0) at 8 or
# fewer cores per process and libfabric's defaults with more.
# SINGLE: vendor -> system -> type -> (relative performance, runs), one node at 8 cores per process.
# SCALING: vendor -> system -> type -> cores per process -> nodes -> (relative performance, runs).
# LAYOUT: vendor -> type and system -> nodes -> processes per node -> (speed over one node at 24, runs).
# Six decimals, so the 2-decimal labels are the ratios rounded once.
# ---------------------------------------------------------------------------
# BEGIN DATA
SINGLE = {
    'amd': {
        'dhfr': {'hpc8a.96xlarge': (1.364906, 3), 'hpc7a.96xlarge': (1.000000, 3), 'hpc6a.48xlarge': (0.574996, 3)},
        'apoa1': {'hpc8a.96xlarge': (1.534932, 3), 'hpc7a.96xlarge': (1.000000, 3), 'hpc6a.48xlarge': (0.254564, 3)},
        'f1atpase': {'hpc8a.96xlarge': (1.494931, 3), 'hpc7a.96xlarge': (1.000000, 3), 'hpc6a.48xlarge': (0.256325, 3)},
        'stmv': {'hpc8a.96xlarge': (1.694335, 3), 'hpc7a.96xlarge': (1.000000, 3), 'hpc6a.48xlarge': (0.304075, 3)},
        '20stmv': {'hpc8a.96xlarge': (1.705084, 3), 'hpc7a.96xlarge': (1.000000, 3), 'hpc6a.48xlarge': (0.215135, 3)},
    },
    'intel': {
        'dhfr': {'c8i.96xlarge': (1.000000, 3), 'r8i.96xlarge': (0.995951, 3), 'hpc6id.32xlarge': (0.497129, 3)},
        'apoa1': {'c8i.96xlarge': (1.000000, 3), 'r8i.96xlarge': (1.003680, 3), 'hpc6id.32xlarge': (0.263942, 3)},
        'f1atpase': {'c8i.96xlarge': (1.000000, 3), 'r8i.96xlarge': (1.013647, 3), 'hpc6id.32xlarge': (0.271863, 3)},
        'stmv': {'c8i.96xlarge': (1.000000, 3), 'r8i.96xlarge': (1.000224, 3), 'hpc6id.32xlarge': (0.284490, 3)},
        '20stmv': {'c8i.96xlarge': (1.000000, 3), 'r8i.96xlarge': (0.978604, 3), 'hpc6id.32xlarge': (0.215366, 3)},
    },
}
SCALING = {
    'amd': {
        'dhfr': {
            'hpc8a.96xlarge': {8: {1: (1.364906, 3), 2: (1.348982, 3)}, 4: {2: (1.790311, 3)}},
            'hpc7a.96xlarge': {8: {1: (1.000000, 3), 2: (0.841688, 1)}, 4: {2: (1.081814, 1)}},
            'hpc6a.48xlarge': {8: {1: (0.574996, 3), 2: (0.508101, 1)}, 4: {2: (0.554501, 2)}},
        },
        'apoa1': {
            'hpc8a.96xlarge': {8: {1: (1.534932, 3), 2: (1.437590, 1)}, 4: {2: (1.810338, 1)}},
            'hpc7a.96xlarge': {8: {1: (1.000000, 3), 2: (0.812830, 2)}, 4: {2: (1.055849, 1)}},
            'hpc6a.48xlarge': {8: {1: (0.254564, 3), 2: (0.488609, 3)}, 4: {2: (0.427502, 3)}},
        },
        'f1atpase': {
            'hpc8a.96xlarge': {8: {1: (1.494931, 3), 2: (2.336561, 3), 4: (3.035821, 5), 8: (2.743903, 3)}, 4: {2: (2.665063, 3), 4: (4.498087, 3), 8: (4.666736, 3)}},
            'hpc7a.96xlarge': {8: {1: (1.000000, 3), 2: (1.448639, 4), 4: (1.707027, 5), 8: (1.486861, 3)}, 4: {2: (1.649216, 3), 4: (2.440526, 3), 8: (2.297142, 3)}},
            'hpc6a.48xlarge': {8: {1: (0.256325, 3), 2: (0.511069, 3), 4: (0.937689, 4), 8: (1.424218, 5)}, 4: {2: (0.440649, 3), 4: (0.875472, 3), 8: (1.518074, 3)}},
        },
        'stmv': {
            'hpc8a.96xlarge': {8: {1: (1.694335, 3), 2: (3.445642, 3), 4: (5.351233, 4), 8: (7.000893, 5)}, 4: {2: (3.107972, 3), 4: (6.131210, 3), 8: (9.780114, 3)}},
            'hpc7a.96xlarge': {8: {1: (1.000000, 3), 2: (2.010692, 3), 4: (3.151752, 3), 8: (4.159060, 3)}, 4: {2: (1.739066, 3), 4: (3.290193, 3), 8: (5.343034, 3)}},
            'hpc6a.48xlarge': {8: {1: (0.304075, 3), 2: (0.610891, 3), 4: (1.233475, 3), 8: (2.120206, 3), 16: (3.666706, 3)}, 4: {2: (0.531576, 3), 4: (1.077627, 3), 8: (2.034620, 3), 16: (3.662504, 3)}},
        },
        '20stmv': {
            'hpc8a.96xlarge': {8: {1: (1.705084, 3), 2: (3.319597, 3), 4: (6.612786, 3), 8: (12.379816, 3)}, 4: {2: (2.877253, 3), 4: (5.796264, 3), 8: (11.222960, 3)}},
            'hpc7a.96xlarge': {8: {1: (1.000000, 3), 2: (1.974086, 3), 4: (3.874898, 3), 8: (7.445492, 5)}, 4: {2: (1.711635, 3), 4: (3.322664, 3), 8: (6.437106, 3)}},
            'hpc6a.48xlarge': {8: {1: (0.215135, 3), 2: (0.612835, 3), 4: (1.230615, 3), 8: (2.431321, 3), 16: (4.886625, 3)}, 4: {2: (0.530784, 3), 4: (1.054788, 3), 8: (2.117824, 3), 16: (4.262219, 3)}},
        },
    },
    'intel': {
        'dhfr': {
            'c8i.96xlarge': {8: {1: (1.000000, 3), 2: (0.832289, 1)}, 4: {2: (1.181735, 1)}},
            'r8i.96xlarge': {8: {1: (0.995951, 3)}},
            'hpc6id.32xlarge': {8: {1: (0.497129, 3), 2: (0.350280, 2)}, 4: {2: (0.551301, 2)}},
        },
        'apoa1': {
            'c8i.96xlarge': {8: {1: (1.000000, 3), 2: (0.661055, 2)}, 4: {2: (0.886719, 3)}},
            'r8i.96xlarge': {8: {1: (1.003680, 3)}},
            'hpc6id.32xlarge': {8: {1: (0.263942, 3), 2: (0.417188, 4)}, 4: {2: (0.384343, 3)}},
        },
        'f1atpase': {
            'c8i.96xlarge': {8: {1: (1.000000, 3), 2: (1.058387, 3), 4: (1.437475, 2)}, 4: {2: (1.539223, 3), 4: (2.323135, 2)}},
            'r8i.96xlarge': {8: {1: (1.013647, 3)}},
            'hpc6id.32xlarge': {8: {1: (0.271863, 3), 2: (0.466787, 3), 4: (0.651331, 3), 8: (0.919971, 2)}, 4: {2: (0.444056, 3), 4: (0.772255, 3), 8: (1.280024, 2)}},
        },
        'stmv': {
            'c8i.96xlarge': {8: {1: (1.000000, 3), 2: (1.736666, 3), 4: (2.159591, 4)}, 4: {2: (1.692005, 3), 4: (2.810645, 3)}},
            'r8i.96xlarge': {8: {1: (1.000224, 3), 2: (1.586871, 3)}, 4: {2: (1.707507, 3)}},
            'hpc6id.32xlarge': {8: {1: (0.284490, 3), 2: (0.530878, 3), 4: (0.809533, 3), 8: (1.479073, 3), 16: (1.954982, 2)}, 4: {2: (0.472232, 3), 4: (0.878094, 3), 8: (1.636902, 3), 16: (2.613480, 2)}},
        },
        '20stmv': {
            'c8i.96xlarge': {8: {1: (1.000000, 3), 2: (1.993736, 4), 4: (3.875191, 4)}, 4: {2: (1.727484, 3), 4: (3.360026, 3)}},
            'r8i.96xlarge': {8: {1: (0.978604, 3), 2: (1.949768, 3)}, 4: {2: (1.691573, 3)}},
            'hpc6id.32xlarge': {8: {1: (0.215366, 3), 2: (0.434128, 3), 4: (1.119915, 3), 8: (2.184163, 3), 16: (4.189866, 3)}, 4: {2: (0.368553, 3), 4: (0.961220, 3), 8: (1.899379, 3), 16: (3.652167, 3)}},
        },
    },
}
LAYOUT = {
    'amd': {'type': 'hpc8a.96xlarge', 'cases': {
        'apoa1': {1: {1: (0.343704, 2), 2: (0.375575, 2), 4: (0.501702, 2), 8: (0.673196, 2), 12: (0.806752, 2), 24: (1.000000, 3)}, 2: {1: (0.052043, 2), 2: (0.067073, 1), 4: (0.073557, 1), 8: (0.091014, 2), 12: (0.093054, 1), 24: (0.936583, 1), 48: (1.179426, 1)}},
        'f1atpase': {1: {1: (0.762141, 2), 2: (0.573088, 2), 4: (0.845678, 2), 8: (0.983941, 2), 12: (1.020946, 3), 24: (1.000000, 3)}, 2: {1: (0.121185, 3), 2: (0.188685, 3), 4: (0.213553, 2), 8: (0.309264, 1), 12: (0.313845, 2), 24: (1.562989, 3), 48: (1.782733, 3)}},
        'stmv': {1: {1: (0.901392, 2), 2: (0.863128, 1), 4: (1.051891, 2), 8: (1.072564, 1), 12: (1.052824, 2), 24: (1.000000, 3)}, 2: {1: (0.255405, 2), 2: (0.358053, 1), 4: (0.457852, 1), 8: (0.553387, 1), 12: (0.685238, 1), 24: (2.033625, 3), 48: (1.834332, 3)}},
    }},
    'intel': {'type': 'c8i.96xlarge', 'cases': {
        'apoa1': {1: {1: (0.150599, 1), 6: (0.116472, 1), 24: (1.000000, 3)}, 2: {1: (0.019370, 2), 2: (0.019008, 1), 6: (0.046332, 1), 12: (0.094856, 1), 24: (0.661055, 2), 48: (0.886719, 3)}},
        'f1atpase': {1: {1: (0.166007, 1), 6: (0.212406, 1), 24: (1.000000, 3)}, 2: {1: (0.018669, 2), 2: (0.025518, 1), 6: (0.090316, 1), 12: (0.389521, 1), 24: (1.058387, 3), 48: (1.539223, 3)}},
        'stmv': {1: {1: (0.172211, 2), 6: (0.682841, 2), 24: (1.000000, 3)}, 2: {1: (0.023308, 2), 2: (0.037381, 2), 6: (0.147649, 1), 12: (0.701577, 1), 24: (1.736666, 3), 48: (1.692005, 3)}},
    }},
}
# END DATA

REFERENCE = {"amd": "hpc7a.96xlarge", "intel": "c8i.96xlarge"}
VENDOR = {"amd": "AMD", "intel": "Intel"}
SYSTEMS = {
    # system: (label, atoms)
    "dhfr": ("DHFR", "23,558 atoms"),
    "apoa1": ("ApoA1", "92,224"),
    "f1atpase": ("F1-ATPase", "327,506"),
    "stmv": ("STMV", "1,066,628"),
    "20stmv": ("20STMV", "21,332,560"),
}
# type: (legend label, colour, marker)
STYLE = {
    "hpc8a.96xlarge": ("hpc8a.96xlarge (192 cores/node)", "#232F3E", "o"),
    "hpc7a.96xlarge": ("hpc7a.96xlarge (192)", "#FF9900", "s"),
    "hpc6a.48xlarge": ("hpc6a.48xlarge (96, AVX2)", "#B07AA1", "P"),
    "c8i.96xlarge": ("c8i.96xlarge (192 cores/node)", "#1F77B4", "o"),
    "r8i.96xlarge": ("r8i.96xlarge (192)", "#2CA02C", "s"),
    "hpc6id.32xlarge": ("hpc6id.32xlarge (64)", "#D62728", "P"),
}
SYSTEM_COLOURS = {"apoa1": "#4E79A7", "f1atpase": "#F28E2B", "stmv": "#59A14F"}
NODES = [1, 2, 4, 8, 16]
DPI = 150
NOTE_STYLE = {"fontsize": 9, "style": "italic", "color": "dimgray", "ha": "left", "va": "bottom"}


def types_of(vendor):
    return list(SINGLE[vendor]["dhfr"])


def protocol_notes(vendor):
    if vendor == "amd":
        build = ("NAMD 3.0.2, 1,000 steps; AVX-512 build with the tile-list kernels on hpc8a and hpc7a, AVX2 build "
                 + "on hpc6a.")
    else:
        build = ("NAMD 3.0.2, 1,000 steps; AVX-512 build with the tile-list kernels; c8i and r8i with "
                 + "simultaneous multithreading off.")
    return [build,
            "Speed: the days/ns of NAMD's last Benchmark time line. AWS runs of November 2026 in eu-north-1 "
            + "(ParallelCluster 3.16.0, EFA installer 1.49.0, Open MPI 4.1.7 over EFA).",
            ]


def runs_note(points, what, marker_word):
    """'Each bar: the median of its 3 runs.', or of its 1 to 3 runs, and how the one-run points are drawn."""
    counts = sorted({r for _, r in points})
    if len(counts) == 1:
        return f"Each {what}: the median of its {counts[0]} runs."
    text = f"Each {what}: the median of its {counts[0]} to {counts[-1]} runs (the README's tables give each count)"
    if 1 in counts:
        text += f"; {marker_word}: 1 run"
    return text + "."


# ---------------------------------------------------------------------------
# 1. One node of each type, the five systems
# ---------------------------------------------------------------------------
def single_node_chart(vendor, output):
    fig, ax = plt.subplots(figsize=(12, 6.4))
    types = types_of(vendor)
    width = 0.25
    top = 0
    for g, system in enumerate(SYSTEMS):
        for i, itype in enumerate(types):
            rel, runs = SINGLE[vendor][system][itype]
            colour = STYLE[itype][1]
            x = g + (i - (len(types) - 1) / 2) * width
            single = runs == 1
            ax.bar(x, rel, width * 0.92, color="white" if single else colour, edgecolor=colour, linewidth=1.5,
                   hatch="///" if single else None, label=STYLE[itype][0] if g == 0 else None, zorder=3)
            ax.annotate(f"{rel:.2f}", (x, rel), xytext=(0, 3), textcoords="offset points", ha="center",
                        va="bottom", fontsize=8, fontweight="bold", color=colour)
            top = max(top, rel)
    ax.axhline(1.0, color="gray", linestyle=":", linewidth=1.2, zorder=2)
    ax.set_xticks(range(len(SYSTEMS)))
    ax.set_xticklabels([f"{name}\n({atoms})" for name, atoms in SYSTEMS.values()], fontsize=10.5)
    ax.set_ylim(0, top * 1.18)
    ax.set_ylabel(f"Relative performance (1 x {REFERENCE[vendor]} = 1.00, higher is faster)")
    ax.grid(True, axis="y", linestyle="--", alpha=0.5, zorder=0)
    ax.legend(loc="upper left", fontsize=9, ncol=3)
    points = [SINGLE[vendor][s][t] for s in SYSTEMS for t in types]
    notes = [runs_note(points, "bar", "hatched bars") + " One node, 8 cores per process (7 worker threads and the "
             + "communication thread)."] + protocol_notes(vendor)
    fig.text(0.01, 0.005, "\n".join(notes), **NOTE_STYLE)
    ax.set_title(f"NAMD on one node of three {VENDOR[vendor]} instance types: the five benchmark systems",
                 fontsize=13, fontweight="bold")
    plt.tight_layout(rect=(0, 0.08, 1, 1))
    plt.savefig(output, dpi=DPI)
    plt.close(fig)
    print(f"Wrote {output}")


# ---------------------------------------------------------------------------
# 2. Scaling: STMV, F1-ATPase and 20STMV, both layouts, relative and efficiency
# ---------------------------------------------------------------------------
def efficiency(layouts, nodes, cores):
    """Speed-up over the type's own single node at 8 cores per process, divided by the node count."""
    one = layouts[8][1][0]
    return layouts[cores][nodes][0] / one / nodes


def node_axis(ax, last):
    ax.set_xscale("log", base=2)
    ax.xaxis.set_major_locator(FixedLocator([n for n in NODES if n <= last]))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{int(v)}"))
    ax.set_xlim(0.85, last * 1.18)
    ax.set_xlabel("Number of nodes (every node fully populated)")
    ax.grid(True, which="major", linestyle="--", alpha=0.5)


def plot_series(ax, nodes, values, runs, colour, marker, dashed):
    ax.plot(nodes, values, "--" if dashed else "-", color=colour, linewidth=2 if not dashed else 1.6, zorder=2)
    for x, y, r in zip(nodes, values, runs):
        ax.plot([x], [y], marker=marker, markersize=7 if not dashed else 6, color=colour, markeredgecolor=colour,
                markeredgewidth=1.5, markerfacecolor=colour if r > 1 and not dashed else "white", zorder=3)


def scaling_chart(vendor, output):
    systems = ("stmv", "f1atpase", "20stmv")
    fig, axes = plt.subplots(len(systems), 2, figsize=(15, 16))
    last = max(n for s in systems for t in SCALING[vendor][s] for c in SCALING[vendor][s][t]
               for n in SCALING[vendor][s][t][c])
    points = []
    for system, (ax_rel, ax_eff) in zip(systems, axes):
        top_eff = 100
        for itype, layouts in SCALING[vendor][system].items():
            label, colour, marker = STYLE[itype]
            for cores in (8, 4):
                if cores not in layouts:
                    continue
                nodes = sorted(layouts[cores])
                rel = [layouts[cores][n][0] for n in nodes]
                runs = [layouts[cores][n][1] for n in nodes]
                points += list(layouts[cores].values())
                plot_series(ax_rel, nodes, rel, runs, colour, marker, cores == 4)
                pct = [100 * efficiency(layouts, n, cores) for n in nodes]
                plot_series(ax_eff, nodes, pct, runs, colour, marker, cores == 4)
                top_eff = max(top_eff, max(pct))
        node_axis(ax_rel, last)
        node_axis(ax_eff, last)
        ax_rel.set_yscale("log", base=2)
        ax_rel.yaxis.set_major_locator(FixedLocator([0.125, 0.25, 0.5, 1, 2, 4, 8, 16]))
        ax_rel.yaxis.set_minor_locator(NullLocator())
        ax_rel.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
        lo = min(v[0] for t in SCALING[vendor][system].values() for c in t.values() for v in c.values())
        hi = max(v[0] for t in SCALING[vendor][system].values() for c in t.values() for v in c.values())
        ax_rel.set_ylim(lo / 1.5, hi * 1.5)
        ax_eff.set_ylim(0, top_eff * 1.1)
        ax_eff.axhline(100, color="gray", linestyle=":", linewidth=1.2, zorder=1)
        name, atoms = SYSTEMS[system]
        title = f"{name} ({atoms} atoms)"
        ax_rel.set_title(f"{title}: relative performance (1 x {REFERENCE[vendor]} = 1.00)", fontsize=11)
        ax_eff.set_title(f"{title}: parallel efficiency against 1 node of the same type", fontsize=11)
        ax_rel.set_ylabel("Relative performance (higher is faster)")
        ax_eff.set_ylabel("Parallel efficiency (%)")
    handles = [Line2D([], [], color=STYLE[t][1], marker=STYLE[t][2], linewidth=2, label=STYLE[t][0])
               for t in types_of(vendor)]
    handles += [Line2D([], [], color="gray", linewidth=2, label="8 cores per process (solid)"),
                Line2D([], [], color="gray", linewidth=1.6, linestyle="--", marker="o", markerfacecolor="white",
                       label="4 cores per process (dashed)")]
    axes[0, 0].legend(handles=handles, loc="lower right", fontsize=9)
    notes = [runs_note(points, "point", "hollow markers on solid lines") + " Efficiency against one node of the "
             + "same type at 8 cores per process; on more than one node, the launcher's two EFA settings."]
    notes += protocol_notes(vendor)
    fig.text(0.01, 0.005, "\n".join(notes), **NOTE_STYLE)
    fig.suptitle(f"NAMD on more than one node of three {VENDOR[vendor]} instance types: 8 and 4 cores per process",
                 fontsize=13, fontweight="bold")
    plt.tight_layout(rect=(0, 0.04, 1, 0.985))
    plt.savefig(output, dpi=DPI)
    plt.close(fig)
    print(f"Wrote {output}")


# ---------------------------------------------------------------------------
# 3. Processes per node on one and on two nodes of one type
# ---------------------------------------------------------------------------
def layout_chart(vendor, output):
    spec = LAYOUT[vendor]
    itype, cases = spec["type"], spec["cases"]
    cores = 192
    fig, axes = plt.subplots(1, 2, figsize=(15, 6.6))
    points = []
    for ax, nodes in zip(axes, (1, 2)):
        procs = sorted({p for c in cases.values() for p in c.get(nodes, {})})
        width = 0.26
        for i, system in enumerate(cases):
            colour = SYSTEM_COLOURS[system]
            for g, p in enumerate(procs):
                if p not in cases[system].get(nodes, {}):
                    continue
                rel, runs = cases[system][nodes][p]
                points.append((rel, runs))
                x = g + (i - (len(cases) - 1) / 2) * width
                single = runs == 1
                ax.bar(x, rel, width * 0.92, color="white" if single else colour, edgecolor=colour, linewidth=1.5,
                       hatch="///" if single else None, zorder=3)
                ax.annotate(f"{rel:.2f}", (x, rel), xytext=(0, 3), textcoords="offset points", ha="center",
                            va="bottom", fontsize=7.5, fontweight="bold", color=colour, rotation=90)
        ax.axhline(1.0, color="gray", linestyle=":", linewidth=1.2, zorder=2)
        ax.set_xticks(range(len(procs)))
        ax.set_xticklabels([f"{p}\n({cores // p} cores)" for p in procs], fontsize=9.5)
        ax.set_xlabel("Processes per node (cores each)")
        ax.grid(True, axis="y", linestyle="--", alpha=0.5, zorder=0)
        top = max(cases[s][nodes][p][0] for s in cases for p in cases[s].get(nodes, {}))
        ax.set_ylim(0, top * 1.25)
        ax.set_ylabel(f"Speed over 1 x {itype} at 24 processes per node")
        if nodes == 2:
            first = min(g for g, p in enumerate(procs) if cores // p <= 8)
            ax.axvspan(first - 0.5, len(procs) - 0.5, color="#E8F1FA", zorder=0)
            ax.text((first + len(procs) - 1) / 2, top * 1.22, "the launcher's\ntwo EFA settings", fontsize=9,
                    ha="center", va="top", color="#1F4E79")
            ax.text((first - 1) / 2, top * 1.22, "libfabric's defaults", fontsize=9, ha="center", va="top",
                    color="dimgray")
            ax.set_title(f"2 nodes of {itype}", fontsize=11)
        else:
            ax.set_title(f"1 node of {itype}", fontsize=11)
            handles = [Patch(facecolor=SYSTEM_COLOURS[s], edgecolor=SYSTEM_COLOURS[s], label=SYSTEMS[s][0])
                       for s in cases]
            handles.append(Patch(facecolor="white", edgecolor="dimgray", hatch="///", label="1 run"))
            ax.legend(handles=handles, loc="upper left", fontsize=9)
    notes = [runs_note(points, "bar", "hatched bars") + " On two nodes with libfabric's defaults, the 1,000-step "
             + "result understates a longer run."] + protocol_notes(vendor)
    fig.text(0.01, 0.005, "\n".join(notes), **NOTE_STYLE)
    fig.suptitle(f"NAMD on {itype}: processes per node on one node and on two", fontsize=13, fontweight="bold")
    plt.tight_layout(rect=(0, 0.1, 1, 0.97))
    plt.savefig(output, dpi=DPI)
    plt.close(fig)
    print(f"Wrote {output}")


for v in ("amd", "intel"):
    single_node_chart(v, f"NAMD-{VENDOR[v]}-SingleNode.png")
    scaling_chart(v, f"NAMD-{VENDOR[v]}-Scaling.png")
    layout_chart(v, f"NAMD-{VENDOR[v]}-ProcessesPerNode.png")

# ---------------------------------------------------------------------------
# Also print the labels and efficiencies (the README's tables give the same values)
# ---------------------------------------------------------------------------
for v in ("amd", "intel"):
    print(f"\n=== {VENDOR[v]}: one node, relative to 1 x {REFERENCE[v]} ===")
    for system, row in SINGLE[v].items():
        print(f"{SYSTEMS[system][0]:<10}" + "".join(f"{t:>18} {rel:5.2f} ({runs}r)" for t, (rel, runs) in row.items()))
    print(f"=== {VENDOR[v]}: scaling, relative and efficiency ===")
    for system, types in SCALING[v].items():
        for itype, layouts in types.items():
            cells = []
            for cores in (8, 4):
                for n in sorted(layouts.get(cores, {})):
                    rel, runs = layouts[cores][n]
                    cells.append(f"{n}N/{cores}c {rel:.2f} {100 * efficiency(layouts, n, cores):.0f}% ({runs}r)")
            print(f"{SYSTEMS[system][0]:<10} {itype:<16} " + "; ".join(cells))
