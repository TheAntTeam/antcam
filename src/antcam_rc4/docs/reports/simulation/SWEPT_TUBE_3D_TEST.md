# 3D local swept-tube reference

![3D swept tube](SWEPT_TUBE_3D_TEST.png)

## Esecuzione

```bash
cd src/antcam_rc4
.venv/bin/python tools/prototypes/swept_tube_3d_test.py
```

## Setup

- path rettilineo lungo X, lunghezza 20 mm;
- flat tool R3;
- mesh locale solo nel tubo `R3 + 3 mm`;
- cross-section YZ non conforme, fine 1.25 mm;
- nessun layer Z globale;
- rimozione del cilindro interno R3;
- celle parziali clipate/triangolate;
- estrusione dei triangoli residui in prismi triangolari lungo X.

## Risultato

```text
cross-section cells:   162
removed cells:         10
partial cells:         20
untouched cells:      132
remaining triangles:  560
prisms:               560
cross-section area:   113.05 mm²
removed area:          28.26 mm²
remaining area:        84.79 mm²
removed volume:       565.26 mm³
remaining volume:    1695.78 mm³
```

Check:

```text
PASS area_conserved
PASS removed_cylinder_area
PASS remaining_outside_tool
PASS prism_volume_matches
PASS local_tube_only
```

## Limiti

Questo prototipo copre solo:

- path rettilineo;
- flat tool;
- sezione costante;
- estrusione lungo X.

Non copre ancora:

- path 3D generico;
- ball/V-bit/bull/drill;
- frame locali lungo una polilinea;
- chiusura verso lo stock esterno;
- integrazione nel backend di simulazione.
