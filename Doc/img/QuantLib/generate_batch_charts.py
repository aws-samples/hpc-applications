#!/usr/bin/env python3
"""
Generate the charts of apps/QuantLib/Batch/README.md, one per CPU vendor, from the AWS Batch runs in us-east-2:

1. QuantLib-Batch-Graviton.png: c8g and c9g, generic and tuned images, size XXS (16-vCPU types) and size L (192-vCPU
   types), against the generic image of c8g.4xlarge and of c8g.48xlarge = 1.00.
2. QuantLib-Batch-AMD.png: c7a, c8a and m8a 4xlarge at size XXS, c7a and c8a 48xlarge at size L, against the generic
   image of c7a.4xlarge and of c7a.48xlarge = 1.00.
3. QuantLib-Batch-Intel.png: c8i.4xlarge at size XXS and c8i.48xlarge at size L, against their generic images = 1.00.

Timing basis: quantlib-benchmark's own System Throughput (tasks per second). Per setting (instance type, size,
image) the mean over its 3 replicates is taken, each on a newly launched instance; relative performance = the
setting's mean / the reference setting's mean, and the error bars the lowest and highest replicate / the same
reference mean. Only relative values are embedded here. Vendors are charted separately and are not compared.

Before drawing, the script checks that every value it plots appears in its row of the README's tables, and
exits with status 1 on a mismatch.

Usage (from this directory):
    python3 generate_batch_charts.py
"""
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # write the PNGs without a display
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
README = HERE.parents[2] / "apps" / "QuantLib" / "Batch" / "README.md"
DPI = 150

# ---------------------------------------------------------------------------
# Measured data: (instance type, CPU, image) -> (mean, lowest, highest replicate), relative to the panel's
# reference, to 4 decimals; n = 3 replicates per setting. QuantLib 1.44, gcc14 -O3 (tuned: plus the CPU's -march/-mcpu),
# quantlib-benchmark --nProc=<vCPUs> --verbose=1 --size=<XXS|L>, AWS Batch, us-east-2.
# DATA BEGIN
CHARTS = {
    'QuantLib-Batch-Graviton.png': {
        "title": 'quantlib-benchmark on AWS Graviton (AWS Batch): Graviton5 against Graviton4',
        "panels": [
            ('Size XXS, 16-vCPU instances', 'c8g.4xlarge, generic image', [
                ('c8g.4xlarge', 'Graviton4', 'generic', (1.0000, 0.9989, 1.0007)),
                ('c8g.4xlarge', 'Graviton4', 'tuned', (0.9970, 0.9961, 0.9983)),
                ('c9g.4xlarge', 'Graviton5', 'generic', (1.2290, 1.2272, 1.2303)),
                ('c9g.4xlarge', 'Graviton5', 'tuned', (1.2248, 1.2229, 1.2268)),
            ]),
            ('Size L, 192-vCPU instances', 'c8g.48xlarge, generic image', [
                ('c8g.48xlarge', 'Graviton4', 'generic', (1.0000, 0.9987, 1.0011)),
                ('c8g.48xlarge', 'Graviton4', 'tuned', (1.0054, 0.9999, 1.0082)),
                ('c9g.48xlarge', 'Graviton5', 'generic', (1.2229, 1.2229, 1.2229)),
                ('c9g.48xlarge', 'Graviton5', 'tuned', (1.2177, 1.2129, 1.2202)),
            ]),
        ],
    },
    'QuantLib-Batch-AMD.png': {
        "title": 'quantlib-benchmark on AMD EPYC (AWS Batch): Turin against Genoa',
        "panels": [
            ('Size XXS, 16-vCPU instances', 'c7a.4xlarge, generic image', [
                ('c7a.4xlarge', 'Genoa', 'generic', (1.0000, 0.9750, 1.0163)),
                ('c7a.4xlarge', 'Genoa', 'tuned', (1.0332, 1.0263, 1.0381)),
                ('c8a.4xlarge', 'Turin', 'generic', (1.3564, 1.3536, 1.3607)),
                ('c8a.4xlarge', 'Turin', 'tuned', (1.3991, 1.3939, 1.4041)),
                ('m8a.4xlarge', 'Turin', 'generic', (1.3480, 1.3228, 1.3641)),
                ('m8a.4xlarge', 'Turin', 'tuned', (1.3716, 1.3693, 1.3734)),
            ]),
            ('Size L, 192-vCPU instances', 'c7a.48xlarge, generic image', [
                ('c7a.48xlarge', 'Genoa', 'generic', (1.0000, 0.9973, 1.0047)),
                ('c7a.48xlarge', 'Genoa', 'tuned', (1.0103, 1.0030, 1.0193)),
                ('c8a.48xlarge', 'Turin', 'generic', (1.3089, 1.3025, 1.3133)),
                ('c8a.48xlarge', 'Turin', 'tuned', (1.3358, 1.3326, 1.3415)),
            ]),
        ],
    },
    'QuantLib-Batch-Intel.png': {
        "title": 'quantlib-benchmark on Intel Xeon 6 (AWS Batch)',
        "panels": [
            ('Size XXS, 16-vCPU instance', 'c8i.4xlarge, generic image', [
                ('c8i.4xlarge', 'Xeon 6 (Granite Rapids)', 'generic', (1.0000, 0.9988, 1.0007)),
                ('c8i.4xlarge', 'Xeon 6 (Granite Rapids)', 'tuned', (1.0004, 0.9998, 1.0012)),
            ]),
            ('Size L, 192-vCPU instance', 'c8i.48xlarge, generic image', [
                ('c8i.48xlarge', 'Xeon 6 (Granite Rapids)', 'generic', (1.0000, 0.9960, 1.0029)),
                ('c8i.48xlarge', 'Xeon 6 (Granite Rapids)', 'tuned', (0.9990, 0.9900, 1.0057)),
            ]),
        ],
    },
}
# Performance per dollar against the same reference: us-east-2 On-Demand list prices (Linux, AWS Price List
# API, read 2026-12-18), no other fees.
PER_DOLLAR = {
    ('c8g.4xlarge', 'generic'): 1.0000,
    ('c8g.4xlarge', 'tuned'): 0.9970,
    ('c9g.4xlarge', 'generic'): 1.1275,
    ('c9g.4xlarge', 'tuned'): 1.1235,
    ('c8g.48xlarge', 'generic'): 1.0000,
    ('c8g.48xlarge', 'tuned'): 1.0054,
    ('c9g.48xlarge', 'generic'): 1.1219,
    ('c9g.48xlarge', 'tuned'): 1.1170,
    ('c7a.4xlarge', 'generic'): 1.0000,
    ('c7a.4xlarge', 'tuned'): 1.0332,
    ('c8a.4xlarge', 'generic'): 1.2918,
    ('c8a.4xlarge', 'tuned'): 1.3325,
    ('m8a.4xlarge', 'generic'): 1.1367,
    ('m8a.4xlarge', 'tuned'): 1.1566,
    ('c7a.48xlarge', 'generic'): 1.0000,
    ('c7a.48xlarge', 'tuned'): 1.0103,
    ('c8a.48xlarge', 'generic'): 1.2466,
    ('c8a.48xlarge', 'tuned'): 1.2722,
    ('c8i.4xlarge', 'generic'): 1.0000,
    ('c8i.4xlarge', 'tuned'): 1.0004,
    ('c8i.48xlarge', 'generic'): 1.0000,
    ('c8i.48xlarge', 'tuned'): 0.9990,
}
DATE = 'December 2026'
# DATA END
# ---------------------------------------------------------------------------



def r2(value) -> str:
    """The value to two decimals, half up, from its decimal digits (no binary-float rounding)."""
    return str(Decimal(str(value)).quantize(Decimal("0.01"), ROUND_HALF_UP))


COLOUR = {"generic": "#232F3E", "tuned": "#FF9900"}


def notes():
    return [
        "Mean of 3 replicates per bar, each on a newly launched instance; error bars: lowest and highest replicate. "
        "Higher is faster.",
        "QuantLib 1.44, Amazon Linux 2023 gcc14 -O3 (tuned: plus the CPU's -march/-mcpu); "
        "quantlib-benchmark --nProc=<vCPUs>, one process per vCPU.",
        f"Rate: the benchmark's System Throughput. AWS Batch (EC2 On-Demand), us-east-2, {DATE}.",
    ]


def check():
    rows = [line for line in README.read_text().splitlines() if line.startswith("| ")]
    bad = []
    for chart in CHARTS.values():
        for _, _, bars in chart["panels"]:
            for itype, _, build, (m, lo, hi) in bars:
                want = f"| {r2(m)}× [{r2(lo)}–{r2(hi)}] | {r2(PER_DOLLAR[(itype, build)])}× |"
                hit = [line for line in rows if line.startswith(f"| {itype} ") and re.search(rf"\| {build}\b", line)]
                if len(hit) != 1 or want not in hit[0]:
                    bad.append(f"{itype} {build}: '{want}' not in its README row ({len(hit)} rows found)")
    return bad


def panel(ax, title, ref, bars):
    types = []
    for itype, cpu, _, _ in bars:
        if (itype, cpu) not in types:
            types.append((itype, cpu))
    builds = [b for b in COLOUR if any(b == x[2] for x in bars)]
    width = 0.8 / len(builds)
    labelled = set()
    for itype, cpu, build, (m, lo, hi) in bars:
        i = types.index((itype, cpu))
        x = i + (builds.index(build) - (len(builds) - 1) / 2) * width
        ax.bar(x, m, width * 0.92, color=COLOUR[build], zorder=3,
               label=None if build in labelled else f"{build} image")
        labelled.add(build)
        ax.errorbar(x, m, yerr=[[m - lo], [hi - m]], fmt="none", ecolor="dimgray", capsize=4, zorder=4)
        ax.annotate(r2(m), (x, hi), textcoords="offset points", xytext=(0, 4), ha="center", va="bottom",
                    fontsize=11, fontweight="bold", color=COLOUR[build])
    ax.axhline(1.0, color="gray", linestyle=":", linewidth=1.2, zorder=2)
    ax.set_xticks(range(len(types)), [f"{t}\n{c}" for t, c in types], fontsize=12)
    ax.set_ylim(0, max(h for *_, (_, _, h) in bars) * 1.3)
    ax.grid(axis="y", linestyle="--", alpha=0.5, zorder=0)
    ax.set_title(f"{title}\n(reference: {ref} = 1.00)", fontsize=13)
    ax.legend(loc="upper left", ncol=2, fontsize=11)


def chart(name, spec):
    panels = spec["panels"]
    widths = [len({b[0] for b in bars}) for _, _, bars in panels]
    fig, axes = plt.subplots(1, len(panels), figsize=(max(6.5 * len(panels), 11.5), 6.4), sharey=len(panels) > 1,
                             gridspec_kw={"width_ratios": widths})
    axes = list(axes) if len(panels) > 1 else [axes]
    for ax, (title, ref, bars) in zip(axes, panels):
        panel(ax, title, ref, bars)
    axes[0].set_ylabel("Relative performance (higher is faster)", fontsize=13)
    fig.suptitle(spec["title"], fontweight="bold", fontsize=15)
    fig.text(0.01, 0.005, "\n".join(notes()), fontsize=10, style="italic", color="dimgray", ha="left", va="bottom")
    fig.subplots_adjust(bottom=0.25, top=0.83, left=0.08, right=0.98, wspace=0.12)
    fig.savefig(HERE / name, dpi=DPI)
    plt.close(fig)


def main():
    bad = check()
    if bad:
        print("\n".join(bad))
        sys.exit(1)
    for name, spec in CHARTS.items():
        chart(name, spec)
    print("wrote", ", ".join(CHARTS))


if __name__ == "__main__":
    main()
