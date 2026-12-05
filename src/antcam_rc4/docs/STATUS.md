# Stato di AntCAM RC4

> **Unica fonte per lo stato dei moduli.** Aggiornala nello stesso commit che cambia lo stato.
> Visione e direttive: `CAM_VISION_REPORT.md`. Piano corrente: `PLAN_RC4_STABILIZATION.md`.
>
> Ultimo aggiornamento: 2026-12-05 (SDF GPU: profili completati, corpo utensile illimitato, benchmark §Step B).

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
| `simulation/experimental/` | prototipo | ~2.600 | `tests/experimental/` (marker `experimental`) | `smooth_columns`, `prism_mesh`, `local_*`, `layered`, `planar`, `swept_tube`; fuori dall'API (usano oggetti Python per-colonna, vietati dalla regola vettorizzato/GPU) |
| `calculators/` | integrato (CLI) | 1.122 | `test_calculators.py` | `antcam-calc`; non collegato a un planner |
| `tooling/` | integrato (CLI) | 1.295 | `test_tooling.py` | `antcam-tool`; usura e sostituzione |
| `knowledge/` | integrato (CLI) | 978 | `test_knowledge.py` | `antcam-kb`, SQLite FTS5 |
| `simulation/sdf3d.py` | testato | ~200 | `test_sdf3d.py` (8) | motore SDF 3D (box + utensile, CSG), volume spazzato, snapshot di lavorazione |
| `ui/sdf_viewer.py` (`antcam-sdf-view`) | integrato | ~380 | smoke | mesh marching cubes dall'SDF (raster) |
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
| `pytest` | 170 passati (24 con marker `experimental`) |
| `cargo test` kernel + geom | ~1.060 passati (~10 min) |
| CI | `ci.yml` (ruff, ty, pytest), `kernel.yml` (cargo test su modifiche al kernel) |

## Follow-up noti

- Motore SDF: **Step A e B completati** — profili flat/ball/bull/V-bit/drill con parità CPU↔GPU
  < 0,05 mm, volume spazzato esatto, corpo utensile illimitato verso l'alto (niente più "coperchio"
  nelle tasche profonde), valutazione quantitativa in `reports/simulation/SDF_ENGINE_BENCH.md`
  (errore iso-superficie ≤ 0,5 voxel, 6,5–8,1 campioni/pixel, 0,5–0,6 ms/frame fino a 60 M voxel).
  Prossimi: Step C — collisioni portautensile, gouge vs pezzo, engagement/rest, backend `sdf` +
  ADR-003.


- **Densità mesh** del mesher kernel su cilindri e piani (es. cilindro 48k triangoli contro 1,4k di OCP):
  parametri adattivi o intervento sul mesher (`reports/kernel/STEP_IMPORT_BENCH.md`).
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
