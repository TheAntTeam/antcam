# Local corridor 2D — mesh only near the toolpath

![Local corridor test](LOCAL_CORRIDOR_TEST.png)

## Esecuzione

```bash
cd src/antcam_rc4
.venv/bin/python tools/prototypes/local_corridor_test.py
```

## Setup

- stock 80 × 60 mm;
- path pocket rettangolare;
- tool circolare R3;
- mesh solo nel corridoio:

```text
path.buffer(tool_radius + 3 mm)
```

- banda fine:

```text
path.buffer(tool_radius + 1 mm)
```

- cella base 10 mm;
- cella minima 1.25 mm;
- le celle di bordo sono mantenute come poligoni clipati, senza triangolarle
  subito.

Fuori dal corridoio non viene costruita mesh: il materiale resta stock non
toccato.

## Risultato

```text
area corridoio:             1169.05 mm²
area meshata:               1169.05 mm²
area esterna non meshata:   3630.95 mm²
celle mesh:                  672
celle fini:                  628
```

Rimozione:

```text
celle rimosse:      316
celle parziali:     160
triangoli residui:  448
area rimossa:       592.26 mm²
area rimanente:     576.79 mm²
```

## Check

```text
PASS  mesh_area_matches_corridor
PASS  all_cells_inside_corridor
PASS  removed_cells_covered
PASS  partial_cells_not_covered
PASS  remaining_pieces_outside_swept
PASS  area_conserved_in_corridor
```

## File

```text
simulation/local_corridor.py
tools/prototypes/local_corridor_test.py
tests/test_local_corridor.py
docs/reports/simulation/LOCAL_CORRIDOR_TEST.png
docs/reports/simulation/LOCAL_CORRIDOR_TEST.json
```
