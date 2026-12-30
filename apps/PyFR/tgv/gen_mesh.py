#!/usr/bin/env python3
"""gen_mesh.py N out.msh: periodic Taylor-Green hex mesh on [0, 2pi]^3 with N^3 linear hexes, Gmsh 2.2 ASCII.

Same layout as taylor-green.msh of PyFR-Test-Cases 3d-taylor-green (commit 10e42880): node coordinates i*(2pi/N)
(Python repr), a leading blank line, the 7 physical names, 6 interleaved periodic quads per (a, b) face index, then
hexes in x-fastest order. With N = 32 the output is byte-identical to the published file (decompressed
taylor-green.msh.xz).
"""
import math
import sys

N = int(sys.argv[1]); out = sys.argv[2]
M = N + 1
h = 2 * math.pi / N


def nid(i, j, k):
    return 1 + i + M * j + M * M * k


with open(out, 'w') as f:
    w = f.write
    w('\n$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$PhysicalNames\n7\n3 1 "fluid"\n')
    for t, nm in enumerate(['periodic_0_l', 'periodic_1_l', 'periodic_2_l', 'periodic_0_r', 'periodic_1_r',
                            'periodic_2_r']):
        w(f'2 {t + 2} "{nm}"\n')
    w('$EndPhysicalNames\n$Nodes\n%d\n' % (M ** 3))
    xs = [repr(i * h) for i in range(M)]
    n = 1
    for k in range(M):
        for j in range(M):
            for i in range(M):
                w(f'{n} {xs[i]} {xs[j]} {xs[k]}\n')
                n += 1
    w('$EndNodes\n$Elements\n%d\n' % (6 * N * N + N ** 3))
    e = 1
    for b in range(N):
        for a in range(N):
            quads = [
                (2, [nid(0, a, b), nid(0, a + 1, b), nid(0, a + 1, b + 1), nid(0, a, b + 1)]),
                (5, [nid(N, a, b), nid(N, a + 1, b), nid(N, a + 1, b + 1), nid(N, a, b + 1)]),
                (3, [nid(a, 0, b), nid(a + 1, 0, b), nid(a + 1, 0, b + 1), nid(a, 0, b + 1)]),
                (6, [nid(a, N, b), nid(a + 1, N, b), nid(a + 1, N, b + 1), nid(a, N, b + 1)]),
                (4, [nid(a, b, 0), nid(a, b + 1, 0), nid(a + 1, b + 1, 0), nid(a + 1, b, 0)]),
                (7, [nid(a, b, N), nid(a, b + 1, N), nid(a + 1, b + 1, N), nid(a + 1, b, N)]),
            ]
            for t, v in quads:
                w(f'{e} 3 2 {t} {t} ' + ' '.join(map(str, v)) + '\n')
                e += 1
    for k in range(N):
        for j in range(N):
            for i in range(N):
                v = [nid(i, j, k), nid(i + 1, j, k), nid(i + 1, j + 1, k), nid(i, j + 1, k),
                     nid(i, j, k + 1), nid(i + 1, j, k + 1), nid(i + 1, j + 1, k + 1), nid(i, j + 1, k + 1)]
                w(f'{e} 5 2 1 1 ' + ' '.join(map(str, v)) + ' \n')
                e += 1
    w('$EndElements\n')
