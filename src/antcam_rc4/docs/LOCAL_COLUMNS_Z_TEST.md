# Local Z refinement at the toolpath plane

![Local Z columns](LOCAL_COLUMNS_Z_TEST.png)

## Regola

- piano Z alla quota del path (`Z=6`);
- sotto il path: colonna base unica, non toccata;
- sopra il path: Z discretizzata in layer da 1 mm;
- per ogni layer:
  - parte completamente dentro il tool → rimossa;
  - parte solo lambita → clip XY e mantenuta;
  - parte fuori → mantenuta;
- nessuna shell, nessun clipping delle facce sotto il path.

## Risultato

```text
z levels:          6, 7, 8, 9, 10 mm
kept columns:      2096
removed pieces:    1904
touched sources:    476
initial volume: 11690.52 mm³
remaining:       9321.47 mm³
removed:         2369.05 mm³
```

Il floor della cavità è la parte superiore delle colonne base, a `Z=6`.

## Check

```text
PASS  z_plane_at_path
PASS  above_layers_refined
PASS  volume_conserved
PASS  removed_only_above_path
PASS  clipped_outside_tool
```

## Rendering

OpenGL, mesh triangolata:

- grigio: base sotto il path;
- blu: materiale intatto sopra;
- arancione: materiale lambito/clippato;
- nessuna shell.
