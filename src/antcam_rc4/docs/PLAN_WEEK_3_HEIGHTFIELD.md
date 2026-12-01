# Piano settimana 3 — Heightfield simulation 2.5D

> **Stato:** implementato in parte. Il layout file proposto al §3 è superato (vedi
> `simulation/README.md`); la scelta del backend è in [ADR-002](ADR-002-simulation-backends.md)
> (heightfield = verifica).

> Input: `FeatureGraph` della settimana 2 + `ToolAsset` della Fase 1/2.
>
> Obiettivo: simulare la rimozione di materiale 2.5D con una Z-map, produrre
> rest map, engagement dal materiale reale e collisioni base.
>
> Non è ancora adaptive clearing. Non è voxel 3D. Non è 4° asse.

---

## 1. Perché il heightfield

La feature recognition dice **cosa** c’è sul pezzo.
La simulazione dice **cosa resta** dopo una certa sequenza di movimenti.

Senza heightfield:

- l’engagement è una frazione areale geometrica, non materiale reale;
- non si può fare rest machining affidabile;
- non si può confrontare offset vs adaptive;
- non si può validare una strategia prima del G-code.

Con heightfield:

```text
Stock → Movimenti → Z(x,y) residuo → Rest map → Engagement → Decisione
```

La Z-map è il modello giusto per 3-assi 2.5D:

- una quota per cella;
- nessuna colonna multipla;
- nessun sottosquadro;
- memoria e tempi contenuti.

---

## 2. Scope e non-obiettivi

### In scope

- stock box o stock da bbox body;
- griglia regolare XY;
- profili utensile flat, ball, bull, vbit, drill;
- rimozione per movimenti di taglio;
- rapido senza rimozione;
- volume rimosso;
- rest map;
- engagement per campione;
- collisioni base;
- determinismo e fingerprint;
- test unit/integration/performance.

### Fuori scope

- voxel 3D;
- sottosquadri;
- 4° asse continuo;
- holder/spindle collision completa;
- generazione automatica di toolpath;
- adaptive clearing;
- UI timeline;
- G-code.

---

## 3. Struttura proposta

```text
src/antcam_rc4/src/antcam_rc4/simulation/
├── __init__.py
├── models.py          # settings, grid, moves, results
├── profiles.py        # flat/ball/bull/vbit/drill
├── heightfield.py     # griglia, coordinate, stock
├── removal.py         # rimozione per move
├── rest.py            # rest map e regioni
├── engagement.py      # engagement da heightfield
├── collisions.py      # check base
└── README.md
```

Test:

```text
tests/test_heightfield.py
tests/test_tool_profiles.py
tests/test_simulation_removal.py
tests/test_simulation_integration.py
tests/test_simulation_performance.py
```

La simulazione non importa PySide6. Usa solo numpy e, se serve, shapely per
poligoni di rest map.

---

## 4. Contratti

### 4.1 Stock e settings

```python
@dataclass(frozen=True, slots=True)
class StockBounds:
    min_x: float
    min_y: float
    max_x: float
    max_y: float
    top_z: float
    bottom_z: float


@dataclass(frozen=True, slots=True)
class HeightfieldSettings:
    resolution_mm: float = 0.25
    max_cells: int = 4_000_000
    margin_mm: float = 0.0
    min_resolution_mm: float = 0.02
    stock_top_z_mm: float | None = None
    stock_bottom_z_mm: float | None = None
    sample_step_factor: float = 0.5  # passo campioni = resolution * factor
    min_material_height_mm: float = 1e-4
    bottom_clearance_mm: float = 0.0


@dataclass(frozen=True, slots=True)
class Heightfield:
    origin_xy: tuple[float, float]
    resolution_mm: float
    z: np.ndarray  # float32, shape (ny, nx)
    stock_top_z_mm: float
    stock_bottom_z_mm: float
    cell_area_mm2: float
    warnings: tuple[str, ...] = ()

    @property
    def shape(self) -> tuple[int, int]: ...
    @property
    def bbox(self) -> StockBounds: ...
    def copy(self) -> Heightfield: ...
    def material_mask(self) -> np.ndarray: ...
    def removed_mask(self) -> np.ndarray: ...
    def volume_mm3(self) -> float: ...
    def fingerprint(self) -> str: ...
```

Regole:

- `z` è la quota del materiale residuo.
- `stock_top_z` è il riferimento iniziale.
- `stock_bottom_z` è il limite inferiore.
- `material` = `z > stock_bottom + min_material_height`.
- `removed` = `z < stock_top - min_material_height`.
- `volume = sum(max(0, z - bottom) * cell_area)`.
- `origin_xy` = bbox min - margin.
- `resolution` viene aumentata se `nx*ny > max_cells`.
- Un warning esplicito quando la risoluzione viene clampata.

### 4.2 Movimenti

```python
class MotionKind(StrEnum):
    RAPID = "rapid"
    CUT = "cut"
    PLUNGE = "plunge"
    RETRACT = "retract"


@dataclass(frozen=True, slots=True)
class Move:
    kind: MotionKind
    start: tuple[float, float, float]
    end: tuple[float, float, float]
    feed_mm_min: float = 0.0
    tool_id: str = ""
```

- `CUT`: rimuove materiale e campiona il segmento.
- `PLUNGE`: rimuove materiale; il tool deve essere abilitato.
- `RAPID` / `RETRACT`: nessuna rimozione; collision check.
- Un move può essere 3D; la Z-map usa la punta dell’utensile.
- La simulazione non genera move: li riceve dal planner.

### 4.3 Profili utensile

```python
@dataclass(frozen=True, slots=True)
class ToolProfile:
    kind: str  # flat/ball/bull/vbit/drill
    diameter_mm: float
    corner_radius_mm: float = 0.0
    v_angle_deg: float | None = None
    tip_diameter_mm: float = 0.0
    drill_point_angle_deg: float = 118.0

    @property
    def radius_mm(self) -> float: ...
    def bottom_z(self, tip_z: float, radial_mm: np.ndarray) -> np.ndarray: ...
    def footprint_radius_mm(self) -> float: ...
```

`bottom_z` restituisce la quota della superficie di taglio a distanza radiale
`r` dalla punta, con `+inf` fuori dal raggio.

Formule:

**flat**

```text
r <= R:  z = tip_z
r >  R:  +inf
```

**ball**

```text
r <= R:  z = tip_z + R - sqrt(R² - r²)
r >  R:  +inf
```

**bull** (R = raggio esterno, rc = corner radius, Rb = R - rc)

```text
r <= Rb:       z = tip_z
Rb < r <= R:   z = tip_z + rc - sqrt(rc² - (r - Rb)²)
r > R:         +inf
```

**vbit** (half angle α/2, tip radius rt = tip_diameter/2)

```text
r <= rt:       z = tip_z
r > rt:        z = tip_z + (r - rt) / tan(α/2)
r > R:         +inf
```

**drill** (punta conica, default 118°)

```text
r <= R:        z = tip_z + r / tan(point_angle/2)
r > R:         +inf
```

La parte cilindrica del drill non è modellata dalla Z-map: la Z-map vede solo
la superficie inferiore. La lunghezza utile/foratura è verificata nei check
capability, non dalla heightfield.

### 4.4 Risultati

```python
@dataclass(frozen=True, slots=True)
class RemovalResult:
    removed_cells: int
    removed_volume_mm3: float
    min_z_mm: float
    max_z_mm: float
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EngagementSample:
    point: tuple[float, float, float]
    radial_fraction: float
    axial_engagement_mm: float
    mean_material_height_mm: float
    material_area_mm2: float


@dataclass(frozen=True, slots=True)
class SimulationResult:
    heightfield: Heightfield
    removal: RemovalResult
    rest_map: RestMap
    engagement: EngagementReport
    collisions: tuple[CollisionIssue, ...]
    move_count: int
    cut_length_mm: float
    warnings: tuple[str, ...] = ()
    fingerprint: str = ""
```

---

## 5. Inizializzazione griglia

1. Prendere bbox stock da `StockBounds` o da body/FeatureGraph.
2. Aggiungere margine.
3. Calcolare `nx`, `ny`:

```text
nx = ceil((max_x - min_x) / resolution)
ny = ceil((max_y - min_y) / resolution)
```

4. Se `nx*ny > max_cells`:

```text
resolution = sqrt(area / max_cells)
```

5. Clamp a `min_resolution_mm`.
6. `origin_xy = (min_x, min_y)`.
7. `z = full((ny,nx), stock_top_z, dtype=float32)`.
8. Le coordinate dei centri cella:

```text
x = origin_x + (i + 0.5) * resolution
y = origin_y + (j + 0.5) * resolution
```

Regole:

- coordinate dei centri, non degli angoli;
- conversione world ↔ grid centralizzata in `heightfield.py`;
- nessun indice calcolato a mano nei moduli superiori.

---

## 6. Algoritmo di rimozione

Per ogni `Move` di taglio:

1. calcolare lunghezza del segmento;
2. numero campioni:

```text
n = max(2, ceil(length / (resolution * sample_step_factor)))
```

3. per ogni campione `(x, y, z_tip)`:
   - calcolare bounds locali:

```text
ix0 = floor((x - R - origin_x) / res)
ix1 = ceil((x + R - origin_x) / res)
iy0 = floor((y - R - origin_y) / res)
iy1 = ceil((y + R - origin_y) / res)
```

   - clampare alla griglia;
   - creare griglia locale `X, Y`;
   - `r = hypot(X - x, Y - y)`;
   - `zb = profile.bottom_z(z_tip, r)`;
   - maschera `valid = isfinite(zb) & (zb < z_local)`;
   - `z_local[valid] = minimum(z_local[valid], zb[valid])`;
   - clampare al fondo stock:

```text
z_local = maximum(z_local, stock_bottom_z)
```

4. accumulare in modo esatto:

```text
removed_cells = count(z_final < stock_top - tol)   # celle uniche
removed_volume = sum((stock_top - z_final) * cell_area)
```

Oppure, se si aggiorna incrementalmente, sommare solo i delta locali
`z_before - z_after`: una cella già rimossa non viene contata due volte perché
il secondo delta è zero.

5. `min_z`, `max_z`;
6. restituire `RemovalResult` e heightfield aggiornato.

### Punti critici

- Il campionamento del segmento deve essere ≤ mezza cella per non lasciare
  “buchi” tra due campioni.
- La finestra locale deve includere il raggio del tool, non il diametro.
- Per utensili grandi e risoluzione fine, la finestra può essere grande:
  usare `numpy` vettorizzato, non loop Python per cella.
- Non aggiornare celle fuori dallo stock.
- Non rimuovere sotto `stock_bottom_z`.
- I rapidi non devono mai modificare `z`.

### Plunge e rampe

- `PLUNGE`: campionare verticalmente dal punto di partenza al punto finale;
  applicare il profilo a ogni quota; utile per drill/center-cutting.
- `RAMP`/`HELIX`: sono una sequenza di move `CUT` 3D; la simulazione li tratta
  come segmenti.
- Se il tool non è center-cutting e il move è `PLUNGE`, il planner deve
  bloccare; la simulazione aggiunge un warning di sicurezza.

---

## 7. Rest map

Dopo il roughing:

```python
rest = hf.z > target_z + allowance
```

dove `target_z` è:

- quota target della feature (floor di pocket/slot);
- oppure `stock_bottom_z + finish_allowance`.

Output:

```python
@dataclass(frozen=True, slots=True)
class RestRegion:
    bbox_min: tuple[float, float, float]
    bbox_max: tuple[float, float, float]
    cell_count: int
    area_mm2: float
    min_z_mm: float
    max_z_mm: float
    max_excess_mm: float


@dataclass(frozen=True, slots=True)
class RestMap:
    target_z_mm: float
    mask: np.ndarray
    regions: tuple[RestRegion, ...]
    rest_volume_mm3: float
```

Algoritmo regioni:

- connected components 4-connectivity sulla maschera;
- BFS/union-find in numpy/Python, senza dipendere da scipy;
- bbox, area, min/max z per componente;
- ordinamento deterministico per bbox e area.

In una seconda iterazione si può aggiungere `shapely` polygonization, ma non è
necessaria per il primo test di rest machining.

---

## 8. Engagement dal heightfield

Per ogni campione del path di taglio:

1. finestra locale del disco utensile;
2. maschera materiale `z > bottom + tol`;
3. area materiale nel disco:

```text
radial_fraction = material_cells * cell_area / (πR²)
```

4. altezza materiale sopra la punta:

```text
h = max(0, z - tip_z)
axial_engagement = max(h)
mean_material_height = mean(z[material])
```

Output aggregato:

```python
@dataclass(frozen=True, slots=True)
class EngagementReport:
    avg_radial_fraction: float
    max_radial_fraction: float
    avg_axial_engagement_mm: float
    max_axial_engagement_mm: float
    sample_count: int
    warnings: tuple[str, ...] = ()
```

Differenza rispetto alla Fase 3:

- Fase 3: frazione areale su una regione 2D non tagliata;
- Fase 3 heightfield: frazione areale **sul materiale residuo reale**, con
  altezza assiale.

Non è ancora l’angolo di engagement radiale esatto, ma è una base fisica per
l’adaptive.

---

## 9. Collisioni base

Controlli settimana 3:

```python
class CollisionKind(StrEnum):
    TIP_BELOW_STOCK = "tip_below_stock"
    RAPID_THROUGH_MATERIAL = "rapid_through_material"
    TOOL_OUTSIDE_STOCK = "tool_outside_stock"
    PLUNGE_WITHOUT_CAPABILITY = "plunge_without_capability"
    SHANK_BELOW_STOCK = "shank_below_stock"


@dataclass(frozen=True, slots=True)
class CollisionIssue:
    kind: CollisionKind
    move_index: int
    point: tuple[float, float, float]
    message: str
```

Regole:

- `tip_below_stock`: `z_tip < stock_bottom - tol`;
- `rapid_through_material`: rapido con `z_tip <= hf.z + clearance` in una cella
  materiale;
- `plunge_without_capability`: `PLUNGE` con tool non center-cutting/plunge;
- `shank_below_stock`: se `flute_length`/`stickout` non coprono la profondità;
- `tool_outside_stock`: tool center fuori bbox + raggio.

Non è collisione completa con holder/spindle: richiede un modello macchina,
rimandato.

---

## 10. Integrazione

### Con `FeatureGraph`

- stock top/bottom da body bbox o opzioni;
- target z da pocket/slot floor;
- rest map confrontata con il target della feature;
- `opening_radius` per verificare che il tool entri;
- `open`/`open_sides` per evitare di simulare un pocket chiuso come se fosse
  aperto.

### Con `ToolAsset`

Adapter:

```python
def profile_from_tool(tool: ToolAsset) -> ToolProfile: ...
```

- `flat`, `ball`, `bull`, `vbit`, `drill`;
- `corner_radius_mm`;
- `v_angle_deg`;
- `tip_diameter_mm`;
- default conservativi.

### Con il planner

La simulazione riceve move già generati:

```python
simulation = simulate(
    heightfield=hf,
    moves=moves,
    tool=profile_from_tool(tool),
    settings=HeightfieldSettings(),
)
```

Non genera toolpath e non decide strategie.

---

## 11. Performance

Vincoli:

- `max_cells = 4_000_000`;
- `z` float32;
- nessun array 3D;
- finestra locale per campione;
- operazioni numpy vettorizzate;
- niente loop Python per cella;
- campionamento a `resolution * 0.5`.

Target:

| Stock | Risoluzione | Celle | Memoria z | Target |
|---|---:|---:|---:|---:|
| 200×200 mm | 0.25 mm | 640k | ~2.5 MB | < 300 ms job medio |
| 400×400 mm | 0.25 mm | 2.56M | ~10 MB | < 1 s |
| 400×400 mm | 0.1 mm | 16M → clamp | 4M | warning + clamp |

Benchmark da registrare:

- `heightfield_init_ms`;
- `simulate_ms`;
- `cells`;
- `cut_length_mm`;
- `removed_volume_mm3`;
- `rest_regions`;
- `max_rss_mb`.

---

## 12. Test

### Unit — heightfield

- griglia con bbox/risoluzione corretta;
- coordinate dei centri;
- clamp `max_cells`;
- `material_mask` / `removed_mask`;
- volume iniziale;
- fingerprint deterministico.

### Unit — profili

- flat: `zb = tip_z` dentro R, `+inf` fuori;
- ball: centro = tip, bordo = tip + R;
- bull: flat centrale + raccordo;
- vbit: cono con tip diameter;
- drill: punta conica;
- tool invalido → errore.

### Unit — rimozione

- flat cut su stock piano: z abbassata solo nel disco;
- nessuna modifica fuori dal raggio;
- due passate identiche non rimuovono sotto target;
- ball/V lasciano il profilo atteso;
- rapido non rimuove;
- clamp al fondo stock;
- volume rimosso coerente con `πR²·depth`;
- determinismo.

### Unit — rest map

- stock piatto, target sotto top → rest map piena;
- roughing completo → rest map vuota;
- due regioni separate → due componenti;
- bbox/area corrette.

### Unit — engagement

- percorso fuori materiale → 0;
- percorso dentro materiale → frazione > 0;
- engagement assiale coerente con profondità;
- campioni deterministici.

### Unit — collisioni

- rapido attraverso materiale → warning;
- tip sotto stock → warning;
- plunge non center-cutting → warning;
- tool fuori stock → warning.

### Integration

- pocket sintetica della settimana 2:
  - stock box;
  - move di clearing a profondità target;
  - heightfield residuo;
  - rest map vuota o minima;
- feature `open_pocket` / `closed_pocket` usata per target z;
- tool flat 3.175 mm;
- simulazione deterministica.

### Performance

- 200×200 mm, 0.25 mm, 640k celle, job < 300 ms;
- 4M celle senza superare memoria;
- clamp risoluzione testato.

---

## 13. Piano giornaliero

### Giorno 1 — Contratti e griglia

- `models.py`: settings, stock, moves, results;
- `heightfield.py`: init, coordinate, clamp, mask, volume;
- `profiles.py`: flat/ball/bull/vbit/drill;
- test unitari profili + griglia.

### Giorno 2 — Rimozione

- `removal.py`: campionamento move, finestra locale, update z;
- volume e min/max;
- test flat/ball/vbit;
- test rapidi.

### Giorno 3 — Rest map + engagement

- `rest.py`: maschera, componenti, regioni;
- `engagement.py`: disco, materiale, altezza;
- test rest/engagement.

### Giorno 4 — Collisioni + integrazione

- `collisions.py`;
- `SimulationResult`;
- integrazione con `FeatureGraph` / `ToolAsset`;
- test pocket sintetica.

### Giorno 5 — Performance e hardening

- benchmark;
- clamp `max_cells`;
- fingerprint;
- documentazione;
- review e correzioni.

---

## 14. Criteri di uscita

- [ ] heightfield inizializzata con risoluzione clampata e coordinate corrette;
- [ ] profili flat/ball/bull/vbit/drill implementati e testati;
- [ ] rimozione per move `CUT`/`PLUNGE`;
- [ ] rapido senza rimozione;
- [ ] volume rimosso e min/max z;
- [ ] rest map con regioni connesse;
- [ ] engagement da materiale residuo;
- [ ] collisioni base;
- [ ] integrazione con pocket sintetica + ToolAsset;
- [ ] determinismo/fingerprint;
- [ ] performance entro budget;
- [ ] test unit/integration verdi;
- [ ] documentazione aggiornata.

---

## 15. Rischi

| Rischio | Mitigazione |
|---|---|
| Aliasing della griglia | campioni ≤ mezza cella, test analitici |
| Profilo utensile sbagliato | test formula per ogni tipo |
| Volume non coerente | confronto con geometria semplice |
| Finestra locale troppo grande | clamp e benchmark |
| Memoria eccessiva | `max_cells`, float32, no array 3D |
| Z-map non gestisce 3D | scope 2.5D esplicito |
| Collisioni incomplete | warning, non blocker assoluto |
| Rest map frammentata | componenti + area minima |
| Integrazione feature fragile | usare solo target/floor noti, fallback stock |
| Determinismo | campionamento fisso, ordinamento celle/regioni |

---

## 15.1 Preview grafico

Prima dell’implementazione è disponibile un preview della resa Z-map:

- [reports/simulation/HEIGHTFIELD_PREVIEW.md](reports/simulation/HEIGHTFIELD_PREVIEW.md)
- [reports/simulation/HEIGHTFIELD_PREVIEW.png](reports/simulation/HEIGHTFIELD_PREVIEW.png)
- script: `tools/heightfield_preview.py`

Mostra tasca/slot flat, gola ball, incisione V-bit, alta/bassa risoluzione,
top view e sezioni perpendicolari.

Il preview chiarisce che la Z-map è una superficie di quote: le pareti verticali
sono salti di quota. Il viewer finale aggiungerà skirt verticali e shading per
far sembrare il risultato un blocco solido, ma il dato di simulazione resta la
Z-map.

---

## 15.2 Direzione mesh ibrida

La heightfield resta il backend veloce/fallback. La direzione per feature
laterali e 4° asse è una mesh non conforme custom in XY, con celle di bordo
sostituite da prismi a base triangolare e, in seguito, basi YZ/XZ e transizioni
tet/hex.

Riferimenti:

- [PRISM_MESH_PARETO.md](reports/simulation/PRISM_MESH_PARETO.md)
- [reports/simulation/PRISM_MESH_PARETO.md](reports/simulation/PRISM_MESH_PARETO.md)
- script: `tools/prototypes/prism_mesh_preview.py`

Il prototipo mostra: 332 celle piene, 28 celle di bordo, 248 prismi triangolari,
169 celle eliminate, contro 1.120 celle di una griglia uniforme 2.5 mm.

## 16. Cosa non fare

- non chiamare “simulazione” una stima 2D;
- non usare voxel 3D per il 2.5D;
- non simulare holder/spindle senza modello macchina;
- non generare G-code;
- non passare all’adaptive prima di rest map + engagement;
- non copiare codice CAM GPL/AGPL;
- non nascondere warning di clamp/collisione.

---

## 17. Conclusione

La settimana 3 produce il primo modello fisico del materiale:

```text
Stock
  → Z-map
  → rimozione per move
  → rest map
  → engagement
  → collisioni base
```

È il ponte tra `FeatureGraph` e l’adaptive clearing della settimana 4.

Senza heightfield, l’adaptive è solo un offset con parametri diversi.
Con heightfield, l’adaptive può finalmente vedere il materiale che resta.

---

## 18. Stato implementazione (core modulare)

Implementato in `src/antcam_rc4/src/antcam_rc4/simulation/`:

- `contracts.py`: `Move`, `StockBounds`, `RemovalDelta`, `RestState`,
  `EngagementSample`, `CollisionIssue`, `BackendCapabilities`,
  `SimulationBackend`, `ToolProfile`;
- `profiles.py`: `RevolvedToolProfile` flat/ball/bull/vbit/drill,
  `profile_from_tool(ToolAsset)`;
- `runner.py`: `SimulationRunner` backend-agnostic;
- `registry.py`: `register_backend` / `create_backend`;
- `backends/heightfield.py`: Z-map backend con:
  - init griglia e clamp `max_cells`;
  - rimozione swept-segment a Z costante;
  - fallback campionato per move 3D;
  - rest map con componenti connesse;
  - engagement areale/assiale;
  - collisioni base;
  - fingerprint e snapshot.

Test:

```text
86 passed
```

Test specifici:

- profili flat/ball/bull/vbit/drill;
- griglia, clamp, volume, snapshot;
- flat/ball cut, rapidi, rest map, engagement;
- collisioni base;
- runner con backend fake non-heightfield;
- registry con backend custom;
- integrazione `simulate()` + `HeightfieldBackend`.

Benchmark preliminare:

```text
stock 200×200 mm, 0.25 mm -> 640k celle
39 passate raster, flat 6 mm
init: ~10 ms
simulazione: ~15 ms
```

L’ottimizzazione chiave è il calcolo swept del segmento a Z costante:
distanza punto-segmento + profilo utensile, invece di migliaia di campioni.

Non ancora implementato:

- `RestMap` a poligoni;
- integrazione automatica con `FeatureGraph`/`clear_area`;
- benchmark completi su rampe/3D;
- UI timeline;
- backend a prismi triangolari / mesh non conformi (previsto dal contratto);
- holder/spindle collision completa.

Il backend heightfield è il primo backend registrato, non l’unico previsto.

---

## 19. PrismMeshBackend — primo backend a mesh adattiva

Implementato oltre alla heightfield:

- `simulation/feature_mesh.py`:
  - `FeatureMeshSettings`;
  - `build_feature_mesh(graph, stock, settings)`;
  - layer Z allineati a floor/entry delle feature;
  - quadtree XY non conforme;
  - boundary cells → prismi triangolari.
- `simulation/mesh.py`:
  - `Prism`, `PrismLayer`, `PrismMeshSnapshot`, `PrismKind`.
- `simulation/backends/prism_mesh.py`:
  - `PrismMeshBackend`;
  - `from_feature_graph`;
  - layer-wise `apply_move`;
  - rest/engagement/collisioni/fingerprint/snapshot.

Registrato nel registry come `prism_mesh`.

Test aggiunti:

- conversione FeatureGraph → mesh;
- layer count e boundary prisms;
- pocket e hole;
- apply_move per layer;
- rest/engagement/collisioni;
- registry.

Stato: **91 passed**.

Limiti dichiarati del primo backend prism:

- Z layer con rimozione “sopra la punta”;
- profilo XY approssimato;
- nessun YZ/XZ;
- nessun 4° asse;
- elementi lineari.

Prossimo passo: raffinare il taglio per layer e aggiungere le basi YZ/XZ.

---

## 20. Aggiornamento: taglio per layer + CLI

`PrismMeshBackend.apply_move` ora:

- non si limita a cancellare i layer sopra la punta;
- divide il prisma in parte dentro/fuori il volume spazzato XY;
- applica il profilo utensile alla parte interna;
- riduce `z1` per il layer parziale;
- mantiene intatta la parte esterna;
- gestisce flat/ball/bull/vbit/drill tramite `ToolProfile.bottom_z`.

Questo rende possibile una simulazione layer-wise con fondo piatto, gola ball e
profilo V, fermo restando che il taglio del layer è ancora approssimato alla
cella.

CLI aggiunta:

```bash
uv run --project src/antcam_rc4 antcam-sim demo \
  --out simulation_demo.json \
  --png simulation_demo.png
```

La demo:

- crea stock e pocket feature;
- converte in PrismMeshBackend;
- genera 5 passate raster;
- simula fino a z=6 mm;
- salva report JSON e PNG dei layer.

Riferimenti:

- [reports/simulation/SIMULATION_DEMO.md](reports/simulation/SIMULATION_DEMO.md)
- [reports/simulation/SIMULATION_DEMO.png](reports/simulation/SIMULATION_DEMO.png)
- [reports/simulation/SIMULATION_DEMO.json](reports/simulation/SIMULATION_DEMO.json)

Test totale: **92 passed**.

---

## 21. Viewer 3D playback

Implementato un viewer demo separato, senza OCP e senza `step_import`:

- `simulation/timeline.py` → timeline di playback;
- `simulation/render.py` → `RenderMesh` / `RenderScene` / tool mesh;
- `ui/simulation_viewer.py` → OpenGL viewer e finestra di playback;
- `antcam-sim demo --viewer` → avvio finestra.

La modalità attuale è **playback precalcolato**:

```text
PrismMeshBackend
  → SimulationTimeline
  → RenderScene
  → OpenGL
```

Mostra:

- stock residuo 3D;
- utensile flat;
- traiettoria;
- rimozione materiale durante il playback;
- play/pause/reset;
- volume residuo.

Screenshot: [reports/simulation/SIMULATION_VIEWER.png](reports/simulation/SIMULATION_VIEWER.png)
Dettaglio: [reports/simulation/SIMULATION_3D_VIEWER.md](reports/simulation/SIMULATION_3D_VIEWER.md)

Test totale: **95 passed**.

La simulazione live resta possibile per mesh piccole, ma non è la modalità
predefinita. Per mesh grandi il playback evita remesh/boolean nel loop grafico.


---

## 22. Integrazione playback nella MainWindow

La MainWindow RC4 ora integra il playback precalcolato in un tab `Simulation`.

Controlli:

- tool combo con 5 utensili demo;
- slider temporale;
- play/pause;
- reset;
- viewer OpenGL 3D;
- volume/frame/tip correnti.

Screenshot: [reports/simulation/MAIN_WINDOW_SIMULATION.png](reports/simulation/MAIN_WINDOW_SIMULATION.png)

La modalità live resta rinviata. Test totale: **96 passed**.


---

## 23. Demo V-bit e ball end

Aggiunti tre job demo selezionabili nella UI:

- pocket flat;
- V-bit engraving a stella, profondità 3.5 mm;
- ball-end relief con passate parallele e profondità variabile;
- ball Ø12 demo per rendere visibile la sfera sopra lo stock.

Screenshot:

- [reports/simulation/SIMULATION_VBIT_DEMO.png](reports/simulation/SIMULATION_VBIT_DEMO.png)
- [reports/simulation/SIMULATION_BALL_DEMO.png](reports/simulation/SIMULATION_BALL_DEMO.png)

Il tool mesh è generato dal profilo reale (`ToolProfile.bottom_z`), quindi
mostra cono V-bit, semisfera ball, bull, drill, non solo un cilindro.

Test totale: **97 passed**.


---

## 24. Correzione profilo per layer e wireframe

Corretto un errore importante: V-bit e ball usavano il raggio massimo
dell’utensile su tutti i layer. Ora il backend calcola il **raggio efficace per
layer** con il profilo `ToolProfile.bottom_z`:

- flat: raggio pieno;
- ball: raggio che scende con la profondità;
- V-bit: raggio conico;
- bull/drill: profilo reale.

Questo elimina il taglio “cilindrico” del V-bit.

Aggiunto checkbox `Wireframe` nella tab Simulation:

- verde: prismi quad;
- arancione: prismi triangolari;
- blu: poligoni di taglio;
- spigoli senza depth occlusion.

Screenshot debug:

- [reports/simulation/SIMULATION_VBIT_WIREFRAME.png](reports/simulation/SIMULATION_VBIT_WIREFRAME.png)
- [reports/simulation/SIMULATION_BALL_WIREFRAME.png](reports/simulation/SIMULATION_BALL_WIREFRAME.png)

---

## 25. Refactor PrismMeshBackend: toolpath-aware XY + Z fine

Il backend prism è stato rifatto sul modello corretto:

- `build_feature_mesh(graph, stock, settings, moves=..., tool=...)`
  - raffina XY attorno alle feature;
  - raffina XY attorno al volume spazzato del toolpath;
  - aggiunge tagli Z alle quote dei move.
- `PrismMeshBackend.from_feature_graph(..., moves=..., tool=...)`
  - il backend riceve il toolpath prima di costruire la mesh.
- rimozione **layer-wise**:
  - niente più `z1 = profile_z` per prisma;
  - i layer sopra la punta vengono rimossi/ritagliati;
  - il fondo è un confine di layer Z.
- raggio efficace per layer:
  - flat, ball, bull, V-bit e drill.
- wireframe:
  - checkbox UI;
  - opzione `--wireframe` nella CLI standalone.

La demo V-bit ora produce una stella continua, non un cilindro largo.
La demo ball usa layer Z fini e raggio sferico per layer.

Test totale: **98 passed**.

Limite noto: la costruzione della timeline con Z fine è ancora lenta; il
prossimo passo è spostarla in un worker thread o ottimizzare l’indice spaziale.


---

## 26. Test 2D di riferimento

Prima di continuare sul 3D è stato aggiunto un test 2D isolato:

- quadtree non conforme;
- refine massimo nella banda attorno al toolpath;
- tool circolare;
- calcolo esatto delle celle toccate dal disco spazzato.

File:

- `simulation/planar.py`
- `tools/prototypes/planar_tool_test.py`
- `tests/test_planar_mesh.py`
- `docs/reports/simulation/PLANAR_TOOL_TEST.md`
- `docs/reports/simulation/PLANAR_TOOL_TEST.png`
- `docs/reports/simulation/PLANAR_TOOL_TEST.json`

Risultato:

```text
mesh cells:      696
fine 1.25 mm:    640
cells 5 mm:       19
cells 10 mm:      37
touched:         476
```

Il JSON contiene gli indici espliciti delle celle toccate. Questo test definisce
il comportamento atteso anche per il backend prism 3D: prima selezione degli
elementi, poi modifica/rimozione.


---

## 27. Check visivo 2D della rimozione

Aggiunto `tools/prototypes/planar_removal_check.py`:

- classificazione removed/partial/untouched;
- zoom sul bordo del tool;
- stato finale del materiale;
- check PASS/FAIL nell’immagine.

Output:

- [reports/simulation/PLANAR_TOOL_CHECK.png](reports/simulation/PLANAR_TOOL_CHECK.png)
- [reports/simulation/PLANAR_TOOL_CHECK.json](reports/simulation/PLANAR_TOOL_CHECK.json)

Tutti i check passano:
area conservata, celle rimosse coperte, partial non coperte, residui fuori
dall’area spazzata, intatte disgiunte, classificazione completa.


---

## 28. Reference depth Z

Aggiunto `simulation/layered.py` + `tools/prototypes/layered_z_test.py`.

Il test usa la stessa mesh XY non conforme per più layer Z. Per ogni layer:

- calcola `R_eff` dal profilo utensile;
- taglia con `path.buffer(R_eff)`;
- elimina le celle completamente coperte;
- clip/triangola le celle parziali.

Check visuale: [reports/simulation/PLANAR_ZLAYERS_TEST.png](reports/simulation/PLANAR_ZLAYERS_TEST.png)
Dettaglio: [reports/simulation/PLANAR_ZLAYERS_TEST.md](reports/simulation/PLANAR_ZLAYERS_TEST.md)

Check:

```text
PASS no_remaining_inside_swept
PASS below_tip_untouched
PASS area_conserved
```

Test totali: **104 passed**.


---

## 29. Local corridor 2D

Implementato il modello A su 2D:

- mesh solo nella banda del toolpath;
- nessuna mesh fuori dal corridoio;
- fine 1.25 mm nella banda `tool_radius + 1 mm`;
- coarse nel corridoio esterno;
- rimozione completa e clipping delle celle parziali.

Check: [reports/simulation/LOCAL_CORRIDOR_TEST.png](reports/simulation/LOCAL_CORRIDOR_TEST.png)
Dettaglio: [reports/simulation/LOCAL_CORRIDOR_TEST.md](reports/simulation/LOCAL_CORRIDOR_TEST.md)

Tutti i check PASS, area conservata dentro il corridoio.

Il passo successivo è applicare la stessa idea al backend 3D: mesh locale attorno
al volume spazzato, senza layer Z globali.


---

## 30. Ottimizzazione local corridor

Le celle di bordo del corridoio ora restano poligoni clipati; non vengono
triangolate in fase di costruzione. La triangolazione avviene solo quando serve
per rimozione/rendering.

Risultato 2D:

```text
celle mesh: 672 (prima 844)
celle fini: 628
area meshata: 1169.05 mm²
```

Il check resta PASS su area, clipping e rimozione.

Questo è il punto di partenza stabile per il 3D locale.


---

## 31. Primo prototipo 3D locale

Implementato `simulation/swept_tube.py`:

- path rettilineo;
- flat tool;
- tubo locale `tool_radius + outer_margin`;
- cross-section YZ non conforme;
- nessun layer Z globale;
- rimozione del cilindro interno;
- clipping delle celle parziali;
- estrusione in prismi triangolari.

Check: [reports/simulation/SWEPT_TUBE_3D_TEST.png](reports/simulation/SWEPT_TUBE_3D_TEST.png)
Dettaglio: [reports/simulation/SWEPT_TUBE_3D_TEST.md](reports/simulation/SWEPT_TUBE_3D_TEST.md)

Check:

```text
PASS area_conserved
PASS removed_cylinder_area
PASS remaining_outside_tool
PASS prism_volume_matches
PASS local_tube_only
```

Test totali: **109 passed**.

Il 3D locale è validato su path rettilineo/flat. La generalizzazione richiede
frame lungo il path, profili ball/V, chiusura verso lo stock e integrazione nel
backend.


---

## 32. Local corridor 2.5D — colonne verticali

Implementato `simulation/local_columns.py`:

- mesh XY solo nel corridoio;
- una colonna verticale per cella;
- nessun layer Z globale;
- top locale modificata dal tool;
- clipping XY delle celle parziali;
- volume conservato.

Check: [reports/simulation/LOCAL_COLUMNS_3D_TEST.png](reports/simulation/LOCAL_COLUMNS_3D_TEST.png)
Dettaglio: [reports/simulation/LOCAL_COLUMNS_3D_TEST.md](reports/simulation/LOCAL_COLUMNS_3D_TEST.md)

Risultato ball Ø6, tip Z8.5:

```text
columns:            832
cut columns:        476
removed columns:      0
initial volume:   11690.52 mm³
remaining volume: 11127.66 mm³
removed volume:     562.86 mm³
```

Tutti i check PASS. La prossima estensione è la top surface più fine e la
chiusura del bordo verso lo stock esterno.


---

## 33. Shell di chiusura locale

Implementato `simulation/local_shell.py`:

- top e bottom per ogni colonna;
- pareti laterali;
- edge incidence;
- check volume.

Check: [reports/simulation/LOCAL_SHELL_TEST.png](reports/simulation/LOCAL_SHELL_TEST.png)
Dettaglio: [reports/simulation/LOCAL_SHELL_TEST.md](reports/simulation/LOCAL_SHELL_TEST.md)

```text
faces:        2792
closed:       True
manifold:     False  (facce interne parziali/T-junction ancora presenti)
volume:     11127.66 mm³
```

Tutti i check passano; la deduplicazione delle facce interne è il prossimo
passaggio.


---

## 34. Rimozione diretta senza shell

Cambio di approccio: niente shell e niente clipping.

`classify_columns_for_tool`:

- colonna completamente dentro il tool → rimossa;
- colonna solo lambita → mantenuta e colorata;
- colonna non toccata → mantenuta.

Check: [reports/simulation/LOCAL_COLUMNS_REMOVE_TEST.png](reports/simulation/LOCAL_COLUMNS_REMOVE_TEST.png)
Dettaglio: [reports/simulation/LOCAL_COLUMNS_REMOVE_TEST.md](reports/simulation/LOCAL_COLUMNS_REMOVE_TEST.md)

Risultato:

```text
all columns:        672
removed columns:    316
touched columns:    160
untouched columns:  196
removed volume:   1975.00 mm³
remaining volume: 2701.21 mm³
```

Tutti i check PASS.


---

## 35. XY clipping delle colonne lambite

Aggiornato `classify_columns_for_tool`:

- rimosse solo le colonne completamente dentro il tool;
- le colonne lambite vengono clipate in XY con `difference(swept)`;
- top/bottom/pareti delle parti residue restano;
- rendering OpenGL, non più Matplotlib 3D.

Check: [reports/simulation/LOCAL_COLUMNS_GL_TEST.png](reports/simulation/LOCAL_COLUMNS_GL_TEST.png)
Dettaglio: [reports/simulation/LOCAL_COLUMNS_REMOVE_TEST.md](reports/simulation/LOCAL_COLUMNS_REMOVE_TEST.md)

```text
removed columns:    316
touched columns:    160
clipped pieces:     160
untouched columns:  196
removed volume:   2368.92 mm³
remaining volume: 2307.29 mm³
```

Tutti i check PASS. Test totali: **117 passed**.


---

## 36. Z refinement locale

Implementato `simulation/local_columns_z.py`:

- piano Z alla quota del path;
- base sotto il path non toccata;
- layer da 1 mm sopra il path;
- rimozione/clipping per layer;
- floor della cavità = top della base.

Check: [reports/simulation/LOCAL_COLUMNS_Z_TEST.png](reports/simulation/LOCAL_COLUMNS_Z_TEST.png)
Dettaglio: [reports/simulation/LOCAL_COLUMNS_Z_TEST.md](reports/simulation/LOCAL_COLUMNS_Z_TEST.md)

```text
z levels: 6,7,8,9,10
kept: 2096
removed pieces: 1904
touched sources: 476
removed volume: 2369.05 mm³
remaining volume: 9321.47 mm³
```

Tutti i check PASS. Test totali: **119 passed**.


---

## 37. Test Z refinement con V-bit e ball

Testati V-bit e ball sul modello locale Z-refined:

- piano Z alla quota del path;
- layer sopra il path;
- clip XY con raggio efficace per layer;
- rendering OpenGL.

Risultati:

- V-bit: 1398 pezzi rimossi, 228 sorgenti lambite, 480.32 mm³ rimossi;
- ball: 1104 pezzi rimossi, 468 sorgenti lambite, 643.01 mm³ rimossi.

Check: [reports/simulation/LOCAL_COLUMNS_PROFILES_Z_TEST.md](reports/simulation/LOCAL_COLUMNS_PROFILES_Z_TEST.md)

Immagini:

- [reports/simulation/LOCAL_COLUMNS_VBIT_Z_TEST.png](reports/simulation/LOCAL_COLUMNS_VBIT_Z_TEST.png)
- [reports/simulation/LOCAL_COLUMNS_BALL_Z_TEST.png](reports/simulation/LOCAL_COLUMNS_BALL_Z_TEST.png)


---

## 38. Smooth top senza layer Z

Implementato `simulation/local_smooth.py`:

- top surface per vertice;
- valutazione del profilo a ogni vertice;
- clip XY sul tool;
- nessun layer Z intermedio;
- rendering OpenGL.

Test V-bit e ball con celle fine 0.15 mm e immagine 2200x1500 (MSAA 8x):

- [reports/simulation/LOCAL_SMOOTH_TEST.md](reports/simulation/LOCAL_SMOOTH_TEST.md)
- [reports/simulation/LOCAL_SMOOTH_VBIT_TEST.png](reports/simulation/LOCAL_SMOOTH_VBIT_TEST.png)
- [reports/simulation/LOCAL_SMOOTH_BALL_TEST.png](reports/simulation/LOCAL_SMOOTH_BALL_TEST.png)

Check PASS: volume, top continuo, top entro stock, nessun rimosso sotto il path.
Test totali: **124 passed**.


---

## 39. Backend smooth_columns nelle demo

Implementato `simulation/backends/smooth_columns.py` e collegato a:

- `demo_session` / `build_demo_timeline`;
- CLI `antcam-sim demo`;
- tab Simulation della main window;
- rendering stock/cut separato.

Parametri: stock completo, base cell 10 mm, fine 0.5 mm nell'envelope di
taglio, nessun layer Z.

Demo e comandi: [reports/simulation/SIMULATION_SMOOTH_DEMO.md](reports/simulation/SIMULATION_SMOOTH_DEMO.md).


---

## 40. Correzione geometrica V-bit

Il contorno V-bit a quota stock è stato corretto:

```text
r_stock = tip_radius + (z_stock - z_tip) * tan(v_angle / 2)
cut_region = toolpath.buffer(r_stock)
```

Le celle vengono tagliate su `cut_region`, non sul footprint completo del tool.
Questo elimina le dentellature dovute alla griglia XY e mantiene
`top_z = z_stock` sul bordo.

Test dedicato: `test_vbit_uses_stock_level_cone_envelope`.
