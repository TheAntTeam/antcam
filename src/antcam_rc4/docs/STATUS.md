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
| `ui/` | integrato | ~1.800 | `test_ui_smoke.py` | viewer sul kernel con spigoli B-rep ed evidenziazione feature; tab Simulation su job **demo** |
| `features/` | integrato | ~2.850 | `test_features.py` (13), `test_part.py` | fori, tasche, slot, contorni, boss, smussi; lista in UI, selezione → facce evidenziate |
| `toolpath/` | testato | 1.665 | `test_area_clearing.py`, `test_toolpath_phase3.py`, `test_tool_capabilities.py` | primitive 2D (clearing, rest, finishing, trocoidale, ordering); niente Z, niente `Move` |
| `simulation/` — contratti, runner, timeline, render | integrato | — | `test_simulation_*.py`, `test_backend_contract.py` | contratto e rendering dell'unico backend di produzione |
| `simulation/` — backend `heightfield` | integrato | ~500 | `test_heightfield_backend.py`, `test_backend_contract.py` | **unico backend di prodotto**: verifica + vista (vettorizzato numpy) |
| `simulation/` — backend `sdf` | testato | ~420 | `test_sdf_backend.py` (12), `test_backend_contract.py` (variante `sdf_narrow_band`) | backend di **verifica 3-D** (ADR-003): sottosquadri, gouge vs pezzo, gambo/portautensile; motore denso o **narrow band** a mattoni (`narrow_band`, soglia 32 M celle) |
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
| `ui/sdf_viewer.py` (`antcam-sdf-view`) | integrato | ~380 | smoke | mesh marching cubes dall'SDF (raster) |
| `ui/sdf_gpu_viewer.py` — narrow band (`--bricks`) | integrato | ~760 | `tools/sdf_brick_parity.py` (0,0003 mm), `tools/sdf_brick_gpu.py` (0,0003 mm + saturazione) | vista GPU del campo a mattoni: **M2** atlas statico (immagini 2D), **M3** carving GPU con allocatore atomico, **M4** rilascio dei mattoni svuotati (free-list, `u_air_bound`); sonde `u_debug` 9–14 per la diagnosi; **M5** risoluzione scelta dal budget (`--brick-budget-mb`), **M6** CLI e misure (0,2 ms/frame a 0,2 mm) |
| `ui/sdf_gpu_viewer.py` (`antcam-sdf-gpu`) | integrato | ~700 | `tools/sdf_parity.py`, `tools/sdf_engine_bench.py` | **SDF su GPU**: carving del volume spazzato in compute shader (flat/ball/bull/vbit/drill) + rendering per-pixel; modalità debug per parità, iterazioni e quote di superficie |
| Job / Stock / WCS / Machine | assente | | | fase 5 |
| Planner (feature → operazioni) | assente | | | fase 5 |
| Motion layer (loop 2D → `Move`) | assente | | | fase 5 |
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
