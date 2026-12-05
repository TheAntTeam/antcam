# simulation — pluggable material simulation

Questa cartella separa nettamente:

```text
ToolProfile      geometria dell’utensile
MaterialBackend  rappresentazione del materiale
SimulationRunner orchestrazione moves/metriche
registry         sostituzione del backend
```

Il runner non conosce la Z-map. Il **solo backend di prodotto è `heightfield`** (vettorizzato numpy,
verifica + vista). `smooth_columns`, `prism_mesh` e i prototipi sono in `experimental/`: usano
oggetti Python per-colonna (Shapely) e violano la regola vettorizzato/GPU di `AGENTS.md`.

## Struttura

```text
simulation/
├── contracts.py              # Move, StockBounds, results, Protocol
├── profiles.py               # flat/ball/bull/vbit/drill
├── holder.py                 # collisioni gambo/portautensile contro il campo materiale (step C1)
├── sdf_metrics.py            # engagement e rest material dal campo SDF (step C3)
├── part_sdf.py               # SDF del pezzo di progetto (mesh del kernel) + gouge/leftover (step C2)
├── sdf3d.py                  # motore SDF denso (box + utensile, CSG) e volume spazzato
├── banded.py                 # SDF a narrow band (mattoni 8³) per pezzi grandi a 0,05 mm (step D2)
├── runner.py                 # simulation loop backend-agnostic
├── registry.py               # register/create backend (prodotto: heightfield)
├── timeline.py               # playback precalcolato (snapshot per frame)
├── render.py                 # heightfield → RenderMesh (vettorizzato) + SelfRendering
├── demo.py, cli.py           # demo heightfield e CLI antcam-sim (report JSON/PNG, niente Qt)
├── backends/
│   ├── heightfield.py        # Z-map regolare (vettorizzato) — unico backend di prodotto
│   └── sdf.py               # campo SDF 3-D — backend di verifica (ADR-003)
└── experimental/             # smooth_columns, prism_mesh, local_*, layered, planar, swept_tube
```

## Backend protocol

Un backend deve implementare:

```python
bounds: StockBounds
capabilities: BackendCapabilities
apply_move(move, tool) -> RemovalDelta
rest_state(target_z_mm) -> RestState
engagement_at(point, tool) -> EngagementSample
collision_checks(move, tool, move_index) -> tuple[CollisionIssue, ...]
fingerprint() -> str
snapshot() -> Any
```

`snapshot()` è volutamente `Any`: un backend heightfield restituisce array
`z`, un backend a prismi può restituire vertici/indici/prismi, un backend voxel
può restituire una griglia 3D.

## Aggiungere un backend

Esempio futuro `prism_mesh`:

```python
class PrismMeshBackend:
    @property
    def bounds(self) -> StockBounds: ...

    def apply_move(self, move, tool) -> RemovalDelta:
        # taglio dei prismi attraversati dal volume spazzato
        ...

    def rest_state(self, target_z_mm) -> RestState:
        # triangoli/prismi sopra target, volume e regioni
        ...

    def engagement_at(self, point, tool) -> EngagementSample:
        # intersezione utensile/materiale locale
        ...

    def snapshot(self):
        return mesh_vertices, mesh_triangles, prism_ids
```

Poi:

```python
from antcam_rc4.simulation import register_backend

register_backend("prism_mesh", lambda bounds, cfg: PrismMeshBackend(bounds, **cfg))
```

Il `SimulationRunner`, i move, i profili utensile e i risultati comuni restano
gli stessi.

## Perché è adatto a mesh non conformi / prismi triangolari

Il contratto non impone:

- una griglia regolare;
- una sola quota per XY;
- celle cubiche;
- una risoluzione globale.

Un backend a prismi triangolari può:

- rappresentare pareti incluse e raccordi con topologia non uniforme;
- avere prismi di dimensioni diverse;
- mantenere facce verticali reali;
- gestire meglio gli spigoli;
- usare `snapshot()` per il renderer mesh.

L’unico requisito è rispettare i metodi del protocollo.

## Verso un backend a mesh ibrida

La direzione successiva è una mesh non conforme in stile MFEM, ma custom:

- celle XY adattive;
- celle di bordo sostituite da prismi a base triangolare;
- base orientabile XY / YZ / XZ;
- elementi lineari;
- refine locale vicino a curve e raccordi.

Prototipo e Pareto:

- [PRISM_MESH_PARETO.md](../../../docs/reports/simulation/PRISM_MESH_PARETO.md)
- [PRISM_MESH_PARETO.md](../../../docs/reports/simulation/PRISM_MESH_PARETO.md)
- script: `tools/prototypes/prism_mesh_preview.py`

## Test 2D di riferimento

Prima del backend 3D c'è un test isolato 2D:

- mesh quadtree non conforme;
- refine a 1.25 mm nella banda `tool_radius + 1 mm`;
- tool circolare spazzato lungo un path pocket;
- elenco delle celle toccate.

Script:

```bash
cd src/antcam_rc4
.venv/bin/python tools/prototypes/planar_tool_test.py
```

Dettaglio: [PLANAR_TOOL_TEST.md](../../../docs/reports/simulation/PLANAR_TOOL_TEST.md).

## Local corridor

La mesh può essere limitata solo al corridoio del toolpath:

- `build_local_corridor`;
- `remove_tool_from_corridor`;
- fuori dal corridoio non viene costruita mesh.

Dettaglio: [LOCAL_CORRIDOR_TEST.md](../../../docs/reports/simulation/LOCAL_CORRIDOR_TEST.md).

## Test depth Z

Il test `tools/prototypes/layered_z_test.py` applica la stessa mesh XY su layer Z:

- sezione efficace ball per layer;
- rimozione completa delle celle coperte;
- clipping/triangolazione delle celle parziali.

Dettaglio: [PLANAR_ZLAYERS_TEST.md](../../../docs/reports/simulation/PLANAR_ZLAYERS_TEST.md).

## Local corridor 2.5D

`simulation/local_columns.py` estende il corridoio 2D a colonne verticali:

- nessun layer Z globale;
- top surface locale per colonna;
- tool che abbassa la top;
- check volume.

Dettaglio: [LOCAL_COLUMNS_3D_TEST.md](../../../docs/reports/simulation/LOCAL_COLUMNS_3D_TEST.md).

## Smooth top (no Z layers)

`local_smooth.py` valuta la quota superiore per vertice dal profilo del tool:
niente layer Z intermedi e niente scalini.

Dettaglio: [LOCAL_SMOOTH_TEST.md](../../../docs/reports/simulation/LOCAL_SMOOTH_TEST.md).

## Backend `smooth_columns`

`backends/smooth_columns.py` è il backend usato dalle demo e dalla UI:

- stock completo;
- base grossolana fuori dall’area di taglio;
- refine locale nell’envelope di taglio;
- top surface continua per vertice;
- snapshot immutabili per il playback.

Demo: [SIMULATION_SMOOTH_DEMO.md](../../../docs/reports/simulation/SIMULATION_SMOOTH_DEMO.md).

## Z refinement locale

`local_columns_z.py` crea un piano Z alla quota del path e discretizza solo
sopra; sotto resta una base intatta.

Dettaglio: [LOCAL_COLUMNS_Z_TEST.md](../../../docs/reports/simulation/LOCAL_COLUMNS_Z_TEST.md).

## Profili V-bit / ball con Z refinement

Test Z-refined con V-bit e ball:

- piano Z al path;
- layer fini sopra;
- clip XY con raggio efficace per layer;
- rendering OpenGL.

Dettaglio: [LOCAL_COLUMNS_PROFILES_Z_TEST.md](../../../docs/reports/simulation/LOCAL_COLUMNS_PROFILES_Z_TEST.md).

## Rimozione diretta delle colonne

La shell può essere evitata: si rimuovono solo le colonne completamente dentro
il tool, le altre restano con le facce originali. Le colonne toccate sono
colorate diversamente.

Dettaglio: [LOCAL_COLUMNS_REMOVE_TEST.md](../../../docs/reports/simulation/LOCAL_COLUMNS_REMOVE_TEST.md).

## Shell di chiusura

`simulation/local_shell.py` chiude le colonne locali:

- top/bottom;
- pareti laterali;
- edge incidence;
- check volume.

Dettaglio: [LOCAL_SHELL_TEST.md](../../../docs/reports/simulation/LOCAL_SHELL_TEST.md).

## Test 3D swept tube

Prototipo 3D locale:

- path rettilineo;
- flat tool;
- mesh solo nel tubo;
- sezione YZ non conforme;
- rimozione/clipping e prismi triangolari.

Dettaglio: [SWEPT_TUBE_3D_TEST.md](../../../docs/reports/simulation/SWEPT_TUBE_3D_TEST.md).

## CLI demo

```bash
cd src/antcam_rc4
.venv/bin/python -m antcam_rc4.simulation.cli demo
```

oppure:

```bash
uv run --project src/antcam_rc4 antcam-sim demo
```

Genera `simulation_demo.json` e `simulation_demo.png`.
Dettaglio: [SIMULATION_DEMO.md](../../../docs/reports/simulation/SIMULATION_DEMO.md).

Viewer 3D demo:

```bash
uv run --project src/antcam_rc4 antcam-sim-view --demo pocket
```

Dettaglio: [SIMULATION_3D_VIEWER.md](../../../docs/reports/simulation/SIMULATION_3D_VIEWER.md).

## Backend heightfield attuale

`HeightfieldBackend`:

- griglia regolare di quote `z`;
- una quota per cella XY;
- `max_cells` con clamp della risoluzione;
- profili flat/ball/bull/vbit/drill;
- rimozione di segmenti a Z costante tramite distanza punto-segmento
  (molto più veloce del campionamento;
- fallback campionato per move 3D/rampe;
- rest map con componenti connesse;
- engagement areale/assiale;
- collisioni base;
- fingerprint e snapshot.

Limiti dichiarati:

- pareti verticali approssimate da salti di quota;
- niente sottosquadri;
- una sola colonna per XY;
- rest map raster, non ancora poligoni;
- collisioni holder/spindle: il controllo esiste (`holder.check_assembly`, step C1) ma non è ancora
  cablato nei `collision_checks` dei backend (step C4).

Questi limiti sono esattamente il motivo per cui il backend è sostituibile.

## Backend prism_mesh: layer Z + mesh XY adattiva

Implementato:

- `FeatureMeshSettings`: base cell, min cell, layer height, boundary buffer,
  max cells, triangulation quality;
- `build_feature_mesh(graph, stock, settings)`:
  - discretizzazione Z in layer;
  - tagli Z allineati a floor/entry dei feature;
  - quadtree XY non conforme;
  - refine locale attorno ai footprint;
  - celle piene → prismi quad;
  - celle di bordo → prismi triangolari;
  - celle vuote → eliminate;
- `PrismMeshBackend`:
  - `from_feature_graph`;
  - `apply_move` per layer con swept polygon XY;
  - rest state per layer;
  - engagement locale;
  - collisioni base;
  - fingerprint/snapshot.

Registrazione:

```python
create_backend(
    "prism_mesh",
    stock,
    {
        "graph": graph,
        "settings": {"base_cell_mm": 10, "min_cell_mm": 2.5, "layer_height_mm": 2},
    },
)
```

Limiti attuali:

- taglio per layer: un layer viene rimosso se la punta è sotto il suo bottom;
- profilo utensile approssimato al footprint XY;
- nessun YZ/XZ;
- nessun 4° asse;
- elementi lineari;
- nessun high-order.

La struttura è pronta per aggiungere basi YZ/XZ e transizioni tet/hex.
