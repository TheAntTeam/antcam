# Simulation demos — smooth_columns backend

> Nota (ADR-002): il viewer 3D ora si apre con `antcam-sim-view --demo <job>`; `antcam-sim` produce
> solo report JSON/PNG e non ha più l'opzione `--viewer`.

![Pocket smooth columns](SIMULATION_SMOOTH_POCKET.png)

![V-bit smooth columns](SIMULATION_SMOOTH_VBIT.png)

![Ball smooth columns](SIMULATION_SMOOTH_BALL.png)

## Comandi

Da `src/antcam_rc4`:

```bash
# demo pocket: report + PNG + viewer 3D
.venv/bin/python -m antcam_rc4.simulation.cli demo \
  --demo pocket --out /tmp/pocket.json --png /tmp/pocket.png --viewer

# V-bit
.venv/bin/python -m antcam_rc4.simulation.cli demo \
  --demo vbit --out /tmp/vbit.json --png /tmp/vbit.png --viewer

# ball
.venv/bin/python -m antcam_rc4.simulation.cli demo \
  --demo ball --out /tmp/ball.json --png /tmp/ball.png --viewer
```

Con il comando installato nell'ambiente:

```bash
antcam-sim demo --demo pocket --viewer --no-png
```

Su Windows, da `src\antcam_rc4`:

```bat
.venv\Scripts\python -m antcam_rc4.simulation.cli demo --demo pocket --viewer
```

## V-bit: contorno corretto

Per un V-bit il taglio a quota stock non è il footprint completo del tool.
Il contorno corretto è:

```text
r_stock = tip_radius + (z_stock - z_tip) * tan(v_angle / 2)
cut_region = toolpath.buffer(r_stock)
```

Le colonne vengono divise sul bordo di `cut_region`; il bordo ha
`top_z = z_stock`. In questo modo la V non è più agganciata alla griglia XY
delle celle e non compaiono dentellature.

## Cosa cambia rispetto a PrismMesh

Il backend attivo per demo e UI è `smooth_columns`:

- stock completo `60×40×10 mm`;
- mesh di base grossolana fuori dall’area di taglio;
- refine locale solo nell’envelope di taglio a quota stock;
- top surface continua per vertice, senza layer Z;
- rimozione incrementale delle colonne a ogni move;
- snapshot immutabili per il playback;
- rendering separato stock/cut.

La mesh è **simulation-only**: non è B-rep e non viene usata per lo STEP.

## Parametri utili

```text
--base-cell 10       cella grossolana dello stock
--min-cell 0.5       cella fine nell'envelope di taglio
--stepover 2         passo raster pocket
--floor 6            quota fondo pocket
```

Per un check più fine:

```bash
antcam-sim demo --demo vbit --min-cell 0.25 --no-png --viewer
```

## Output atteso

Il report contiene `backend="smooth_columns"`, `columns`, `snapshot`,
`removed_volume_mm3`, `rest_excess_mm3`, engagement e fingerprint.

La UI principale ha la tab **Simulation**: il pannello costruisce la timeline
con lo stesso backend e mostra Play/Pause, slider, toolpath e wireframe.

## CPU vs GPU

La simulazione geometrica (Shapely, aggiornamento colonne, contorni) è CPU:
è logica branchy, non adatta a un porting GPU diretto.

Il rendering è OpenGL 3.3 su GPU. Se durante il playback il processo Python
sale di CPU, il costo è nella ricostruzione della scena e nell'upload VBO, non
nel raster.

La UI ora ha una cache LRU delle `RenderScene`: slider, replay e toggle
toolpath/wireframe non ricostruiscono la mesh se la scena è già in cache.
Il renderer OpenGL è esposto da `SimulationViewer.renderer_name`.

Per un ulteriore salto GPU la strada è tenere la topologia in VBO statico e
aggiornare solo l'attributo Z / usare instancing; non è ancora implementato.
