#!/usr/bin/env python3
"""Charts and result tables of apps/PyFR/README.md: PyFR 3.1 Taylor-Green vortex, order 3, single precision.

Run:  python3 generate_charts.py           (needs matplotlib; checks the README's tables, then writes the PNGs here)
      python3 generate_charts.py --tables  (prints the README's result tables as this script computes them)

GPU_VALUES and CPU_VALUES hold the input: per platform and case, the throughput of the 3 repeat runs,
each a plain `pyfr run` timed between two of its outputs (apps/PyFR/tgv/pyfr_rate.py), stored relative to one
fixed reference run per vendor that is not published. The README and the charts give only values relative to a
named baseline of the same vendor (= 1.00), computed here: the mean of the repeats over the mean of the
baseline's repeats, with [min, max] the slowest and the fastest repeat over the same baseline mean, so the
reference cancels. NVIDIA GPU instances are never compared with AMD CPU instances, and each chart shows one
vendor. The script stops with an error when a table in the README differs from the table it computes. The style
(colours, markers, fonts, notes) follows the other apps' charts in Doc/img/.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
README = os.path.join(HERE, '..', '..', '..', 'apps', 'PyFR', 'README.md')
# platform -> (legend label, colour, marker); hpc8a and hpc7a keep the colours and markers of the other apps' charts
STYLE = {
    'p5': ('p5.48xlarge (8x H100)', '#4E79A7', '^'),
    'p6-b200': ('p6-b200.48xlarge (8x B200)', '#E15759', 'v'),
    'g7e': ('g7e.48xlarge (8x RTX PRO 6000)', '#59A14F', 'D'),
    'hpc8a': ('hpc8a.96xlarge', '#232F3E', 'o'),
    'hpc7a': ('hpc7a.96xlarge', '#FF9900', 's'),
}
# GPU_VALUES[platform][(mesh, GPUs)] = [throughput of each of the 3 repeat runs], relative to a fixed NVIDIA reference
# run that is not published; every ratio below is a quotient of two entries, so the reference cancels
GPU_VALUES = {
    'p5': {
        ('128x128x128', 1): [1.001101, 0.995656, 1.003243],
        ('96x96x96', 1): [0.971709, 0.973181, 0.970734],
        ('128x128x128', 2): [1.926763, 1.927114, 1.932581],
        ('96x96x192', 2): [1.936244, 1.933213, 1.937491],
        ('128x128x128', 4): [3.740544, 3.739073, 3.736799],
        ('96x96x384', 4): [3.794995, 3.789323, 3.792137],
        ('128x128x128', 8): [7.457165, 7.472812, 7.435244],
        ('256x256x256', 8): [7.666828, 7.620593, 7.611823],
        ('96x96x768', 8): [7.564833, 7.566439, 7.574325],
    },
    'p6-b200': {
        ('128x128x128', 1): [1.575956, 1.573136, 1.570360],
        ('96x96x96', 1): [1.437616, 1.439643, 1.442327],
        ('128x128x128', 2): [3.028697, 3.040999, 3.026634],
        ('96x96x192', 2): [2.813859, 2.814541, 2.822550],
        ('128x128x128', 4): [5.981617, 5.968675, 6.004335],
        ('96x96x384', 4): [5.626636, 5.618638, 5.638550],
        ('128x128x128', 8): [12.208145, 12.232364, 12.186441],
        ('256x256x256', 8): [12.180399, 12.190669, 12.192402],
        ('96x96x768', 8): [11.251760, 11.280663, 11.280375],
    },
    'g7e': {
        ('128x128x128', 1): [0.536520, 0.536463, 0.536455],
        ('96x96x96', 1): [0.534629, 0.534943, 0.534774],
        ('128x128x128', 2): [1.049812, 1.048030, 1.045123],
        ('96x96x192', 2): [1.055397, 1.053866, 1.054054],
        ('128x128x128', 4): [2.015749, 2.034237, 2.023702],
        ('96x96x384', 4): [2.105586, 2.104987, 2.106256],
        ('128x128x128', 8): [3.627580, 3.652850, 3.652677],
        ('192x192x192', 8): [3.612282, 3.579423, 3.591203],
        ('96x96x768', 8): [4.203449, 4.208897, 4.188981],
    },
}
# CPU_VALUES[platform][(mesh, nodes)] = [throughput of each of the 3 repeat runs], relative to a fixed AMD reference run
# that is not published. The two references are different runs: never divide a GPU entry by a CPU entry
CPU_VALUES = {
    'hpc7a': {
        ('128x128x128', 1): [1.006390, 0.989363, 1.004246],
        ('96x96x192', 1): [1.004476, 1.006292, 1.007376],
        ('128x128x128', 2): [1.741347, 1.759893, 1.745742],
        ('96x96x384', 2): [1.876156, 1.874861, 1.873102],
        ('128x128x128', 4): [3.620596, 3.613102, 3.632468],
        ('96x96x768', 4): [3.763333, 3.762662, 3.763244],
    },
    'hpc8a': {
        ('128x128x128', 1): [1.387487, 1.379283, 1.388325],
        ('96x96x192', 1): [0.996139, 1.376184, 0.888799],
        ('128x128x128', 2): [2.322406, 2.317973, 2.320840],
        ('96x96x384', 2): [2.578205, 2.577402, 2.577163],
        ('128x128x128', 4): [4.845592, 4.871143, 4.863608],
        ('96x96x768', 4): [5.158648, 5.150794, 5.154216],
    },
}
VALUES = {**GPU_VALUES, **CPU_VALUES}
# On-Demand list price in US East (Ohio), AWS Price List, read 2026-12-15 (p6-b200 2026-12-16), per instance-hour
# relative to the vendor's baseline type (p5.48xlarge, hpc7a.96xlarge) = 1.0
PRICES = {'p5': 1.0, 'p6-b200': 2.07, 'g7e': 0.602186, 'hpc7a': 1.0, 'hpc8a': 1.1}
# Multi-node GPU runs: MULTI[platform][(mesh, nodes, arm)] = [throughput of the 3 repeat runs], 8 ranks per node,
# one per GPU, relative to the same NVIDIA reference as GPU_VALUES. The 1-node baseline of each platform is its
# single-node run on 8 GPUs in GPU_VALUES.
MULTI = {
    'p5': {
        ('128x128x128', 2, 'ofi-ca'): [13.366452, 13.390002, 13.341552],
        ('128x128x128', 2, 'ofi-std'): [5.097027, 5.066688, 5.058931],
        ('128x128x128', 4, 'ofi-ca'): [21.843149, 20.731135, 20.646851],
        ('128x128x128', 4, 'ofi-std'): [8.424259, 8.402372, 8.393707],
        ('96x96x1536', 2, 'ofi-ca'): [15.214957, 15.132419, 15.073818],
        ('96x96x1536', 2, 'ofi-std'): [12.537404, 12.625338, 12.646141],
        ('96x96x3072', 4, 'ofi-ca'): [29.749140, 29.556781, 30.097701],
        ('96x96x3072', 4, 'ofi-std'): [24.102923, 23.671175, 23.789582],
    },
    'p6-b200': {
        ('128x128x128', 2, 'ofi-ca'): [22.268922, 22.309693, 22.347350],
        ('128x128x128', 2, 'ofi-std'): [10.476282, 10.459591, 10.500249],
        ('96x96x1536', 2, 'ofi-ca'): [22.457861, 22.486291, 22.511840],
        ('96x96x1536', 2, 'ofi-std'): [20.832560, 20.749158, 20.804986],
    },
    'g7e': {
        ('128x128x128', 2, 'ofi-ca'): [1.911877, 1.912156, 1.905350],
        ('128x128x128', 2, 'ofi-std'): [6.169282, 6.180451, 6.202324],
        ('128x128x128', 4, 'ofi-ca'): [3.757862, 3.777329, 3.704483],
        ('128x128x128', 4, 'ofi-std'): [10.718411, 10.372981, 9.412331],
        ('96x96x1536', 2, 'ofi-ca'): [4.876094, 4.887925, 4.908216],
        ('96x96x1536', 2, 'ofi-std'): [8.410813, 8.389512, 8.425487],
        ('96x96x3072', 4, 'ofi-ca'): [9.448438, 9.429605, 9.972384],
        ('96x96x3072', 4, 'ofi-std'): [16.834857, 16.818053, 14.700884],
    },
}
# arm -> (name, colour, marker, cuda-aware?)
ARMS = {
    'ofi-ca': ('OFI pinned, cuda-aware', '#F28E2B', 's', True),
    'ofi-std': ('OFI pinned, standard (host-staged)', '#59A14F', '^', False),
}
MULTI_ARMS = {'p5': ('ofi-ca', 'ofi-std'), 'p6-b200': ('ofi-ca', 'ofi-std'), 'g7e': ('ofi-std', 'ofi-ca')}
ONE_NODE_CA = {'p5': True, 'p6-b200': True, 'g7e': False}  # mpi-type of the single-node runs
MULTI_WEAK = {2: '96x96x1536', 4: '96x96x3072'}
# Pinned-kernel check at 128^3 (gimmik-nkerns = cublas-nkerns = 1) against the first OFI host-staged run, per
# (platform, nodes, arm), and on the weak box where it was run
CHECK = {
    ('p5', 2): {'ofi-std': 'reference; repeat bitwise equal', 'ofi-ca': 'bitwise equal to the reference'},
    ('p5', 4): {'ofi-std': 'reference; repeat bitwise equal', 'ofi-ca': 'bitwise equal to the reference'},
    ('p6-b200', 2): {'ofi-std': 'reference; repeat bitwise equal', 'ofi-ca': 'bitwise equal to the reference'},
    ('g7e', 2): {'ofi-std': 'reference; repeat bitwise equal',
                 'ofi-ca': 'differs from the reference and between its 2 runs'},
    ('g7e', 4): {'ofi-std': 'not repeatable: no 2 of 4 runs bitwise equal',
                 'ofi-ca': 'differs from the first host-staged run (1 run)'},
}
CHECK_WEAK = {'p5': True, 'p6-b200': True, 'g7e': False}
STRONG = '128x128x128'
WEAK = {1: '96x96x96', 2: '96x96x192', 4: '96x96x384', 8: '96x96x768'}
WEAK_CPU = {1: '96x96x192', 2: '96x96x384', 4: '96x96x768'}
LARGE = {'p5': '256x256x256', 'p6-b200': '256x256x256', 'g7e': '192x192x192'}
GPUS = ('p5', 'p6-b200', 'g7e')
CPUS = ('hpc8a', 'hpc7a')
LAYOUT = {1: '1 x 192', 2: '96 x 2', 4: '96 x 2'}
DPI = 150
CPU_LAYOUT = 'CPU nodes: 1 node runs 1 rank x 192 threads, 2 and 4 nodes 96 ranks x 2 threads per node.'


def mesh_name(m):
    nx, ny, nz = m.split('x')
    return f'{nx}^3' if nx == ny == nz else m


def stat(v):
    return sum(v) / len(v), min(v), max(v), len(v)


def rel(runs, base):
    """Mean, min and max of runs over the mean of base, and the run count."""
    b = stat(base)[0]
    m, lo, hi, n = stat(runs)
    return m / b, lo / b, hi / b, n


def fmt(r):
    return f'{r[0]:.2f} [{r[1]:.2f}, {r[2]:.2f}] (n={r[3]})'


def row(cells):
    return '| ' + ' | '.join(cells) + ' |'


def header(cols, align):
    return [row(cols), '|' + '|'.join('---:' if a == 'r' else '---' for a in align) + '|']


# ---------------------------------------------------------------------------------------------------------------- tables
def scaling_table(p):
    """One platform: each case relative to the same platform's 1 GPU (1 node) on the same mesh or the same block per
    device; efficiency = that ratio over the device count ratio. The large mesh is relative to 128^3 on 8 GPUs."""
    v = VALUES[p]
    gpu = p in GPUS
    unit = 'GPU' if gpu else 'node'
    weak = WEAK if gpu else WEAK_CPU
    cols = ['Mesh', 'GPUs' if gpu else 'Nodes'] + ([] if gpu else ['Layout (ranks x threads per node)']) + \
        ['Baseline (= 1.00)', 'Throughput relative to the baseline, mean [min, max] (n)', 'Efficiency']
    out = header(cols, ['l', 'r'] + ([] if gpu else ['l']) + ['l', 'l', 'r'])
    cases = [(STRONG, d, (STRONG, 1)) for d in sorted(k[1] for k in v if k[0] == STRONG)] + \
        [(weak[d], d, (weak[1], 1)) for d in sorted(weak) if (weak[d], d) in v]
    if gpu:
        cases.append((LARGE[p], 8, (STRONG, 8)))
    for mesh, d, base in cases:
        r = rel(v[(mesh, d)], v[base])
        eff = '' if base[0] == STRONG and base[1] == 8 else f'{r[0] / (d / base[1]):.2f}'
        cells = [mesh_name(mesh), str(d)] + ([] if gpu else [LAYOUT[d]]) + \
            [f'{mesh_name(base[0])} on 1 {unit}' if base[1] == 1 else f'{mesh_name(base[0])} on 8 GPUs', fmt(r), eff]
        out.append(row(cells))
    return out


def gpu_instance_table():
    """The GPU types against p5.48xlarge (8x H100) at the same mesh and GPU count."""
    cols = ['Mesh', 'GPUs'] + [STYLE[p][0] for p in GPUS]
    out = header(cols, ['l', 'r', 'l', 'l', 'l'])
    for key in ((STRONG, 1), (WEAK[1], 1), (STRONG, 8), (WEAK[8], 8), ('256x256x256', 8)):
        cells = [mesh_name(key[0]), str(key[1])]
        for p in GPUS:
            cells.append(fmt(rel(VALUES[p][key], VALUES['p5'][key])) if key in VALUES[p] else 'not run')
        out.append(row(cells))
    return out


def cpu_instance_table():
    """hpc8a.96xlarge against hpc7a.96xlarge at the same mesh and node count."""
    cols = ['Mesh', 'Nodes', 'Layout (ranks x threads per node)'] + [STYLE[p][0] for p in ('hpc7a', 'hpc8a')]
    out = header(cols, ['l', 'r', 'l', 'l', 'l'])
    for key in [(STRONG, n) for n in (1, 2, 4)] + [(WEAK_CPU[n], n) for n in (1, 2, 4)]:
        out.append(row([mesh_name(key[0]), str(key[1]), LAYOUT[key[1]]] +
                       [fmt(rel(VALUES[p][key], VALUES['hpc7a'][key])) for p in ('hpc7a', 'hpc8a')]))
    return out


def price_table(plats, base, keys, unit):
    """Throughput per dollar (On-Demand list price) relative to the baseline type at the same mesh and count."""
    cols = ['Mesh', unit] + [STYLE[p][0] for p in plats]
    out = header(cols, ['l', 'r'] + ['r'] * len(plats))
    for key in keys:
        b = stat(VALUES[base][key])[0] / PRICES[base]
        out.append(row([mesh_name(key[0]), str(key[1])] +
                       [f'{stat(VALUES[p][key])[0] / PRICES[p] / b:.2f}' if key in VALUES[p] else 'not run'
                        for p in plats]))
    return out


def multi_table(p):
    """Multi-node runs of one GPU type: each arm against the same type's single-node run on 8 GPUs (1 node), and
    against OFI pinned host-staged at the same node count. Efficiency only where the arm's mpi-type is the
    single-node run's."""
    cols = ['Mesh', 'Nodes (GPUs)', 'Arm', 'Throughput vs 1 node, mean [min, max] (n)', 'Efficiency',
            'vs OFI host-staged, same nodes', 'Pinned-kernel check']
    out = header(cols, ['l', 'r', 'l', 'l', 'r', 'r', 'l'])
    one = 'cuda-aware over NVLink' if ONE_NODE_CA[p] else 'standard (host-staged)'
    for strong_case in (True, False):
        base = VALUES[p][(STRONG, 8)] if strong_case else VALUES[p][(WEAK[8], 8)]
        out.append(row([mesh_name(STRONG if strong_case else WEAK[8]), '1 (8)', f'single node, {one}',
                        fmt(rel(base, base)), '1.00', '', '']))
        for n in (2, 4):
            mesh = STRONG if strong_case else MULTI_WEAK[n]
            for arm in MULTI_ARMS[p]:
                key = (mesh, n, arm)
                if key not in MULTI[p]:
                    continue
                r = rel(MULTI[p][key], base)
                eff = f'{r[0] / n:.2f}' if ARMS[arm][3] == ONE_NODE_CA[p] else ''
                vs = stat(MULTI[p][key])[0] / stat(MULTI[p][(mesh, n, 'ofi-std')])[0]
                chk = CHECK[(p, n)][arm] if strong_case or CHECK_WEAK[p] else 'checked at 128^3 only'
                out.append(row([mesh_name(mesh), f'{n} ({8 * n})', ARMS[arm][0], fmt(r), eff, f'{vs:.2f}', chk]))
    return out


def tables():
    """README heading -> the table lines that follow it."""
    t = {'#### GPU instances, relative to p5.48xlarge (8x H100)': gpu_instance_table(),
         '#### CPU instances, relative to hpc7a.96xlarge': cpu_instance_table(),
         '#### Price/performance, GPU instances, relative to p5.48xlarge':
             price_table(GPUS, 'p5', [(STRONG, 8), (WEAK[8], 8), ('256x256x256', 8)], 'GPUs'),
         '#### Price/performance, CPU instances, relative to hpc7a.96xlarge':
             price_table(('hpc7a', 'hpc8a'), 'hpc7a', [(STRONG, n) for n in (1, 2, 4)] +
                         [(WEAK_CPU[n], n) for n in (1, 2, 4)], 'Nodes')}
    for p in GPUS + CPUS:
        t[f'#### Scaling on {STYLE[p][0]}'] = scaling_table(p)
    for p in MULTI:
        t[f'#### Across nodes on {STYLE[p][0]}'] = multi_table(p)
    return t


def check_readme(expected):
    """Stop with an error unless each table in the README equals the one computed here."""
    lines = open(README).read().splitlines()
    bad = []
    for head, want in expected.items():
        if head not in lines:
            bad.append(f'{head}: heading not found')
            continue
        i = lines.index(head) + 1
        while i < len(lines) and not lines[i].startswith('|'):
            i += 1
        got = []
        while i < len(lines) and lines[i].startswith('|'):
            got.append(lines[i])
            i += 1
        if got != want:
            bad.append(f'{head}:\n  README:\n    ' + '\n    '.join(got) + '\n  computed:\n    ' + '\n    '.join(want))
    if bad:
        sys.exit('README tables differ from the values computed from VALUES:\n' + '\n'.join(bad))


# ---------------------------------------------------------------------------------------------------------------- charts
def series(ax, p, xs, runs, base):
    """One line per platform: filled markers at the mean of the repeats over the baseline mean, whiskers min-max."""
    _, colour, marker = STYLE[p]
    st = [rel(v, base) for v in runs]
    ms = [s[0] for s in st]
    ax.plot(xs, ms, '-', color=colour, linewidth=2, zorder=2, label=f'{STYLE[p][0]}, n={st[0][3]} per point')
    ax.errorbar(xs, ms, yerr=[[m - s[1] for m, s in zip(ms, st)], [s[2] - m for m, s in zip(ms, st)]], fmt=marker,
                markersize=8, color=colour, markeredgecolor=colour, capsize=4, elinewidth=1.2, zorder=3)
    return ms


def end_label(ax, x, y, text, colour, dy=0):
    ax.annotate(text, (x, y), xytext=(9, dy), textcoords='offset points', ha='left', va='center', fontsize=9,
                fontweight='bold', color=colour)


def count_axis(ax, ticks, xlabel):
    ax.set_xscale('log', base=2)
    ax.xaxis.set_major_locator(FixedLocator(ticks))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f'{int(v)}'))
    ax.set_xlim(0.85, 1.6 * ticks[-1])
    ax.set_xlabel(xlabel)
    ax.grid(True, which='major', linestyle='--', alpha=0.5)


# vendor -> (platforms, x ticks, x label, vendor name, unit, setup note); each chart shows one vendor
PANELS = {
    'gpu': (GPUS, [1, 2, 4, 8], 'Number of GPUs (one node)', 'NVIDIA GPUs', 'GPU',
            'PyFR 3.1, Taylor-Green vortex, order 3, FP32. One node, Spot, December 2026: p5 in ap-southeast-2, '
            'p6-b200 in ap-south-1, g7e in us-east-2.'),
    'cpu': (CPUS, [1, 2, 4], 'Number of nodes (every node fully populated)', 'AMD CPU nodes', 'node',
            'PyFR 3.1, Taylor-Green vortex, order 3, FP32. On-Demand, eu-north-1, December 2026.'),
}
FIG_ONE = (10, 6.8)


def notes(fig, lines):
    fig.text(0.01, 0.005, '\n'.join(lines), fontsize=9, style='italic', color='dimgray', ha='left', va='bottom')


def save(fig, fname, bottom):
    fig.tight_layout(rect=(0, bottom, 1, 1))
    fig.savefig(os.path.join(HERE, fname), dpi=DPI, bbox_inches='tight')
    plt.close(fig)


def strong(fname, vendor):
    plats, ticks, xlabel, kind, unit, setup = PANELS[vendor]
    fig, ax = plt.subplots(figsize=FIG_ONE)
    for p in plats:
        xs = sorted(k[1] for k in VALUES[p] if k[0] == STRONG)
        ms = series(ax, p, xs, [VALUES[p][(STRONG, x)] for x in xs], VALUES[p][(STRONG, 1)])
        end_label(ax, xs[-1], ms[-1], f'{ms[-1]:.2f}x', STYLE[p][1],
                  dy={'p6-b200': 10, 'g7e': -12, 'hpc7a': 9, 'hpc8a': -9}.get(p, 0))
    ax.plot(ticks, ticks, ':', color='gray', linewidth=1.2, zorder=1, label=f'ideal scaling from 1 {unit}')
    ax.set_yscale('log', base=2)
    ax.yaxis.set_major_locator(FixedLocator(ticks))
    ax.yaxis.set_minor_locator(NullLocator())
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f'{v:g}'))
    ax.set_ylim(0.85, 1.6 * ticks[-1])
    count_axis(ax, ticks, xlabel)
    ax.set_ylabel(f'Speedup over 1 {unit} of the same type (1 {unit} = 1.00)')
    ax.legend(loc='upper left', fontsize=9)
    fig.suptitle(f'PyFR 3.1, TGV 128^3 (2.1M elements): strong scaling, {kind}', fontsize=13, fontweight='bold')
    notes(fig, [f'Each type against its own 1 {unit}. Filled markers: mean of 3 runs (n=3); whiskers: min-max of '
                'the runs.', 'Dotted: ideal scaling. Labels: the speedup at the largest count.'] +
          ([CPU_LAYOUT] if vendor == 'cpu' else []) + [setup])
    save(fig, fname, 0.1)


def weak(fname, vendor):
    plats, ticks, xlabel, kind, unit, setup = PANELS[vendor]
    cases = WEAK if vendor == 'gpu' else WEAK_CPU
    fig, ax = plt.subplots(figsize=FIG_ONE)
    for p in plats:
        xs = sorted(x for x in cases if (cases[x], x) in VALUES[p])
        base = VALUES[p][(cases[xs[0]], xs[0])]
        per = [[g / x for g in VALUES[p][(cases[x], x)]] for x in xs]
        ms = series(ax, p, xs, per, base)
        end_label(ax, xs[-1], ms[-1], f'{ms[-1]:.2f}', STYLE[p][1], dy={'p5': -11, 'g7e': 11}.get(p, 0))
    ax.axhline(1, color='gray', linestyle=':', linewidth=1.2, zorder=1)
    count_axis(ax, ticks, xlabel)
    ax.set_ylim(0.7, 1.35)
    ax.set_ylabel(f'Weak-scaling efficiency (1 {unit} = 1.00)')
    ax.legend(loc='lower left', fontsize=9)
    block = 'one 96^3 block per GPU' if vendor == 'gpu' else 'two 96^3 blocks per node'
    fig.suptitle(f'PyFR 3.1, TGV: weak scaling with {block}, {kind}', fontsize=13, fontweight='bold')
    notes(fig, [f'Meshes: 96 x 96 x 96k elements for k blocks. Efficiency: throughput per {unit} over the mean of '
                f'1 {unit} of the same type.', 'Filled markers: mean of 3 runs (n=3); whiskers: min-max of the runs.'] +
          ([CPU_LAYOUT] if vendor == 'cpu' else []) + [setup])
    save(fig, fname, 0.1)


def bars(ax, groups, plats, base_of):
    """Grouped bars: each platform's mean over its baseline's mean, whiskers min-max, label the ratio."""
    bw = 0.8 / len(plats)
    for gi, (_, keys) in enumerate(groups):
        for pi, p in enumerate(plats):
            name, colour, _ = STYLE[p]
            key = keys[p]
            if key not in VALUES[p]:
                continue
            m, lo, hi, n = rel(VALUES[p][key], VALUES[base_of][key])
            x = gi + (pi - (len(plats) - 1) / 2) * bw * 1.05
            ax.bar(x, m, bw, color=colour, label=name if gi == 0 else None, zorder=2)
            ax.errorbar([x], [m], yerr=[[m - lo], [hi - m]], fmt='none', ecolor='black', elinewidth=1, capsize=3,
                        zorder=3)
            ax.text(x, hi + 0.02, f'{m:.2f}', ha='center', va='bottom', fontsize=9, fontweight='bold', color=colour)
            ax.text(x, 0.02, f'n={n}', ha='center', va='bottom', fontsize=8, color='white', zorder=4)
    ax.axhline(1, color='gray', linestyle=':', linewidth=1.2, zorder=1)
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels([g[0] for g in groups], fontsize=9)
    ax.grid(True, axis='y', linestyle='--', alpha=0.5, zorder=0)


def instance(fname, vendor):
    setup = PANELS[vendor][5]
    fig, ax = plt.subplots(figsize=FIG_ONE)
    if vendor == 'gpu':
        groups = [(f'{mesh_name(m)}\n{d} GPU' + ('s' if d > 1 else ''), {p: (m, d) for p in GPUS})
                  for m, d in ((STRONG, 8), (WEAK[8], 8), ('256x256x256', 8), (STRONG, 1))]
        bars(ax, groups, GPUS, 'p5')
        ax.set_ylabel('Throughput relative to p5.48xlarge (8x H100) = 1.00')
        title = 'NVIDIA GPU instances against p5.48xlarge at the same mesh'
        extra = ['g7e was not measured at 256^3.']
    else:
        groups = [(f'{mesh_name(m)}\n{n} node' + ('s' if n > 1 else ''), {p: (m, n) for p in ('hpc7a', 'hpc8a')})
                  for m, n in [(STRONG, n) for n in (1, 2, 4)] + [(WEAK_CPU[n], n) for n in (1, 2, 4)]]
        bars(ax, groups, ('hpc7a', 'hpc8a'), 'hpc7a')
        ax.set_ylabel('Throughput relative to hpc7a.96xlarge = 1.00')
        title = 'AMD CPU nodes against hpc7a.96xlarge at the same mesh and node count'
        extra = [CPU_LAYOUT]
    ax.set_ylim(0, 2.0)
    ax.legend(loc='upper right', fontsize=9)
    fig.suptitle(f'PyFR 3.1, TGV: {title}', fontsize=12, fontweight='bold')
    notes(fig, ["Bars: mean of 3 runs over the baseline's mean (n=3); whiskers: min-max of the runs; labels: the "
                'ratio.'] + extra + [setup])
    save(fig, fname, 0.1)


def multinode(fname):
    """One panel per GPU type and case: throughput of each arm against the type's single-node run on 8 GPUs."""
    plats = ('p5', 'p6-b200', 'g7e')
    fig, axes = plt.subplots(2, 3, figsize=(15, 10.5), sharex=True)
    for ci, strong_case in enumerate((True, False)):
        for pi, p in enumerate(plats):
            ax = axes[ci][pi]
            base = VALUES[p][(STRONG, 8)] if strong_case else VALUES[p][(WEAK[8], 8)]
            arms = [a for a in MULTI_ARMS[p] if ARMS[a][3] == ONE_NODE_CA[p] or p != 'g7e']
            nodes = sorted({k[1] for k in MULTI[p]})
            ax.plot([1, 4], [1, 4], ':', color='gray', linewidth=1.2, zorder=1, label='ideal scaling from 1 node')
            ax.plot([1], [1], marker='*', markersize=13, color='black', linestyle='none', zorder=4,
                    label='1 node, ' + ('cuda-aware over NVLink' if ONE_NODE_CA[p] else 'host-staged') + ', n=3')
            for arm in arms:
                name, colour, marker, _ = ARMS[arm]
                xs = [n for n in nodes if ((STRONG if strong_case else MULTI_WEAK[n]), n, arm) in MULTI[p]]
                st = [rel(MULTI[p][((STRONG if strong_case else MULTI_WEAK[n]), n, arm)], base) for n in xs]
                ms = [x[0] for x in st]
                ax.plot(xs, ms, '-', color=colour, linewidth=1.5, zorder=2, label=f'{name}, n=3 per point')
                ax.errorbar(xs, ms, yerr=[[m - x[1] for m, x in zip(ms, st)], [x[2] - m for m, x in zip(ms, st)]],
                            fmt=marker, markersize=7, color=colour, capsize=4, elinewidth=1.2, zorder=3)
                end_label(ax, xs[-1], ms[-1], f'{ms[-1]:.2f}', colour, dy={'ofi-ca': 7, 'ofi-std': -7}.get(arm, 0))
            if p == 'g7e':
                ax.text(0.98, 0.04, 'g7e: cuda-aware arms left out (not repeatable);\n'
                        'at 4 nodes no arm repeats bit for bit', transform=ax.transAxes, ha='right', va='bottom',
                        fontsize=8, style='italic', color='dimgray')
            ax.set_xscale('log', base=2)
            ax.xaxis.set_major_locator(FixedLocator([1, 2, 4]))
            ax.xaxis.set_minor_locator(NullLocator())
            ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f'{int(v)}'))
            ax.set_xlim(0.85, 6)
            ax.set_ylim(0, 5.9)
            ax.yaxis.set_major_locator(FixedLocator([0, 1, 2, 3, 4]))
            ax.grid(True, which='major', linestyle='--', alpha=0.5)
            ax.set_title(f'{STYLE[p][0]}: ' + ('128^3' if strong_case else 'one 96^3 block per GPU'), fontsize=11)
            if pi == 0:
                ax.set_ylabel('Throughput vs 1 node of the same type (= 1.00)')
            if ci == 1:
                ax.set_xlabel('Number of nodes (8 GPUs each)')
            ax.legend(loc='upper left', fontsize=7.5)
    fig.suptitle('PyFR 3.1, TGV across GPU nodes: each type against its own single node', fontsize=13,
                 fontweight='bold')
    notes(fig, ['Top: 128^3 at every node count (strong scaling). Bottom: 96 x 96 x 768k for k nodes (weak scaling). '
                'Each panel against its own type\'s 1-node run; the panels are not compared with each other.',
                'Filled markers: mean of 3 runs (n=3); whiskers: min-max of the runs; star: the single-node '
                'run on 8 GPUs. Pinned: each rank on its GPU\'s nearest EFA cards (FI_EFA_IFACE).',
                'Spot, December 2026: p5 in ap-southeast-2 (cluster placement group), p6-b200 in ap-south-1 and g7e '
                'in us-east-2 (no placement group). PyFR 3.1, order 3, FP32.'])
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.savefig(os.path.join(HERE, fname), dpi=DPI, bbox_inches='tight')
    plt.close(fig)


if __name__ == '__main__':
    computed = tables()
    if '--tables' in sys.argv[1:]:
        for head, lines in computed.items():
            print(head, '', *lines, '', sep='\n')
        sys.exit(0)
    check_readme(computed)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator
    for vendor in ('gpu', 'cpu'):
        instance(f'pyfr-instance-{vendor}.png', vendor)
        strong(f'pyfr-strong-scaling-{vendor}.png', vendor)
        weak(f'pyfr-weak-scaling-{vendor}.png', vendor)
    multinode('pyfr-multinode.png')
    print('README tables match; wrote', ', '.join(f for f in sorted(os.listdir(HERE)) if f.endswith('.png')))
