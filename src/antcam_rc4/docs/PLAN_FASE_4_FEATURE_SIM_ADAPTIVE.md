# Piano Fase 4 — Feature recognition, heightfield simulation, adaptive clearing

> Stato di partenza: Fase 1 (ToolAsset, entry/exit), Fase 2 (offset clearing),
> Fase 3 (ordering, trochoidal, rest, finishing, engagement).
>
> Obiettivo: dare all’AI e al CAM una base **semantica** (feature), **fisica**
> (stock heightfield) e **strategica** (adaptive/constant engagement).

---

## 1. Perché queste tre feature, e in questo ordine

```text
Feature recognition
  → il CAM capisce cosa deve lavorare

Heightfield simulation
  → il CAM capisce cosa resta dopo ogni passata

Adaptive clearing
  → il CAM sceglie come lavorare con engagement controllato
```

Senza feature recognition, l’AI non ha un linguaggio per decidere.
Senza heightfield, l’engagement è una stima geometrica.
Senza adaptive, il roughing resta un offset a stepover costante.

L’ordine non è negoziabile:

1. **Binding topologico** — servono facce, edge, adiacenze, superfici.
2. **Feature recognition** — costruisce il FeatureGraph.
3. **Heightfield** — simula il materiale rimosso.
4. **Adaptive** — usa heightfield + feature + tool per pianificare.
5. **Candidate evaluation** — confronta offset vs adaptive.

---

## 2. Dipendenze tecniche

### 2.1 Binding SolidCraft da estendere

Oggi `antcam_solidcraft` espone:

- `Body.faces()` → index, area, centroid, plane_normal;
- `Body.edges()` → index, points, mid, length;
- `Body.bbox`, `contains`, `nearest_edge`, `volume`.

Per la feature recognition servono in più:

- tipo di superficie per faccia:
  - plane, cylinder, cone, sphere, torus, B-spline, other;
- parametri geometrici:
  - asse/raggio per cilindro/cono/sfera/toro;
  - normale per piano;
  - bbox per faccia;
- **adiacenza faccia-edge-faccia**:
  - quali edge appartengono a una faccia;
  - quali facce condividono un edge;
- orientamento dei loop;
- edge tipo: line, circle, ellipse, spline;
- shell/lump membership;
- `face_count`, `edge_count`, `vertex_count` già ci sono.

SolidCraft kernel espone già `FaceSurface`, `edge_circle`, `topo` e `FaceInfo`/`EdgeInfo`;
il binding deve portare questi dati in Python, non solo le polilinee.

**Uscita 2.1**

`FaceInfo` esteso + `EdgeInfo` esteso + `Body.face_edges(face_index)` e
`Body.edge_faces(edge_index)`.

---

### 2.2 Librerie permissive

- `shapely` — già presente, per proiezioni 2D, buffer, differenze, validazione.
- `numpy` — già presente, per heightfield.
- `scipy` — opzionale, per distance transform / EDT / morphology.
  Aggiungere solo se il profilo lo richiede.
- `networkx` — opzionale, per grafo facce/feature.
  In alternativa: union-find e BFS in Python puro.

Niente codice CAM copyleft.

---

## 3. Feature recognition

### 3.1 Contratti

```python
class FeatureKind(StrEnum):
    FACE_PLANAR = "face_planar"
    CONTOUR = "contour"
    HOLE = "hole"
    POCKET = "pocket"
    SLOT = "slot"
    BOSS = "boss"
    CHAMFER = "chamfer"
    FILLET = "fillet"
    FREEFORM = "freeform"

class MachiningFeature(BaseModel):
    id: str
    kind: FeatureKind
    body_id: str
    face_indices: tuple[int, ...]
    edge_indices: tuple[int, ...]
    bbox: tuple[float, ...]
    depth_mm: float | None
    opening_radius_mm: float | None
    axis: tuple[float, float, float] | None
    through: bool | None
    area_mm2: float | None
    confidence: float
    provenance: Literal["deterministic", "user", "ml"]
    evidence: tuple[str, ...]
    warnings: tuple[str, ...]
```

Il `FeatureGraph` collega feature e relazioni:

```text
body
├── face_planar (top)
├── hole #1
├── pocket A
│   ├── island 1
│   └── island 2
├── slot B
└── contour (perimeter)
```

### 3.2 Pipeline

```text
1. Face classification
   - plane / cylinder / cone / sphere / torus / freeform
   - normal / axis / radius / bbox
2. Face adjacency graph
   - edge condivisi
   - shell/lump
3. Seed detection
   - holes: cylindrical face, axis ~Z, closed loop
   - pockets: planar floor + wall faces
   - slots: two parallel walls + floor
   - contours: outer perimeter loops
   - bosses: raised planar region
4. Region growing
   - raccogli facce connesse con normale compatibile
   - chiudi loop
5. Geometry extraction
   - bbox, depth, opening, min radius, through/blind
6. Confidence + evidence
7. FeatureGraph
```

### 3.3 Regole deterministiche iniziali

**HOLE**

- faccia cilindrica con asse parallelo a Z;
- loop chiuso;
- raggio = raggio cilindro;
- profondità = estensione assiale;
- `through` se attraversa lo stock;
- countersink/counterbore se ci sono facce coniche/piane aggiuntive.

**POCKET**

- una o più facce planari di fondo;
- facce verticali connesse;
- loop chiuso;
- profondità = top stock − floor Z;
- isole = loop interni;
- apertura = area del loop superiore.

**SLOT**

- due facce verticali parallele;
- fondo planare o curvo;
- larghezza ≈ distanza tra le pareti;
- aperto/chiuso.

**CONTOUR**

- loop esterno di una faccia o del body;
- per profiling.

**FACE_PLANAR**

- faccia piana orizzontale;
- per facing/face top.

**BOSS**

- regione rialzata rispetto al piano circostante;
- per evitare di tagliarla o per lavorarla.

### 3.4 Cosa non fare nella prima iterazione

- niente ML;
- niente feature freeform/3D;
- niente riconoscimento di feature parzialmente occultate;
- niente feature senza confidenza;
- niente auto-apply senza review.

### 3.5 Test

- box STEP → 6 facce, 0 fori;
- plate con 1 foro → hole con diametro/depth;
- plate con tasca rettangolare → pocket con isola;
- plate con slot → slot;
- contorno esterno → contour;
- feature confidence/provenance;
- determinismo;
- corpus SolidCraft + file RC2.

### 3.6 Uscita

`FeatureGraph` con holes, pockets, slots, contours, faces; UI feature tree; AI input.

---

## 4. Heightfield simulation

### 4.1 Obiettivo

Simulare la rimozione di materiale **2.5D** con una griglia di altezze:

```text
Z(x, y) = quota del materiale residuo
```

Non è voxel 3D. Non gestisce sottosquadri o 4° asse.
È il modello giusto per 3-assi 2.5D e per l’engagement.

### 4.2 Contratti

```python
class HeightfieldSettings(BaseModel):
    resolution_mm: float = 0.25
    max_cells: int = 4_000_000
    stock_top_z_mm: float
    stock_bottom_z_mm: float

class Heightfield:
    origin_xy: tuple[float, float]
    resolution_mm: float
    z: np.ndarray          # float32, shape (ny, nx)
    occupied: np.ndarray   # bool, material present?
    removed: np.ndarray    # bool, material removed?

class RemovalResult(BaseModel):
    removed_cells: int
    removed_mm3: float
    min_z_mm: float
    max_z_mm: float
    warnings: tuple[str, ...]
```

### 4.3 Algoritmo

Per ogni motion di taglio:

1. campiona il segmento a passo ≤ risoluzione;
2. per ogni campione, calcola il profilo utensile:
   - flat: fondo piatto;
   - ball: sfera;
   - bull: toro;
   - vbit: cono;
   - drill: punta (approssimata);
3. aggiorna la finestra locale:
   - `z_new = min(z_old, tool_bottom_z(x,y))`;
   - marca `removed` dove `z_new < z_old`;
4. accumula volume rimosso;
5. check collisioni base:
   - tool tip sotto stock bottom;
   - holder/spindle dentro materiale;
   - rapid through stock.

### 4.4 Engagement

Per un punto del path:

- disco utensile;
- celle materiali nel disco;
- altezza media/residua;
- frazione areale;
- volume potenziale;
- stima engagement radiale/assiale.

L’engagement calcolato dallo stock è più realistico della metrica geometrica
della Fase 3.

### 4.5 Rest machining

Dopo il roughing:

- heightfield residuo;
- regioni con `z > target_z`;
- genera rest map;
- confronta con feature target;
- usa `rest_machining` con utensile più piccolo.

### 4.6 Performance

- numpy vectorizzato;
- finestra locale per campione;
- passo di campionamento adattivo;
- risoluzione clampata a `max_cells`;
- niente Python loop per cella.

Target:

- stock 200×200 mm a 0.25 mm → 800×800 = 640k celle;
- job 2.5D medio < 300 ms;
- memoria < 64 MB.

### 4.7 Test

- flat cut abbassa z;
- ball/V lasciano il profilo corretto;
- due passate non rimuovono sotto target;
- rest map corretta;
- determinismo;
- clamp risoluzione;
- volume rimosso coerente con geometria semplice.

### 4.8 Uscita

`SimulationResult` con heightfield, rest map, engagement, collisioni base.
UI timeline e candidate evaluation.

---

## 5. Adaptive clearing

### 5.1 Obiettivo

Ridurre l’engagement massimo e mantenerlo in un range target, usando il
materiale reale (heightfield) e il tool asset.

Non è “un’altra operazione”: è un **solver di path**.

### 5.2 Approccio a stadi

**Stadio A — engagement-aware offset**

- genera offset clearing;
- simula con heightfield;
- misura engagement;
- se troppo alto, riduce stepover e rigenera;
- se troppo basso, aumenta stepover;
- 1–3 iterazioni;
- output: offset adattato, non ancora constant engagement.

**Stadio B — frontier / grid adaptive**

- griglia di materiale;
- tool center valido;
- avanza il tool rimuovendo materiale;
- sceglie la prossima mossa in base a:
  - materiale disponibile;
  - engagement target;
  - direzione;
  - distanza dal bordo;
- evita full slot e vuoto;
- usa trochoidal per gole.

**Stadio C — ibrido**

- adaptive per roughing largo;
- trochoidal per slot/gole;
- offset per finitura;
- scelta via cost model.

### 5.3 Contratti

```python
class AdaptiveSettings(BaseModel):
    target_engagement_fraction: float = 0.35
    max_engagement_fraction: float = 0.50
    stepover_min_mm: float
    stepover_max_mm: float
    feed_modulation: bool = True
    allow_trochoidal: bool = True

class AdaptiveResult(BaseModel):
    strategy: Literal["offset_adapted", "grid_adaptive", "hybrid"]
    loops: tuple[MotionPath, ...]
    engagement: EngagementReport
    cycle_length_mm: float
    air_length_mm: float
    warnings: tuple[str, ...]
    assumptions: tuple[str, ...]
```

### 5.4 Metriche di confronto

- engagement massimo;
- engagement medio;
- lunghezza taglio;
- lunghezza aria;
- tempo stimato;
- numero retract;
- usura stimata;
- rischio collisione;
- qualità superficiale attesa.

### 5.5 Criteri di accettazione

- max engagement ≤ target + tolleranza;
- nessun full slot non voluto;
- nessuna collisione;
- tempo non peggiore dell’offset oltre una soglia;
- deterministico;
- fallback offset sempre disponibile.

### 5.6 Test

- tasca rettangolare: adaptive vs offset;
- tasca con isola;
- slot stretto → trochoidal;
- regione ampia → offset/adaptive;
- utensile non center-cutting → entry ramp/helix;
- usura alta → warning/blocco;
- performance.

### 5.7 Rischio

L’adaptive vero è un progetto di ricerca. Va trattato come tale:

- prima un prototipo `offset_adapted`;
- poi `grid_adaptive`;
- solo se stabile, diventa default;
- altrimenti resta dietro flag e offset è il fallback.

---

## 6. Ordine di implementazione

### Settimana 1 — Binding topologico

- estendere `FaceInfo`/`EdgeInfo` nel binding PyO3;
- esporre surface type, axis/radius, face-edge adjacency;
- test su box, plate, foro, tasca.

### Settimana 2 — Feature recognition base

- face classification;
- adjacency graph;
- holes, faces, contours;
- pocket/slot;
- FeatureGraph;
- test corpus.

### Settimana 3 — Heightfield

- Heightfield class;
- tool profile;
- removal per motion;
- rest map;
- engagement;
- test.

### Settimana 4 — Adaptive A

- offset_adapted con feedback heightfield;
- confronto con offset;
- metriche.

### Settimana 5 — Adaptive B

- grid adaptive / frontier;
- trochoidal integration;
- candidate evaluation;
- benchmark.

### Settimana 6 — Integrazione

- UI feature tree + simulation timeline (se disponibile);
- decision log;
- documentazione;
- test end-to-end.

---

## 7. Criteri di uscita della Fase 4

- [ ] binding espone topologia sufficiente per feature recognition;
- [ ] FeatureGraph con holes/pockets/slots/contours;
- [ ] heightfield rimuove materiale e produce rest map;
- [ ] adaptive_adapted riduce max engagement vs offset su job di test;
- [ ] fallback offset sempre valido;
- [ ] test unit/integration/golden verdi;
- [ ] performance entro budget;
- [ ] documentazione aggiornata.

---

## 8. Rischi e mitigazioni

| Rischio | Mitigazione |
|---|---|
| Binding insufficiente | estendere prima di feature recognition |
| Falsi positivi feature | confidence + review + test corpus |
| Heightfield non gestisce 3D | limitare a 2.5D, 3D dopo |
| Adaptive instabile | prototipo dietro flag, fallback offset |
| Performance heightfield | numpy, window locale, clamp |
| Licenze | solo librerie permissive |
| Scope creep | criteri di uscita per settimana |

---

## 9. Cosa non fare

- non iniziare dall’adaptive senza feature/heightfield;
- non usare ML per feature recognition nella prima iterazione;
- non simulare voxel 3D completo per il 2.5D;
- non copiare codice GPL/AGPL;
- non dichiarare “adaptive” un offset con stepover ridotto;
- non esportare G-code senza simulazione e post.

---

## 10. Conclusione

Le tre feature sono una catena:

```text
Topologia → Feature → Stock → Adaptive → Candidate evaluation
```

Il punto di svolta è il **heightfield**: senza di esso l’adaptive è cieco.
Il punto di ingresso è il **binding topologico**: senza di esso la feature
recognition è indovinare.

La Fase 4 è pronta per essere eseguita in sei settimane, con fallback
deterministico e senza dipendenze copyleft.


---

## 11. Stato settimana 1 (binding topologico)

Fatto:

- `FaceInfo.surface` nel binding PyO3:
  - plane, cylinder, cone, sphere, torus;
  - normal/point, origin/axis/radius, apex/axis/half_angle, center/radius, center/axis/major/minor.
- `EdgeInfo.circle`:
  - center, axis, radius, start, end, angle.
- `Mesh.edge_faces`: facce per edge.
- `Mesh.face_edges(face_index)`: edge per faccia.
- test smoke aggiornato.

Verifica su `bottle_opener.step`:

```text
44 faces, 120 edges, 120 mesh edges
face surfaces: cylinder, ...
edge circles: radius 1.5, angle pi/2, ...
face_edges(0) -> [0, 1, 2, 3]
edge_faces sample -> [[0, 20], [0, 39], [0, 43]]
```

Il binding è pronto per la settimana 2: feature recognition deterministica.


---

## 12. Algoritmi di riferimento nel campo

Questa è la mappa degli algoritmi usati in feature recognition, simulazione
2.5D e adaptive clearing. Non è codice: è la letteratura/tecnica da cui derivare
specifiche proprie.

### 12.1 Topologia B-rep

- **Half-edge / winged-edge**: rappresentazione delle adiacenze faccia-edge-vertice.
- **Face adjacency graph (FAG)**: nodi = facce, archi = edge condivisi.
- **Attributed Adjacency Graph (AAG)**: FAG con attributi (concavità, angolo,
  tipo superficie). È la base classica della feature recognition.
- **Shell/lump decomposition**: separazione di solidi, cavità e isole.

Riferimenti classici:

- Joshi & Chang, *Graph-based heuristics for recognition of machined features
  from a 3D solid model*, CAD 1988.
- Shah, Mäntylä, Nau, *Advances in Feature Based Manufacturing*.

### 12.2 Classificazione delle superfici

- **Analytic surface fitting**: piano, cilindro, cono, sfera, toro.
- **Curvature analysis**: curvatura principale, gaussiana, media.
- **Normal clustering**: raggruppamento di facce per normale.
- **Region growing**: crescita di regioni per similarità di normale/curvatura.
- **Watershed / segmentation** su mesh.

SolidCraft ci dà già `FaceSurface` analitico, che è il punto di partenza migliore.

### 12.3 Feature recognition

Approcci principali:

1. **Rule-based / hint-based**
   - regole su facce, loop, assi, normali;
   - hole: cilindro + asse + loop;
   - pocket: floor planare + pareti;
   - slot: due pareti parallele;
   - contour: loop esterno.
   - È l’approccio della prima iterazione: deterministico, spiegabile.

2. **AAG + graph matching**
   - si costruisce l’Attributed Adjacency Graph;
   - si cercano sottografi corrispondenti a template di feature;
   - potente per feature standard, meno per feature interagenti.

3. **Hint-based / spatial reasoning**
   - si cercano “hint” geometrici (facce che suggeriscono una feature);
   - si risolve l’interazione tra feature.
   - Vandenbrande & Requicha, IEEE TPAMI 1993.

4. **Volume decomposition**
   - decomposizione convessa / cell decomposition;
   - le celle vengono aggregate in feature;
   - utile per feature complesse e interagenti.

5. **Medial axis / straight skeleton / Voronoi**
   - non è feature recognition pura;
   - è la base per decomporre tasche, trovare corridoi, rest machining.

6. **ML su B-rep/mesh**
   - BRepNet (Lambourne et al., CVPR 2021);
   - UV-Net (Jayaraman et al., CVPR 2021);
   - PointNet (Qi et al., 2017);
   - graph neural networks su AAG.
   - Utile in ricerca, ma richiede dataset e non è spiegabile come le regole.
   - Per AntCAM: **dopo** la baseline deterministica.

### 12.4 Pocket / area decomposition

- **Offset curves** con Clipper/Shapely.
- **Medial axis transform** per corridoi e centerline.
- **Straight skeleton** per decomposizione in regioni semplici.
- **Voronoi diagram** per prossimità e clearance.
- **Convex decomposition** per regioni lavorabili.
- **Wavefront / distance transform** per spessori locali.

### 12.5 Heightfield / stock simulation

- **Z-map / heightfield**: quota per cella; ideale 2.5D.
- **Dexel**: colonne lungo Z; più preciso dell’heightfield per pareti verticali.
- **Voxel**: occupazione 3D; più costoso.
- **SDF**: distanza firmata; utile per query e 3D.
- **Distance transform**: distanza dal bordo/materiale; utile per adaptive.
- **Morphological operations**: erosione/dilatazione per clearance e rest.
- **Swept volume**: unione dei volumi utensile lungo il path.

Riferimenti: Van Hook, *Real-time shaded NC milling display*, 1986; letteratura
dexel/Z-map; OpenVDB per SDF.

### 12.6 Adaptive / constant engagement

- **Constant engagement offset**: offset con stepover modulato.
- **Trochoidal / cycloidal milling**: loop circolari con avanzamento controllato.
- **Medial-axis-based clearing**: passate lungo l’asse mediano.
- **Grid-based frontier**: avanzamento su griglia di materiale.
- **A*/Dijkstra** su grafo di celle per path con costo.
- **Engagement-aware optimization**: funzione obiettivo su engagement, tempo,
  retract, usura.
- **Stability/force models**: Altintas, Budak, Kienzle, Merchant.

### 12.7 Scelta per AntCAM

Ordine:

1. **Surface analytic + AAG leggero + regole** per holes/pockets/slots/contours.
2. **Medial axis / distance transform** per decomposizione e adaptive.
3. **Heightfield** per stock/engagement.
4. **AAG + graph matching** per feature più complesse.
5. **ML** solo dopo aver costruito dataset e baseline.

La regola:

> prima deterministico e spiegabile; poi ibrido; il ML non è la scorciatoia.


---

## 13. Review settimana 1 — misure e ottimizzazioni

Misure sul binding (bottle/flange/spider):

- `faces()` 13–23 ms;
- `edges(include_circles=True)` 42 ms su 120 edge;
- `edges(include_circles=False)` 17 ms;
- `mesh()` 5–29 ms.

Ottimizzazioni applicate:

- `face_surface` e `edge_circle` calcolati fuori dal GIL (`detach`);
- tolleranza default legata alla dimensione del body (`size * 1e-3`, min 1 mm/1000);
- `edge.curve_kind` (`line`, `circle`, `freeform`, `unknown`);
- `edges(include_circles=False)` per evitare il costo del circle fitting quando
  serve solo la lista;
- `mesh.edge_faces` / `mesh.face_edges` per l’adiacenza.

Limite noto:

- `Body::edge_circle` ricalcola la lista degli edge unici per ogni edge; su
  modelli molto grandi è O(E²). Per la feature recognition useremo
  `include_circles=True` solo quando serve; la soluzione definitiva è una batch
  API nel kernel o una cache degli edge unici.

Nota: `include_circles=False` può marcare come `unknown` un edge a 2 punti che
sarebbe un piccolo arco. È una scelta esplicita per la modalità veloce.


### 13.1 Ottimizzazioni implementate

- `BodyPy.topology(tolerance_mm=None, include_circles=True)`:
  - una sola tassellazione per faces + edges + edge_faces;
  - cache Rust per `(tolerance_bits, include_circles)`;
  - facce con `surface` e normali;
  - edge con `curve_kind`, `circle`, mid/length;
  - `face_edges(face_index)` e `edge_faces_of(edge_index)`.
- `edge_circles()` batch nel kernel (patch locale
  `third_party/patches/solidcraft-edge-circles.patch`): da O(E²) a O(E);
  - misure kernel: 524 edge, 0.48 ms batch vs 31.59 ms per-edge (66x);
- misure:
  - bottle: primo `topology()` ~62 ms, ripetuto ~0.2 ms;
  - flange: ~15 ms, ripetuto ~0.4 ms;
  - spider: ~26 ms, ripetuto ~0.2 ms.

La feature recognition della settimana 2 userà `body.topology()` come input
unico, non tre chiamate separate.


---

## 14. Piano operativo settimana 2

Il dettaglio della feature recognition deterministica è in:

- [PLAN_WEEK_2_FEATURE_RECOGNITION.md](PLAN_WEEK_2_FEATURE_RECOGNITION.md)

Copre contratti, pipeline, regole holes/pockets/slots/contours, confidence,
test, piano giornaliero e criteri di uscita.


---

## 15. Piano operativo settimana 3

Il dettaglio della simulazione heightfield è in:

- [PLAN_WEEK_3_HEIGHTFIELD.md](PLAN_WEEK_3_HEIGHTFIELD.md)

Copre Z-map, settings, profili flat/ball/bull/vbit/drill, rimozione, volume,
rest map, engagement, collisioni base, integrazione FeatureGraph/ToolAsset,
test, performance e piano giornaliero.

La settimana 3 non include ancora adaptive clearing: quella resta la settimana 4.
