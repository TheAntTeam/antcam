# Simulation demo — PrismMeshBackend

![Simulation demo](SIMULATION_DEMO.png)

Esegui:

```bash
cd src/antcam_rc4
.venv/bin/python -m antcam_rc4.simulation.cli demo \
  --out simulation_demo.json \
  --png simulation_demo.png

# solo viewer 3D, senza PNG
uv run --project src/antcam_rc4 antcam-sim demo --viewer --no-png
```

oppure, con il comando installato:

```bash
uv run --project src/antcam_rc4 antcam-sim demo \
  --out simulation_demo.json \
  --png simulation_demo.png
```

## Cosa fa

1. costruisce uno stock `60×40×10 mm`;
2. costruisce una feature pocket `30×18 mm`, floor a `8 mm`;
3. converte `FeatureGraph → PrismMeshBackend`:
   - 5 layer Z da 2 mm;
   - quadtree XY non conforme;
   - boundary cell triangolari;
4. genera una lavorazione raster con flat Ø4 mm;
5. simula la rimozione fino a `z = 6 mm`;
6. scrive report JSON e PNG dei layer.

## Risultato demo

```text
moves:                  5
cut length:             130 mm
removed volume:         943.03 mm³
rest excess:            7576.97 mm³
engagement samples:     5
avg radial fraction:    0.863
max radial fraction:    0.998
collisions:             0
```

Layer:

| Layer | Prismi | Volume |
|---|---:|---:|
| 0–2 mm | 234 | 4800 mm³ |
| 2–4 mm | 234 | 4800 mm³ |
| 4–6 mm | 234 | 4800 mm³ |
| 6–8 mm | 465 | 3856.97 mm³ |
| 8–10 mm | 218 | 3720 mm³ |

Il PNG mostra la sezione XY per ogni layer: i prismi quad sono celle piene, gli
arancioni sono celle di bordo triangolari.

Report completo: [SIMULATION_DEMO.json](SIMULATION_DEMO.json).

## Nota

La simulazione è ancora una prima iterazione:

- taglio per layer;
- profilo utensile applicato alla cella;
- nessun YZ/XZ;
- nessun 4° asse.
