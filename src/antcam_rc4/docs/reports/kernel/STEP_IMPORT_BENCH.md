# Benchmark import STEP — kernel in-tree vs OpenCascade

> Registrato il 2026-12-01, prima della rimozione di OCP (fase 3 di `PLAN_RC4_STABILIZATION.md`).
> Generato con `tools/step_import_bench.py --ocp` (Linux x86_64, build release del kernel).
> Rigenerabile (solo kernel) con `uv run python tools/step_import_bench.py`.

## Sintesi

- **Robustezza**: 0 errori su 30 file per entrambi; il kernel segnala esplicitamente i body aperti
  (`planar_surf.stp`), OCP li scarta in silenzio (0 solidi).
- **Tempo**: kernel 6,3 s totali contro 86,3 s di OCP (≈ 14×). I casi patologici di OCP
  (`torus.step` 28,7 s, `rod_doubled_edge.step` 44,3 s, `plate_100_holes.step` 9,0 s) nel kernel
  restano sotto 1,1 s.
- **Densità della mesh** (follow-up): a parità di tolleranza il mesher del kernel produce molti più
  triangoli su cilindri e facce piane (es. `cylinder.step` 48.400 contro 1.436; box 124 contro 12),
  mentre è più leggero su tori e sfere. Non è un problema di correttezza ma di memoria GPU: da
  affrontare con parametri adattivi o nel mesher (vedi `docs/STATUS.md`).

## Dati

Tolleranza 0.05 mm, angolo 2.0°, mediana di 3 run (lettura + tessellazione).

| File | Kernel s | Bodies | Triangles | OCP s | OCP solids | OCP triangles | Note |
|---|---:|---:|---:|---:|---:|---:|---|
| `tests/data/step/bottle_opener.step` | 0.045 | 1 | 10,648 | 0.114 | 1 | 12,368 |  |
| `tests/data/step/flange.step` | 0.031 | 1 | 9,250 | 0.189 | 1 | 10,236 |  |
| `tests/data/step/mounting_spider.step` | 0.404 | 1 | 150,020 | 0.174 | 1 | 19,368 |  |
| `tests/data/step/planar_surf.stp` | 0.001 | 1 | 32 | 0.002 | 0 | 2 | solid 'shell_1': imported as an open body (the shell is not closed); body 1 (she |
| `tests/data/step/synthetic/boss.step` | 0.002 | 1 | 94 | 0.007 | 1 | 28 |  |
| `tests/data/step/synthetic/box_10x20x30.step` | 0.001 | 1 | 124 | 0.003 | 1 | 12 |  |
| `tests/data/step/synthetic/chamfer.step` | 0.009 | 1 | 5,148 | 0.098 | 1 | 4,348 |  |
| `tests/data/step/synthetic/closed_pocket.step` | 0.002 | 1 | 92 | 0.007 | 1 | 28 |  |
| `tests/data/step/synthetic/horizontal_hole.step` | 0.012 | 1 | 8,784 | 0.014 | 1 | 1,456 |  |
| `tests/data/step/synthetic/open_pocket.step` | 0.002 | 1 | 92 | 0.006 | 1 | 28 |  |
| `tests/data/step/synthetic/open_slot.step` | 0.002 | 1 | 116 | 0.007 | 1 | 28 |  |
| `tests/data/step/synthetic/torus.step` | 0.468 | 1 | 8,960 | 28.718 | 1 | 259,200 |  |
| `kernel/tests/step-conformance/cone_point.step` | 0.010 | 1 | 11,224 | 0.182 | 1 | 9,045 |  |
| `kernel/tests/step-conformance/cone_point_vertex.step` | 0.010 | 1 | 11,224 | 0.186 | 1 | 9,045 |  |
| `kernel/tests/step-conformance/cylinder.step` | 0.338 | 1 | 48,400 | 0.010 | 1 | 1,436 |  |
| `kernel/tests/step-conformance/cylinder_inch.step` | 0.348 | 1 | 48,400 | 0.011 | 1 | 1,436 |  |
| `kernel/tests/step-conformance/cylinder_nurbs.step` | 0.420 | 1 | 48,092 | 0.121 | 1 | 1,740 |  |
| `kernel/tests/step-conformance/cylinder_placed.step` | 0.346 | 1 | 48,360 | 0.011 | 1 | 1,436 |  |
| `kernel/tests/step-conformance/cylinder_seam.step` | 0.012 | 1 | 14,768 | 0.010 | 1 | 1,436 |  |
| `kernel/tests/step-conformance/cylinder_twice.step` | 0.613 | 2 | 96,760 | 0.011 | 2 | 2,872 |  |
| `kernel/tests/step-conformance/dome.step` | 0.079 | 1 | 16,191 | 0.611 | 1 | 33,869 |  |
| `kernel/tests/step-conformance/dome_nurbs.step` | 0.101 | 1 | 16,639 | 0.649 | 1 | 27,489 |  |
| `kernel/tests/step-conformance/far_cylinder.step` | 0.328 | 1 | 48,400 | 0.009 | 1 | 1,436 |  |
| `kernel/tests/step-conformance/grooved_shaft.step` | 1.104 | 1 | 391,088 | 1.156 | 1 | 903,436 |  |
| `kernel/tests/step-conformance/plate_100_holes.step` | 0.169 | 1 | 65,132 | 8.987 | 1 | 145,860 |  |
| `kernel/tests/step-conformance/sheet_disc.step` | 0.027 | 1 | 28,578 | 0.022 | 1 | 2,384 |  |
| `kernel/tests/step-conformance/tiny_pin.step` | 0.100 | 1 | 47,128 | 0.048 | 1 | 1,256 |  |
| `kernel/tests/step-conformance/torus_ring_nurbs.step` | 0.105 | 1 | 41,874 | 0.578 | 1 | 30,350 |  |
| `kernel/tests/step-conformance/washer.step` | 0.148 | 1 | 20,838 | 0.035 | 1 | 2,880 |  |
| `kernel/tests/step-regressions/rod_doubled_edge.step` | 1.032 | 1 | 8,368 | 44.296 | 1 | 2,482 |  |

Totale kernel: 6.272 s, errori 0.
Totale OCP: 86.270 s, errori 0.
