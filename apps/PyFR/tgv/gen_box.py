#!/usr/bin/env python3
"""gen_box.py NX NY NZ out.msh: periodic Taylor-Green hex box of NX x NY x NZ linear hexes with edge h = 2pi/NX,
so the domain is [0, 2pi] x [0, 2pi NY/NX] x [0, 2pi NZ/NX]; Gmsh 2.2 ASCII.

gen_mesh.py with each loop bound made per axis: node coordinates i*h, x fastest; the periodic quads are written in
gen_mesh.py's interleaved order, a face's quad only when (a, b) lies inside that face; hexes in x-fastest order.
gen_box.py N N N is byte-identical to gen_mesh.py N.
Weak-scaling boxes: NX = NY = 96 and NZ = 96k give the 96^3 Taylor-Green flow repeated k times along z (the initial
field has period 2pi in z).
"""
import math
import sys

NX, NY, NZ = map(int, sys.argv[1:4]); out = sys.argv[4]
MX, MY, MZ = NX + 1, NY + 1, NZ + 1
h = 2 * math.pi / NX


def nid(i, j, k):
    return 1 + i + MX * j + MX * MY * k


with open(out, 'w') as f:
    w = f.write
    w('\n$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$PhysicalNames\n7\n3 1 "fluid"\n')
    for t, nm in enumerate(['periodic_0_l', 'periodic_1_l', 'periodic_2_l', 'periodic_0_r', 'periodic_1_r',
                            'periodic_2_r']):
        w(f'2 {t + 2} "{nm}"\n')
    w('$EndPhysicalNames\n$Nodes\n%d\n' % (MX * MY * MZ))
    xs = [repr(i * h) for i in range(max(MX, MY, MZ))]
    n = 1
    for k in range(MZ):
        for j in range(MY):
            for i in range(MX):
                w(f'{n} {xs[i]} {xs[j]} {xs[k]}\n')
                n += 1
    nq = 2 * (NY * NZ + NX * NZ + NX * NY)
    w('$EndNodes\n$Elements\n%d\n' % (nq + NX * NY * NZ))
    e = 1
    for b in range(max(NY, NZ)):
        for a in range(max(NX, NY)):
            quads = []
            if a < NY and b < NZ:
                quads += [(2, [nid(0, a, b), nid(0, a + 1, b), nid(0, a + 1, b + 1), nid(0, a, b + 1)]),
                          (5, [nid(NX, a, b), nid(NX, a + 1, b), nid(NX, a + 1, b + 1), nid(NX, a, b + 1)])]
            if a < NX and b < NZ:
                quads += [(3, [nid(a, 0, b), nid(a + 1, 0, b), nid(a + 1, 0, b + 1), nid(a, 0, b + 1)]),
                          (6, [nid(a, NY, b), nid(a + 1, NY, b), nid(a + 1, NY, b + 1), nid(a, NY, b + 1)])]
            if a < NX and b < NY:
                quads += [(4, [nid(a, b, 0), nid(a, b + 1, 0), nid(a + 1, b + 1, 0), nid(a + 1, b, 0)]),
                          (7, [nid(a, b, NZ), nid(a, b + 1, NZ), nid(a + 1, b + 1, NZ), nid(a + 1, b, NZ)])]
            for t, v in quads:
                w(f'{e} 3 2 {t} {t} ' + ' '.join(map(str, v)) + '\n')
                e += 1
    assert e - 1 == nq, (e - 1, nq)
    for k in range(NZ):
        for j in range(NY):
            for i in range(NX):
                v = [nid(i, j, k), nid(i + 1, j, k), nid(i + 1, j + 1, k), nid(i, j + 1, k),
                     nid(i, j, k + 1), nid(i + 1, j, k + 1), nid(i + 1, j + 1, k + 1), nid(i, j + 1, k + 1)]
                w(f'{e} 5 2 1 1 ' + ' '.join(map(str, v)) + ' \n')
                e += 1
    w('$EndElements\n')
