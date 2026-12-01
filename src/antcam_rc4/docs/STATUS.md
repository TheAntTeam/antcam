# Stato di AntCAM RC4

> **Unica fonte per lo stato dei moduli.** Aggiornala nello stesso commit che cambia lo stato.
> Visione e direttive: `CAM_VISION_REPORT.md`. Piano corrente: `PLAN_RC4_STABILIZATION.md`.
>
> Ultimo aggiornamento: 2026-12-01 (fasi 1–2 del piano di stabilizzazione completate).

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
| `kernel/` (Rust, ex SolidCraft) | testato | ~139k Rust | ~1.060 cargo test, `test_kernel_binding.py` | in-tree, build da sorgente; usato da `features/`, **non ancora dalla UI** |
| `step_import.py` (OCP) | integrato, **deprecato** | 315 | `test_step_import.py` | sorgente della mesh in UI; da sostituire con il kernel (fase 3) |
| `ui/` | integrato | 1.620 | `test_ui_smoke.py` | viewer STEP (OCP) + tab Simulation su job **demo** |
| `features/` | testato | 2.797 | `test_features.py` (13) | fori, tasche, slot, contorni, boss, smussi con confidenza; non esposto in UI |
| `toolpath/` | testato | 1.665 | `test_area_clearing.py`, `test_toolpath_phase3.py`, `test_tool_capabilities.py` | primitive 2D (clearing, rest, finishing, trocoidale, ordering); niente Z, niente `Move` |
| `simulation/` — contratti, runner, timeline, render | integrato | — | `test_simulation_*.py` | usati dalla tab Simulation |
| `simulation/` — backend `smooth_columns` | integrato | — | `test_smooth_columns_backend.py` | backend della UI |
| `simulation/` — backend `heightfield`, `prism_mesh` | testato | — | `test_heightfield_backend.py`, `test_prism_mesh_backend.py` | registrati, non usati dal prodotto (ADR-002 in fase 4) |
| `simulation/` — `local_*`, `layered`, `planar`, `swept_tube` | prototipo | ~1.500 | test dedicati | da spostare fuori dal package (fase 4) |
| `calculators/` | integrato (CLI) | 1.122 | `test_calculators.py` | `antcam-calc`; non collegato a un planner |
| `tooling/` | integrato (CLI) | 1.295 | `test_tooling.py` | `antcam-tool`; usura e sostituzione |
| `knowledge/` | integrato (CLI) | 978 | `test_knowledge.py` | `antcam-kb`, SQLite FTS5 |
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
| `ty check` (src, tests, tools) | verde; OCP escluso con override fino alla fase 3 |
| `pytest` | 126 passati |
| `cargo test` kernel + geom | ~1.060 passati (~10 min) |
| CI | `ci.yml` (ruff, ty, pytest), `kernel.yml` (cargo test su modifiche al kernel) |

## Piano di stabilizzazione

| Fase | Stato |
|---|---|
| 1 — Messa in sicurezza e riproducibilità | completata |
| 2 — Igiene di repository e documentazione | completata (riordino report in `docs/` rimandato alla fase 4) |
| 3 — Kernel unico, rimozione OCP | da fare |
| 4 — Consolidamento simulazione | da fare |
| 5 — Walking skeleton end-to-end | da fare |
