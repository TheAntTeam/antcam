# Documentazione AntCAM RC4

Stato dei moduli: **[STATUS.md](STATUS.md)**.

## Riferimento (attivi)

| Documento | Contenuto |
|---|---|
| [CAM_VISION_REPORT.md](CAM_VISION_REPORT.md) | visione, direttive D1–D10, architettura target, roadmap A–G |
| [ADR-001-solidcraft-kernel.md](ADR-001-solidcraft-kernel.md) | kernel geometrico unico, rimozione OCP (attuato) |
| [ADR-002-simulation-backends.md](ADR-002-simulation-backends.md) | backend di simulazione: heightfield = verifica, smooth_columns = vista |
| [ADR-003-sdf-backend.md](ADR-003-sdf-backend.md) | motore SDF come backend di verifica 3-D: sottosquadri, gouge, gambo/portautensile (attuato) |
| [PLAN_GPU_SDF.md](PLAN_GPU_SDF.md) | analisi del costo per frame e piano di porting su GPU (applicato) |
| [PLAN_SDF_NEXT.md](PLAN_SDF_NEXT.md) | SDF su GPU: Step A/B fatti (profili, corpo utensile, benchmark), poi verifica CAM (gouge/rest/collisioni), ADR-003 |
| [PLAN_SDF_NARROW_BAND.md](PLAN_SDF_NARROW_BAND.md) | narrow band (CPU): registro dei limiti, distanze lontane dal materiale, rest map e mesher sparso — **piano chiuso** |
| [PLAN_SDF_GPU_NARROW_BAND.md](PLAN_SDF_GPU_NARROW_BAND.md) | narrow band lato GPU: atlas di mattoni, allocatore nel compute shader, LOD — M1–M6 fatti: parità 0,0003 mm, rilascio dei mattoni, risoluzione scelta dal budget, CLI `--bricks` |
| [PYSIDE6_GL_FINDINGS.md](PYSIDE6_GL_FINDINGS.md) | bug del binding OpenGL di PySide6 e workaround |
| [RESEARCH_SIMULATION.md](RESEARCH_SIMULATION.md) | ricerca: simulazione realistica e leggera (dexel, voxel gerarchici, LOD, rendering heightfield) |
| [TOOLPATH_ENGINE_PRINCIPLES.md](TOOLPATH_ENGINE_PRINCIPLES.md) | motore toolpath clean-room, principi |
| [PLAN_RC4_STABILIZATION.md](PLAN_RC4_STABILIZATION.md) | **piano corrente**: stabilizzazione fasi 1–5 |
| [PLAN_STOCK_AWARE_PLANNER.md](PLAN_STOCK_AWARE_PLANNER.md) | **fase 6**: planner consapevole dello stock — sezione 2D, `MaterialState`, sgrossatura, fori dallo stato, ordinamento a punteggio (M1–M6) |
| [STATUS.md](STATUS.md) | maturità dei moduli, qualità, avanzamento piano |
| [REPORT_FINISHING_DEFECTS.md](REPORT_FINISHING_DEFECTS.md) | **analisi dei difetti di finitura**: registro cause/misure, matematica del ball-end (cuspide, pendenza, drop-cutter esatto, trim), strategie e proposta in 5 passi |
| `../kernel/PROVENANCE.md` | origine e regole di modifica del kernel |

## Piani di fase

| Documento | Stato |
|---|---|
| [PLAN_FASE_3_TOOLPATH.md](PLAN_FASE_3_TOOLPATH.md) | implementato (primitive in `toolpath/`) |
| [PLAN_WEEK_2_FEATURE_RECOGNITION.md](PLAN_WEEK_2_FEATURE_RECOGNITION.md) | implementato (`features/`) |
| [PLAN_WEEK_3_HEIGHTFIELD.md](PLAN_WEEK_3_HEIGHTFIELD.md) | implementato in parte; layout file superato; scelta backend: ADR-002 |
| [PLAN_FASE_4_FEATURE_SIM_ADAPTIVE.md](PLAN_FASE_4_FEATURE_SIM_ADAPTIVE.md) | in corso: feature e simulazione fatte, adaptive clearing da fare |

## Analisi e ricerca

| Documento | Contenuto |
|---|---|
| [SOLIDCRAFT_STEP_ANALYSIS.md](SOLIDCRAFT_STEP_ANALYSIS.md) | analisi dell'import STEP SolidCraft |
| [SOLIDCRAFT_FINE_MESH_BENCH.md](SOLIDCRAFT_FINE_MESH_BENCH.md) | benchmark mesh fine SolidCraft vs OCP |
| [SOLIDCRAFT_PYTHON_BINDING.md](SOLIDCRAFT_PYTHON_BINDING.md) | storico: studio e PoC del binding |
| [OPEN_SOURCE_CAM_LANDSCAPE.md](OPEN_SOURCE_CAM_LANDSCAPE.md), [OPEN_SOURCE_CAM_LESSONS.md](OPEN_SOURCE_CAM_LESSONS.md) | panorama CAM open source e lezioni |
| [STATE_OF_THE_ART_CHECK.md](STATE_OF_THE_ART_CHECK.md) | verifica stato dell'arte |

## Report

Generati dagli script in `../tools/` (prototipi in `../tools/prototypes/`); immagini e JSON accanto
al `.md`.

**Kernel** — [STEP_IMPORT_BENCH](reports/kernel/STEP_IMPORT_BENCH.md): import STEP kernel vs OpenCascade.

**Simulazione** — base di ADR-002:

- [BACKEND_BENCH](reports/simulation/BACKEND_BENCH.md): confronto dei backend su 5 job;
- [SDF_ENGINE_BENCH](reports/simulation/SDF_ENGINE_BENCH.md): motore SDF su GPU — scalabilità,
  errore dell'iso-superficie, costo dello sphere tracing, robustezza (`tools/sdf_engine_bench.py`);
- [SDF_STEP_D_BENCH](reports/simulation/SDF_STEP_D_BENCH.md): misure che decidono lo Step D — memoria del
  campo denso, costo di export mesh e campo pezzo, ottree della rasterizzazione (`tools/sdf_step_d_bench.py`);
- vista heightfield (Fase A): [HEIGHTFIELD_VIEW](reports/simulation/HEIGHTFIELD_VIEW.md);
- demo dei backend di produzione: [SIMULATION_DEMO](reports/simulation/SIMULATION_DEMO.md),
  [SIMULATION_SMOOTH_DEMO](reports/simulation/SIMULATION_SMOOTH_DEMO.md),
  [SIMULATION_3D_VIEWER](reports/simulation/SIMULATION_3D_VIEWER.md),
  [HEIGHTFIELD_PREVIEW](reports/simulation/HEIGHTFIELD_PREVIEW.md);
- prototipi (`simulation/experimental/`): [PRISM_MESH_PARETO](reports/simulation/PRISM_MESH_PARETO.md),
  [PLANAR_TOOL_TEST](reports/simulation/PLANAR_TOOL_TEST.md), [PLANAR_ZLAYERS_TEST](reports/simulation/PLANAR_ZLAYERS_TEST.md),
  [LOCAL_COLUMNS_3D_TEST](reports/simulation/LOCAL_COLUMNS_3D_TEST.md),
  [LOCAL_COLUMNS_REMOVE_TEST](reports/simulation/LOCAL_COLUMNS_REMOVE_TEST.md),
  [LOCAL_COLUMNS_Z_TEST](reports/simulation/LOCAL_COLUMNS_Z_TEST.md),
  [LOCAL_COLUMNS_PROFILES_Z_TEST](reports/simulation/LOCAL_COLUMNS_PROFILES_Z_TEST.md),
  [LOCAL_CORRIDOR_TEST](reports/simulation/LOCAL_CORRIDOR_TEST.md), [LOCAL_SHELL_TEST](reports/simulation/LOCAL_SHELL_TEST.md),
  [LOCAL_SMOOTH_TEST](reports/simulation/LOCAL_SMOOTH_TEST.md), [SWEPT_TUBE_3D_TEST](reports/simulation/SWEPT_TUBE_3D_TEST.md).
