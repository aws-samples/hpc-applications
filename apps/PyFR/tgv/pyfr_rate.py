#!/usr/bin/env python3
"""pyfr_rate.py <first.pyfrs> <second.pyfrs> <process wall s> --elements <hexes> [--initial <t0.pyfrs>] [--json out]

Steady-state rate of a `pyfr run` from PyFR's own record in its solution files. Each .pyfrs holds the `stats` the
solver wrote at that output: the integrator's wall time (`wall-time`, counted from the start of the integrator's
construction) and its counts of steps and RHS (function) evaluations (`nfevals`). Between the two outputs:

    ms/RHS = (wall time 2 - wall time 1) / (RHS evaluations 2 - RHS evaluations 1)
    GDoF/s = DoF x (RHS evaluations 2 - 1) / (wall time 2 - 1) / 1e9,   DoF = hexes x (order + 1)^3 x 5

RHS evaluations include those of rejected step attempts. The ranks synchronise at every RHS evaluation (halo
exchange), so rank 0's wall time, which PyFR writes, is that of the slowest rank to within one exchange.
setup_s: the wall time in the t = 0 output (--initial): the solver's construction (kernel generation and GiMMiK
kernel selection) and the first write. PyFR reads the mesh before this clock starts. The first interval of stepping
still holds one-off costs (kernels compiled on first use), which is why the rate is taken between the second and
third outputs. process_wall_s: the whole run as the job timed it around mpirun.
"""
import argparse
import configparser
import json

import h5py

ap = argparse.ArgumentParser()
ap.add_argument('first')
ap.add_argument('second')
ap.add_argument('process_wall', type=float)
ap.add_argument('--elements', type=int, required=True)
ap.add_argument('--initial')
ap.add_argument('--json')
a = ap.parse_args()


def text(v):
    v = v[()]
    return v.decode() if isinstance(v, bytes) else str(v)


def read(path):
    with h5py.File(path, 'r') as f:
        st = configparser.ConfigParser(interpolation=None)
        st.read_string(text(f['stats']))
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read_string(text(f['config']))
        uuid = text(f['mesh-uuid'])
    s = st['solver-time-integrator']
    return dict(tcurr=float(s['tcurr']), wall=float(s['wall-time']), nacpt=int(s['nacptsteps']),
                nrjct=int(s['nrjctsteps']), nfevals=int(s.get('nfevals', 0)), order=int(cfg['solver']['order']),
                uuid=uuid, stats={k: dict(st[k]) for k in st.sections()})


s1, s2 = read(a.first), read(a.second)
s0 = read(a.initial) if a.initial else None
dof = a.elements * (s2['order'] + 1) ** 3 * 5
dw, df = s2['wall'] - s1['wall'], s2['nfevals'] - s1['nfevals']
out = dict(first=s1, second=s2, initial=s0, elements=a.elements, dof=dof, interval_wall_s=dw, interval_rhs=df,
           interval_accepted=s2['nacpt'] - s1['nacpt'], interval_rejected=s2['nrjct'] - s1['nrjct'],
           t_first=s1['tcurr'], t_second=s2['tcurr'], ms_per_rhs=dw / df * 1e3, gdofs=dof * df / dw / 1e9,
           process_wall_s=a.process_wall, integrator_wall_s=s2['wall'],
           setup_s=s0['wall'] if s0 else None, mesh_uuid=s2['uuid'])
if a.json:
    with open(a.json, 'w') as f:
        json.dump(out, f)
print('PYFRRATE', json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items()
                              if k not in ('first', 'second', 'initial')}))
