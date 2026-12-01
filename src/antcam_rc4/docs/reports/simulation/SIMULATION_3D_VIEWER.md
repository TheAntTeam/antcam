# 3D simulation playback — PrismMeshBackend

![Simulation viewer](SIMULATION_VIEWER.png)

## Integrazione nella MainWindow

![Main window simulation](MAIN_WINDOW_SIMULATION.png)

La UI principale RC4 ora ha due tab:

- `STEP`;
- `Simulation`.

### Demo disponibili

- `Pocket 30×18 · flat 3.175 mm`
- `V-bit engraving · 30° cone`
- `Ball-end relief · Ø12 mm demo`

V-bit:

![V-bit demo](SIMULATION_VBIT_DEMO.png)

Ball end:

![Ball-end demo](SIMULATION_BALL_DEMO.png)

Il tab `Simulation` contiene:

- viewer OpenGL 3D;
- demo combo con pocket, V-bit e ball end;
- tool combo con utensili demo:
  - flat 3.175 mm;
  - ball 6 mm;
  - ball 12 mm (demo, per rendere visibile la sfera);
  - bull 6 mm R1;
  - V-bit 30°;
  - drill 2 mm;
- slider temporale;
- play/pause;
- reset;
- frame corrente, punta, volume.

Per aprirlo:

```text
View → Simulation demo
```

oppure il pulsante `Simulation demo` nella toolbar.

## Avvio standalone

```bat
uv run --project src\antcam_rc4 antcam-sim demo --viewer --no-png
```

oppure, da `src/antcam_rc4`:

```bat
.venv\Scripts\python -m antcam_rc4.simulation.cli demo --viewer --no-png
```

Si apre una finestra demo separata con:

- stock 3D;
- pocket/slot iniziale da FeatureGraph;
- fresa flat Ø4;
- traiettoria raster;
- rimozione materiale durante il playback;
- play/pause/reset;
- volume residuo;
- camera orbitante.

## Modalità

La prima versione usa **playback precalcolato**:

```text
PrismMeshBackend
  → SimulationTimeline
  → RenderScene
  → OpenGL viewer
```

La simulazione viene eseguita prima, poi il viewer riproduce i frame a circa
30 FPS. Questo evita di fare boolean/remesh dentro il loop grafico.

La simulazione **live** è possibile per mesh piccole, ma non è la modalità
predefinita.

## Wireframe di cubi e prismi

Il checkbox `Wireframe` mostra gli spigoli di tutti i prismi:

- verde: prisma quad;
- arancione: prisma triangolare;
- blu: poligono di taglio.

![V-bit wireframe](SIMULATION_VBIT_WIREFRAME.png)

![Ball wireframe](SIMULATION_BALL_WIREFRAME.png)

Il wireframe disegna gli spigoli senza depth occlusion, quindi si vedono anche
le strutture interne. È uno strumento di debug, non una modalità di presentazione.

## Architettura

```text
simulation/timeline.py   → frame, tool tip, snapshot, path
simulation/render.py     → RenderMesh / RenderScene / tool mesh
ui/simulation_viewer.py  → OpenGL viewer + playback window
```

Nessuno di questi moduli importa OCP o `step_import`.

## Cosa viene mostrato

- materiale residuo: solido grigio/blu;
- utensile: cilindro flat;
- traiettoria: linee arancioni;
- volume rimosso: assenza di materiale, non ghost separato;
- layer e prismi: conversione a triangoli nel `RenderScene`.

## Limiti attuali

- playback, non live;
- nessun holder/spindle;
- nessun ghost del materiale rimosso;
- utensile flat nella demo;
- nessuna sezione/cutaway;
- camera e fit di base;
- il tab Simulation usa dati demo, non un job utente;
- il viewer standalone esiste ancora ma quello principale è nella MainWindow.

## Prossimi passi

1. controllo velocità playback;
2. contatore volume rimosso in tempo reale;
3. utensile ball/bull/vbit/drill già supportato dal mesh di rivoluzione;
4. live simulation su mesh piccole;
5. eventuale ghost del volume rimosso;
6. integrazione nel viewer principale.
