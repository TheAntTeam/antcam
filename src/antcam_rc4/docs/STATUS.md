# Stato di AntCAM RC4

> **Unica fonte per lo stato dei moduli.** Aggiornala nello stesso commit che cambia lo stato.
> Visione e direttive: `CAM_VISION_REPORT.md`. Piano corrente: `PLAN_RC4_STABILIZATION.md`.
>
> Ultimo aggiornamento: 2026-12-05 (Step D: rasterizzazione a ottree del campo pezzo).

## Livelli di maturità

| Livello | Significato |
|---|---|
| **assente** | non esiste codice |
| **prototipo** | codice sperimentale; può sparire; non usato dal prodotto |
| **testato** | API stabile con test, ma non collegato al flusso utente |
| **integrato** | usato dal flusso utente (UI o CLI principale) |
| **prodotto** | integrato, documentato, con criteri di qualità/performance verificati |

## Moduli

| Modulo | Maturità | Righe | Test | Note |
|---|---|---:|---|---|
| `kernel/` (Rust, ex SolidCraft) | integrato | ~139k Rust | ~1.060 cargo test, `test_kernel_binding.py` | unico kernel; OpenCascade rimosso (guardia `test_no_opencascade.py`) |
| `geometry/` | integrato | ~280 | `test_geometry_step.py` | `load_step` → `PartModel` (B-rep + mesh + `tri_face` + spigoli), progresso |
| `part.py` | integrato | ~60 | `test_part.py` | `analyze_part`: import + feature per body |
| `preferences.py` | testato | ~110 | `test_preferences.py` (5) | preferenze fra un avvio e l'altro (JSON nella config di piattaforma, `ANTCAM_CONFIG` per override): oggi l'ultima cartella da cui è stato aperto uno STEP; cartelle sparite scartate |
| `ui/toolpath_viewer.py` (tab **CAM**) | integrato | ~450 | `test_toolpath_panel.py` (13) | generazione del percorso (automatica all'import, disattivabile; «Rigenera» esplicito) e vista del path attorno al pezzo con **lo stesso `MeshViewer` del tab STEP** (griglia, triade degli assi, stesse tinte) e la stessa disposizione (pezzo a sinistra, descrizione a destra); operazioni raggruppabili per **tipo di lavoro** o **utensile**, scheda dettagli (Ø, profondità, mosse, mm, rpm/feed con fonte, note) e log delle decisioni; click su un'operazione = ridisegno di sole linee (4-5 ms), il job va al tab Simulation solo quando quello viene mostrato |
| `ui/` | integrato | ~2.100 | `test_ui_smoke.py`, `test_sdf_gpu_panel.py` | viewer sul kernel con spigoli B-rep ed evidenziazione feature; tab Simulation = **`SdfGpuPanel`**, cioè lo *stesso* motore e gli stessi default di `antcam-sdf-gpu` (carving compute, tracing per pixel, utensile traslucido) |
| `features/` | integrato | ~2.850 | `test_features.py` (13), `test_part.py` | fori, tasche, slot, contorni, boss, smussi; lista in UI, selezione → facce evidenziate |
| `toolpath/` | testato | ~1.900 | `test_area_clearing.py`, `test_toolpath_phase3.py`, `test_tool_capabilities.py`, `test_motion.py` (7) | primitive 2D (clearing, rest, finishing, trocoidale, ordering) **+ `motion.py`** (fase 5.3): loop → `Move` con step-down, ingresso secondo capability (plunge/rampa lungo il contorno/elica), politica dei rapidi, feed dal calculator; verificato end-to-end con la simulazione; niente Z variabile oltre lo step-down, niente `Move` |
| `simulation/` — contratti, runner, timeline, render | integrato | — | `test_simulation_*.py`, `test_backend_contract.py` | contratto e rendering dell'unico backend di produzione |
| `simulation/` — backend `heightfield` | integrato | ~500 | `test_heightfield_backend.py`, `test_backend_contract.py` | **unico backend di prodotto**: verifica + vista (vettorizzato numpy) |
| `simulation/` — backend `sdf` (motore del playback di prodotto) | testato | ~430 | `test_sdf_backend.py` (12), `test_backend_contract.py` (variante `sdf_narrow_band`) | backend di **verifica 3-D** (ADR-003): sottosquadri, gouge vs pezzo, gambo/portautensile; motore denso o **narrow band** a mattoni (`narrow_band`, soglia 32 M celle) |
| `simulation/experimental/` | prototipo | ~2.600 | `tests/experimental/` (marker `experimental`) | `smooth_columns`, `prism_mesh`, `local_*`, `layered`, `planar`, `swept_tube`; fuori dall'API (usano oggetti Python per-colonna, vietati dalla regola vettorizzato/GPU) |
| `calculators/` | integrato (CLI) | 1.122 | `test_calculators.py` | `antcam-calc`; non collegato a un planner |
| `tooling/` | integrato (CLI) | 1.295 | `test_tooling.py` | `antcam-tool`; usura e sostituzione |
| `knowledge/` | integrato (CLI) | 978 | `test_knowledge.py` | `antcam-kb`, SQLite FTS5 |
| `simulation/sdf3d.py` | testato | ~230 | `test_sdf3d.py` (8) | motore SDF 3D (box + utensile, CSG), volume spazzato, campionamento vettorizzato di punti (`sample`), snapshot di lavorazione |
| `simulation/holder.py` | testato | ~250 | `test_holder.py` (11) | collisioni gambo/portautensile contro il campo materiale (step C1); demo visiva in `antcam-sdf-gpu --demo collision` e `tools/sdf_collision_demo.py`; da cablare nei backend (C4) |
| `simulation/banded.py` | testato | ~430 | `test_banded.py` (10) | narrow band a mattoni 8³ (step D2): stati solido/banda/aria, carving col box condiviso col motore denso, campionamento trilineare, `bound()` per mattone; parità col denso verificata |
| `simulation/pyramid.py` | testato | ~280 | `test_sdf_backend.py` (`test_pyramid_*`) | piramide di bande (M1): livelli = stesso motore a `2^ℓ·res`, top denso con distance transform, `sample_with_error`, `error_at`, errori dichiarati e verificati |
| `backends/sdf.py` — `local_refine` | testato | ~300 | `test_sdf_backend.py` (`test_local_refine_*`) | distanza esatta per le clearance (M4): screening con la piramide + EDT densa del segno esatto in un box attorno ai soli campioni in gioco |
| `sdf_metrics.rest_state_bricked` | testato | ~130 | `test_sdf_metrics.py` | rest map sul reticolo dei mattoni (punto 2): stessi volumi/regioni/bbox del denso senza copia del campo |
| `simulation/brick_atlas.py` | testato | ~250 | `test_brick_atlas.py` (6) | impacchettamento dei mattoni in un atlas 3D + sampler di riferimento per la GPU (M1 del piano GPU): campionamento identico a `BandedGrid.sample`, 34,7 MB invece di 199 MB a 0,05 mm sul blocco di test |
| `render.sdf_bricks_to_mesh` | testato | ~200 | `test_sdf_backend.py` (`test_rest_map_and_snapshot_*`) | mesher a cluster di mattoni (punto 3): superficie e numero di facce identici al mesher denso, 18 MB invece di 199 MB a 0,05 mm |
| `simulation/sdf_metrics.py` | testato | ~180 | `test_sdf_metrics.py` (7) | engagement e rest material dal campo SDF (step C3), stessi contratti del backend `heightfield` |
| `simulation/part_sdf.py` | testato | ~430 | `test_part_sdf.py` (6) | gouge/leftover contro il pezzo di progetto dalla mesh del kernel (step C2): rasterizzato + flood fill + distance transform; rasterizzazione a ottree (step D, shell identica alla esaustiva) |
| `ui/sdf_viewer.py` (`antcam-sdf-view`) | integrato | ~380 | smoke | mesh marching cubes dall'SDF: **fallback dichiarato** senza GL ≥ 4.3 (`PLAN_SDF_NEXT.md`, rischi) |
| `ui/sdf_gpu_viewer.py` — narrow band (`--bricks`) | integrato | ~760 | `tools/sdf_brick_parity.py` (0,0003 mm), `tools/sdf_brick_gpu.py` (0,0003 mm + saturazione) | vista GPU del campo a mattoni: **M2** atlas statico (immagini 2D), **M3** carving GPU con allocatore atomico, **M4** rilascio dei mattoni svuotati (free-list, `u_air_bound`); sonde `u_debug` 9–14 per la diagnosi; **M5** risoluzione scelta dal budget (`--brick-budget-mb`), **M6** CLI e misure (0,2 ms/frame a 0,2 mm) |
| `ui/sdf_gpu_viewer.py` (`antcam-sdf-gpu`, `SdfGpuPanel`/`SdfGpuWindow`) | integrato | ~900 | `tools/sdf_parity.py`, `tools/sdf_engine_bench.py` | **SDF su GPU**: carving del volume spazzato in compute shader (flat/ball/bull/vbit/drill) + rendering per-pixel; modalità debug per parità, iterazioni e quote di superficie |
| Job / Stock / WCS / Machine | parziale | ~90 | `test_planner.py` | `planner.Job` (parte, stock da bbox, operazioni, decisioni, fingerprint, JSON); **WCS, macchina, sovrametalli ancora no** |
| Planner (feature → operazioni) | **v0 + sgrossatura + finitura 3D** | ~350 | `test_planner.py` (6) | fori → elica (o punta se in catalogo), tasche → `clear_area`, contorno → profilatura passante con utensile scelto per sporgenza; ogni operazione entra dalla **propria faccia** (non dal piano pezzo) e il piano di sicurezza resta a livello stock; stock = bbox + 6 mm su X/Y (due raggi della fresa da profilo, altrimenti il contorno non ha materiale e l'utensile esce dallo stock); contorni passanti **offset verso l'esterno** di un raggio (prima tagliavano dentro il pezzo); **utensile scelto per foro** = il più largo ≤ 70 % del Ø del foro con lo stickout più corto che arriva in fondo (catalogo: Ø3.175/Ø6, anche long-reach 22/28 mm), quindi il foro Ø24×18 ora si lavora invece di essere saltato; **elica di ingresso dimensionata dal foro** (raggio = raggio foro − raggio utensile, orbita tangente interna) invece di metà del diametro utensile, che faceva uscire la fresa dal foro; **contorni a passate di 0,5 Ø** con rampa per livello (prima una passata unica da 18 mm, che sembrava una scala a 3 gradini) e **rientro sul tratto della rampa**: la rampa arriva al livello solo alla fine, quindi quello stesso tratto viene ripassato al livello (senza, restava una pellicola 0,3–2,6 mm sull'impronta); rapido fino a **0,5 mm sopra** la superficie e poi advancement in taglio; decisioni registrate per ogni scelta e ogni rinuncia. **Gap noti**: nessuna sgrossatura/facing (fori e tasche sotto il piano pezzo restano coperti di materiale: il piano lo scrive in `decisions`, il simulatore segnala i rapidi) e nessuna regola che imponga un utensile più piccolo del foro (un Ø3.175 elicoidale su un foro Ø3.175 sovra-asporta) |
| Motion layer (loop 2D → `Move`) | **fatto** | ~230 | `test_motion.py` (7) | `toolpath/motion.py`: step-down, ingresso secondo capability, ramp lungo il contorno, politica dei rapidi, feed dal calculator |
| Validazione / gate | assente | | | fase 5 |
| Post-processor / G-code | assente | | | fase 5 |
| AI decision layer | assente | | | roadmap D |

## Qualità

| Controllo | Stato |
|---|---|
| `ruff check` / `ruff format --check` | verde |
| `ty check` (src, tests, tools) | verde |
| `pytest` | 214 passati (24 con marker `experimental`) |
| `cargo test` kernel + geom | ~1.060 passati (~10 min) |
| CI | `ci.yml` (ruff, ty, pytest), `kernel.yml` (cargo test su modifiche al kernel) |

## Follow-up noti

- Motore SDF: **Step A e B completati** — profili flat/ball/bull/V-bit/drill con parità CPU↔GPU
  < 0,05 mm, volume spazzato esatto, corpo utensile illimitato verso l'alto (niente più "coperchio"
  nelle tasche profonde), valutazione quantitativa in `reports/simulation/SDF_ENGINE_BENCH.md`
  (errore iso-superficie ≤ 0,5 voxel, 6,5–8,1 campioni/pixel, 0,5–0,6 ms/frame fino a 60 M voxel).
  Il volume rimosso è il **corpo utensile** vero (cono limitato dal gambo, taglio fino a
  `flute_length_mm`), e il viewer ha l'overlay trasparente dell'utensile (`--tool`) per verificarlo.
  Step C completo: C1 (gambo/portautensile, `holder.py`), C2 (gouge/leftover, `part_sdf.py`), C3
  (engagement/rest, `sdf_metrics.py`) e C4 (backend `backends/sdf.py` + `ADR-003`). Il backend SDF è di
  **verifica**, non di vista: resta fuori dal flusso di prodotto finché il planner non chiederà gouge e
  collisioni d'assieme. Step D valutato con misure (`reports/simulation/SDF_STEP_D_BENCH.md`): il
  marching cubes su GPU, il half-res+upscale e l'AA **non hanno una necessità misurata** e non si fanno;
  la narrow band serve solo a 0,05 mm. È stato invece corretto il collo di bottiglia vero, la
  rasterizzazione del campo pezzo (`part_sdf._rasterize_shell`, ottree per triangolo: 3,8 s sul flange
  contro 9,6 s, shell identica alla esaustiva). Fatta anche la narrow band D2 (`simulation/banded.py`):
  a 0,05 mm il flange passa da 4,9 GB di campo denso a 206 MB allocati, con parità di segno, valori in
  banda, materiale e campionamento rispetto al motore denso; restano densi vista, marching cubes e
  buffer GPU. Resta l'attrezzaggio nella simulazione. La saturazione nei mattoni d'aria rompe le
  clearance del portautensile a risoluzione fine (falso positivo riprodotto): piano in
  `PLAN_SDF_NARROW_BAND.md`: **fatta** la piramide (M0–M3), quindi `narrow_band` + portautensile non dà
  più falsi positivi, e M4 (`local_refine`) decide anche la fascia di incertezza con una EDT locale
  esatta. Registro chiuso: rest map sui mattoni (punto 2) e mesher a cluster (punto 3) funzionano senza
  copia densa del campo.


- **Densità mesh** del mesher kernel su cilindri e piani (es. cilindro 48k triangoli contro 1,4k di OCP):
  parametri adattivi o intervento sul mesher (`reports/kernel/STEP_IMPORT_BENCH.md`).
- **Attrezzaggio nella simulazione** (morsa, staffe, piano macchina): il programma lo prevede — oggi
  l'unico ostacolo per le collisioni è lo stock — da modellare quando ci sarà il concetto di
  attrezzaggio/macchina (fase 5, insieme a Job/Stock/WCS).
- **Picking** di facce dal viewport (click → face id via `tri_face`): roadmap B.
- **Vista della simulazione** derivata dallo stato di verifica — Fase A (ricerca in `RESEARCH_SIMULATION.md`,
  dettagli e limiti in `HEIGHTFIELD_VIEW.md`):
  - [x] normali lisce dal gradiente, pareti dello stock piatte, mesh chiusa, backend selezionabile
  - [x] passo 1 — pareti "fittizie": normali orizzontali dove il gradiente è ripido
  - [x] passo 2 — colore stock/cut per vertice (+ AO baked)
  - [x] passo 3 — ambient occlusion baked nell'heightfield (celle sotto un vicino più alto)
  - [ ] SSAO/normal map a schermo vero (deferito: richiede FBO/passaggi fullscreen)
- Rinomina modulo `antcam_solidcraft` → `antcam_kernel` (opzionale, piano §1.2 punto 4).

## Piano di stabilizzazione

| Fase | Stato |
|---|---|
| 1 — Messa in sicurezza e riproducibilità | completata |
| 2 — Igiene di repository e documentazione | completata (riordino report in `docs/` rimandato alla fase 4) |
| 3 — Kernel unico, rimozione OCP | completata |
| 4 — Consolidamento simulazione | completata (ADR-002) |
| 5 — Walking skeleton end-to-end | da fare |

## Verifica del job intero (2026-12-06)

`simulation/job_runner.run_sequence` verifica un piano su **un solo stock**, operazione per operazione,
ognuna col proprio utensile. Sul flange: foro 0 → 827 mm³, fori 1-3 → **0 mm³**, contorno → 37 380 mm³,
1 collisione per foro (`rapid_through_material`). I fori sotto la faccia della piastra non sono asportabili
perché sopra di loro restano 13 mm di stock che nessuna operazione rimuove: manca la **sgrossatura/facing**
(19 `face_planar` saltate). È la stessa causa per cui il CAM salta molte lavorazioni e per cui il
simulatore non "vede" quei percorsi: la strategia di svuotamento è il prossimo passo.

### Rampe nella simulazione (2026-12-06)

La primitiva dell'SDF è una spazzata *orizzontale* abbassata a una quota: una rampa che avanza e
scende insieme può solo essere una scala. `segment_array` divideva per lunghezza (1 mm), quindi una
rampa da 3 mm in 17 mm usciva come gradini di 0,13–0,18 mm, visibili come righe sulla parete. Ora
divide **anche per profondità** (`DEPTH_TOLERANCE_MM = 0.02`): nessun gradino oltre 2 centesimi, costo
+40 % di stamp sul contorno (2 556 → 3 660). L'heightfield non aveva il problema: campiona la mossa
lungo il percorso a 0,25 mm con la quota interpolata.

Restano visibili, perché **fisici**, i gradoni di passata (0,5 Ø = 3 mm) e i **blocchi agli angoli dello
stock**: un profilo non può svuotare l'angolo vivo di un grezzo rettangolare intorno a un pezzo con
angoli raccordati. Serve la sgrossatura (le 19 `face_planar` saltate).

### Ordine di caricamento della carve (2026-12-06)

`carve_to` carvava subito anche quando il cambio utensile (o il cambio scena) era ancora in coda per il
paint: gli stamp nuovi non erano ancora sulla GPU, quindi si carvava **il path precedente**, e il paint
successivo azzerava il contatore. Effetto: la prima passata dopo un cambio utensile andava persa, e
un'operazione poteva sparire o restare a metà (il "mezzo foro" con la mezzaluna di materiale). Ora
`carve_to` mette la richiesta in `_pending_target` se c'è un caricamento in attesa, e il paint la esegue
dopo aver caricato gli stamp; il flag del cambio utensile non azzera più la richiesta.

### Prestazioni del simulatore: la regressione vera (2026-12-06)

La regressione era in `SdfGpuPanel._carve_job_to`: a ogni frame il ciclo **ripartiva dall'operazione 0**,
richiamava `set_tool` per ogni operazione già passata (che azzera il contatore) e la **ricarvava da capo**.
Il costo cresceva con l'avanzare della riproduzione: verso la fine ogni frame rifaceva ~10 000 stamp.

Ora il percorso è **incrementale**: si carva solo il delta fra posizione corrente e target, con
`_stage_start` che tiene l'offset dell'operazione in corso e `_advance_stage()` come unico punto che cambia
utensile. Misure (stesso job, fallback CPU, 11 353 stamp, 203 frame):

| | prima | ora |
|---|---|---|
| job completo | 15 399 ms (76 ms/frame) | **1 713 ms (8,4 ms/frame)** |
| ultimi 10 frame | ~10× il primo (rifacevano il prefisso) | 8,3 ms (come il primo, 12,2 ms) |
| salto a un'operazione | 76 ms | 127 ms (replay del prefisso, una volta) |

Ritirate anche le due modifiche precedenti che pesavano: `segment_array` è tornata alla divisione per
**lunghezza** (niente chunking per profondità) e il `flush_carve()` a ogni tick è stato rimosso (il
caricamento è inline in `set_tool`, un context switch per operazione).

### Rampe nella simulazione (2026-12-06)

La primitiva dell'SDF è una spazzata *orizzontale* abbassata a una quota: una rampa che avanza e
scende insieme può solo essere una scala. `segment_array` divideva per lunghezza (1 mm), quindi una
rampa da 3 mm in 17 mm usciva come gradini di 0,13–0,18 mm, visibili come righe sulla parete. Ora
divide **anche per profondità** (`DEPTH_TOLERANCE_MM = 0.02`): nessun gradino oltre 2 centesimi, costo
+40 % di stamp sul contorno (2 556 → 3 660). L'heightfield non aveva il problema: campiona la mossa
lungo il percorso a 0,25 mm con la quota interpolata.

Restano visibili, perché **fisici**, i gradoni di passata (0,5 Ø = 3 mm) e i **blocchi agli angoli dello
stock**: un profilo non può svuotare l'angolo vivo di un grezzo rettangolare intorno a un pezzo con
angoli raccordati. Serve la sgrossatura (le 19 `face_planar` saltate).

### Ordine di caricamento della carve (2026-12-06)

`carve_to` carvava subito anche quando il cambio utensile (o il cambio scena) era ancora in coda per il
paint: gli stamp nuovi non erano ancora sulla GPU, quindi si carvava **il path precedente**, e il paint
successivo azzerava il contatore. Effetto: la prima passata dopo un cambio utensile andava persa, e
un'operazione poteva sparire o restare a metà (il "mezzo foro" con la mezzaluna di materiale). Ora
`carve_to` mette la richiesta in `_pending_target` se c'è un caricamento in attesa, e il paint la esegue
dopo aver caricato gli stamp; il flag del cambio utensile non azzera più la richiesta.

### Prestazioni del simulatore: ripristinate (2026-12-06)

Due modifiche mie avevano moltiplicato il lavoro del motore, e sono state ritirate:

1. `segment_array` divideva i tratti **anche per profondità** (tolleranza 0,02 → 0,05 mm): riportata alla
   versione di HEAD, divisione **per lunghezza soltanto**. Una rampa torna a essere una scala con gradini
   di 0,13–0,18 mm: è il prezzo per non moltiplicare gli stamp.
2. `flush_carve()` a ogni tick e a ogni operazione: rimosso dal percorso caldo. Il caricamento avviene
   **inline in `set_tool`** (un solo context switch per operazione, e la carve in coda viene applicata
   *prima* di cambiare gli stamp, così non si perde né si carva con il path sbagliato).

Costo misurato qui (fallback CPU, `gpu_carve=False`): job completo 11 353 stamp in 203 frame, 76 ms/frame
(737 stamp/s); salto a un'operazione con replay del prefisso: 76 ms. Su GPU lo stesso job è nell'ordine
dei decimi di secondo. Il pannello ora dichiara **il motore attivo** in barra di stato (`motore GPU` /
`motore CPU (fallback)`) così il dato è visibile.

Resta della correzione sul foro: la chiusura dell'ingresso (overlap di un'orbita dopo l'elica, `ramp_length`
dopo la rampa) — costa ~14 % di stamp e toglie il cuneo di materiale all'ingresso del foro.
### Rampe nella simulazione (2026-12-06)

La primitiva dell'SDF è una spazzata *orizzontale* abbassata a una quota: una rampa che avanza e
scende insieme può solo essere una scala. `segment_array` divideva per lunghezza (1 mm), quindi una
rampa da 3 mm in 17 mm usciva come gradini di 0,13–0,18 mm, visibili come righe sulla parete. Ora
divide **anche per profondità** (`DEPTH_TOLERANCE_MM = 0.02`): nessun gradino oltre 2 centesimi, costo
+40 % di stamp sul contorno (2 556 → 3 660). L'heightfield non aveva il problema: campiona la mossa
lungo il percorso a 0,25 mm con la quota interpolata.

Restano visibili, perché **fisici**, i gradoni di passata (0,5 Ø = 3 mm) e i **blocchi agli angoli dello
stock**: un profilo non può svuotare l'angolo vivo di un grezzo rettangolare intorno a un pezzo con
angoli raccordati. Serve la sgrossatura (le 19 `face_planar` saltate).

### Ordine di caricamento della carve (2026-12-06)

`carve_to` carvava subito anche quando il cambio utensile (o il cambio scena) era ancora in coda per il
paint: gli stamp nuovi non erano ancora sulla GPU, quindi si carvava **il path precedente**, e il paint
successivo azzerava il contatore. Effetto: la prima passata dopo un cambio utensile andava persa, e
un'operazione poteva sparire o restare a metà (il "mezzo foro" con la mezzaluna di materiale). Ora
`carve_to` mette la richiesta in `_pending_target` se c'è un caricamento in attesa, e il paint la esegue
dopo aver caricato gli stamp; il flag del cambio utensile non azzera più la richiesta.

### Regressione di prestazioni e chiusura dell'ingresso (2026-12-06)

Il `flush_carve()` a ogni tick rallentava la riproduzione: ora si applica **una volta sola, prima di
cambiare utensile** (dentro un'operazione la coda cresce soltanto, quindi un flush per operazione basta).
La tolleranza di profondità dello `segment_array` passa da 0,02 a **0,05 mm** (20 volte sotto la griglia):
il job intero è tornato a 12 217 stamp (era 16 070), costruzione 0,02 s.

La chiusura dell'ingresso vale anche per **eliche**: dopo l'elica e il giro, il percorso ripassa alla quota
un arco pari a un'orbita intera (`overlap_length = 2πr`). La rampa lo faceva già; senza, l'ingresso del
foro lasciava un cuneo a profondità intermedie. Misure: 0 celle residue nell'impronta del contorno, 0
dentro ogni foro.

## Prossimo piano: planner consapevole dello stock

`docs/PLAN_STOCK_AWARE_PLANNER.md` — sei milestone (M1 sezione 2D, M2 `MaterialState`, M3 sgrossatura,
M4 fori dallo stato, M5 ordinamento a punteggio, M6 prodotto). Numeri di riferimento sul flange: pezzo
48 820 mm³, stock 196 992 mm³, **148 172 mm³ da asportare**; quote orizzontali 0 · 5 · 14,633 · 18 mm.

## Finitura (2026-12-06)

`geometry/part_height.py` (quota del pezzo per colonna, 0,5 mm) e `toolpath/surface_finishing.py`
(sfera: scallop → passo, drop-cutter → punta, raster zig-zag). Nel piano: sfera Ø3.175, cuspide 0,02 mm →
passo 0,50 mm, 2 759 mm di percorso, 2 502 mm³ rimossi, 0 collisioni; sulle facce oblique resta un
**rest mediano 0,00 mm** con gouge 0 (tolleranza mezza cella + pendenza × cella). Totale 146 322 mm³ su
148 172, 12 operazioni. Manca la finitura delle **pareti verticali** (sovrametallo 0,5 mm).

### Simulazione: gli stamp non entrano tutti in una texture (2026-12-06)

La texture delle primitive ha **una riga per stamp**, e il driver rifiuta texture più alte di
`GL_MAX_TEXTURE_SIZE` (16 384). La sgrossatura raggruppata ne ha **19 934**: il caricamento falliva in
silenzio e **l'operazione non veniva carvata** — nella simulazione si vedeva solo il foro Ø24 (3 654 stamp),
il più corto. Fix: `_job_stages` spezza un'operazione in blocchi da `MAX_STAMPS_PER_UPLOAD = 8000`, con lo
stesso utensile, e `_upload_stamps` ora **solleva** invece di fallire muto. Costruito così il job del flange
ha 13 stage (max 8 000 stamp) e la simulazione mostra tutta la sgrossatura.
