# Documentazione AntCAM RC4

Stato dei moduli: **[STATUS.md](STATUS.md)**.

## Riferimento (attivi)

| Documento | Contenuto |
|---|---|
| [CAM_VISION_REPORT.md](CAM_VISION_REPORT.md) | visione, direttive D1–D10, architettura target, roadmap A–G |
| [ADR-001-solidcraft-kernel.md](ADR-001-solidcraft-kernel.md) | kernel geometrico unico, rimozione OCP |
| [TOOLPATH_ENGINE_PRINCIPLES.md](TOOLPATH_ENGINE_PRINCIPLES.md) | motore toolpath clean-room, principi |
| [PLAN_RC4_STABILIZATION.md](PLAN_RC4_STABILIZATION.md) | **piano corrente**: stabilizzazione fasi 1–5 |
| [STATUS.md](STATUS.md) | maturità dei moduli, qualità, avanzamento piano |
| `../kernel/PROVENANCE.md` | origine e regole di modifica del kernel |

## Piani di fase

| Documento | Stato |
|---|---|
| [PLAN_FASE_3_TOOLPATH.md](PLAN_FASE_3_TOOLPATH.md) | implementato (primitive in `toolpath/`) |
| [PLAN_WEEK_2_FEATURE_RECOGNITION.md](PLAN_WEEK_2_FEATURE_RECOGNITION.md) | implementato (`features/`) |
| [PLAN_WEEK_3_HEIGHTFIELD.md](PLAN_WEEK_3_HEIGHTFIELD.md) | implementato in parte; layout file superato; scelta backend rivista in ADR-002 (fase 4) |
| [PLAN_FASE_4_FEATURE_SIM_ADAPTIVE.md](PLAN_FASE_4_FEATURE_SIM_ADAPTIVE.md) | in corso: feature e simulazione fatte, adaptive clearing da fare |

## Analisi e ricerca

| Documento | Contenuto |
|---|---|
| [SOLIDCRAFT_STEP_ANALYSIS.md](SOLIDCRAFT_STEP_ANALYSIS.md) | analisi dell'import STEP SolidCraft |
| [SOLIDCRAFT_FINE_MESH_BENCH.md](SOLIDCRAFT_FINE_MESH_BENCH.md) | benchmark mesh fine SolidCraft vs OCP |
| [SOLIDCRAFT_PYTHON_BINDING.md](SOLIDCRAFT_PYTHON_BINDING.md) | storico: studio e PoC del binding |
| [OPEN_SOURCE_CAM_LANDSCAPE.md](OPEN_SOURCE_CAM_LANDSCAPE.md), [OPEN_SOURCE_CAM_LESSONS.md](OPEN_SOURCE_CAM_LESSONS.md) | panorama CAM open source e lezioni |
| [STATE_OF_THE_ART_CHECK.md](STATE_OF_THE_ART_CHECK.md) | verifica stato dell'arte |
| [PRISM_MESH_PARETO.md](PRISM_MESH_PARETO.md) | Pareto delle rappresentazioni di stock (in revisione con ADR-002) |
| [reports/kernel/STEP_IMPORT_BENCH.md](reports/kernel/STEP_IMPORT_BENCH.md) | benchmark import STEP kernel vs OpenCascade (prima della rimozione) |

## Report di prototipi e demo (simulazione)

Generati dagli script in `../tools/`; immagini e JSON accanto al `.md`. Verranno riordinati in
`docs/reports/` insieme al consolidamento della simulazione (fase 4).

- Backend e demo: [SIMULATION_DEMO.md](SIMULATION_DEMO.md), [SIMULATION_SMOOTH_DEMO.md](SIMULATION_SMOOTH_DEMO.md),
  [SIMULATION_3D_VIEWER.md](SIMULATION_3D_VIEWER.md), [HEIGHTFIELD_PREVIEW.md](HEIGHTFIELD_PREVIEW.md)
- Prototipi: [PLANAR_TOOL_TEST.md](PLANAR_TOOL_TEST.md), [PLANAR_ZLAYERS_TEST.md](PLANAR_ZLAYERS_TEST.md),
  [LOCAL_COLUMNS_3D_TEST.md](LOCAL_COLUMNS_3D_TEST.md), [LOCAL_COLUMNS_REMOVE_TEST.md](LOCAL_COLUMNS_REMOVE_TEST.md),
  [LOCAL_COLUMNS_Z_TEST.md](LOCAL_COLUMNS_Z_TEST.md), [LOCAL_COLUMNS_PROFILES_Z_TEST.md](LOCAL_COLUMNS_PROFILES_Z_TEST.md),
  [LOCAL_CORRIDOR_TEST.md](LOCAL_CORRIDOR_TEST.md), [LOCAL_SHELL_TEST.md](LOCAL_SHELL_TEST.md),
  [LOCAL_SMOOTH_TEST.md](LOCAL_SMOOTH_TEST.md), [SWEPT_TUBE_3D_TEST.md](SWEPT_TUBE_3D_TEST.md)
