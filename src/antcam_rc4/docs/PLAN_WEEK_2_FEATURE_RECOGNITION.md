# Piano settimana 2 — Feature recognition deterministica

> Input: binding settimana 1 (`Body.topology()` con facce, edge, surface, circle,
> `edge_faces`, `face_edges`).
>
> Obiettivo: costruire il **FeatureGraph** che l’AI e il CAM useranno per decidere.

---

## 1. Obiettivo

Riconoscere, da un B-rep STEP, le feature che contano per un CAM 2.5D/3-assi:

- `FACE_PLANAR`
- `CONTOUR`
- `HOLE`
- `POCKET`
- `SLOT`
- `BOSS` (seconda iterazione)
- `CHAMFER` / `FILLET` (solo classificazione, non lavorazione)

Ogni feature deve avere:

- geometria di riferimento B-rep;
- tipo;
- profondità;
- apertura;
- asse;
- through/blind;
- confidenza;
- provenienza;
- evidenze;
- warning.

Non è ancora:

- ML;
- feature 3D freeform;
- feature parzialmente occultate;
- auto-apply sul progetto.

---

## 2. Dipendenze

### 2.1 Binding

Pronto:

- `body.topology()`: una tassellazione, cache per tolleranza;
- `face.surface`: plane/cylinder/cone/sphere/torus + normal/axis/radius;
- `edge.circle`: center/axis/radius/start/end/angle;
- `edge.curve_kind`: line/circle/freeform/unknown;
- `topology.face_edges(face)`;
- `topology.edge_faces_of(edge)`;
- `mesh.edge_faces`.

Da verificare/aggiungere se serve:

- `mesh.seams` / `smooth_edges` / `sharp_edges`: per unire facce della stessa
  superficie separate da seam (es. foro cilindrico splittato).
- `body.source_item` / fingerprint: per ID feature stabile.

Regola: **non** chiamare `faces()`, `edges()` e `mesh()` separatamente per la
feature recognition; usare `topology()`.

### 2.2 Edge circles: il limite O(E²) e come gestirlo

`solidcraft_kernel::edge_circle(b, edge)` fa, per ogni edge:

```rust
Body::unique_edges(&b.solid).into_iter().nth(edge)
```

`unique_edges` percorre e deduplica tutti gli edge del body. Chiamato una volta
per edge, il costo è O(E²).

Misure batch vs per-edge (kernel, dopo la patch locale):

| File | Edge | Batch | Per-edge | Speedup |
|---|---:|---:|---:|---:|
| bottle_opener | 120 | 0.13 ms | 3.20 ms | 25x |
| flange | 96 | 0.07 ms | 1.01 ms | 15x |
| mounting_spider | 168 | 0.16 ms | 3.18 ms | 19x |
| plate_100_holes | 524 | 0.48 ms | 31.59 ms | 66x |

La tassellazione di `Body::edges` resta dominante nel costo end-to-end; la
patch elimina solo la parte quadratica.

Misure end-to-end prima/dopo (topology):

- 120 edge → ~42 ms per la classificazione completa;
- 1.000 edge → ~3 s stimati (ordine di grandezza);
- 10.000 edge → non utilizzabile.

Opzioni:

| Opzione | Costo | Precisione | Note |
|---|---|---|---|
| `include_circles=False` | O(E) | niente circle | per liste/UI |
| face surfaces + edge_faces | O(E) | buona per holes/pockets | **scelta week 2** |
| circle fit da polyline nel binding | O(E) | approssimata | no fork |
| batch API nel kernel | O(E) | esatta | **patch locale applicata** |
| `edge_circle` on-demand | O(C·E) | esatta | solo feature selezionate |

Decisione week 2:

- usare `face.surface` + `edge_faces` per i seed (holes, pockets, slots, contours);
- `edge_circles()` batch già disponibile tramite patch locale, quindi la
  classificazione completa resta O(E);
- `include_circles=False` resta la modalità più veloce quando i cerchi non
  servono;
- `edge_circle` per-edge resta per query isolate.

### 2.3 Librerie

- Python puro + `numpy` + `shapely` (già presenti).
- Niente `networkx` obbligatorio: BFS/union-find bastano.
- Niente ML.

---

## 3. Contratti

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


class FeatureProvenance(StrEnum):
    DETERMINISTIC = "deterministic"
    USER = "user"
    ML = "ml"


class MachiningFeature(BaseModel):
    id: str
    kind: FeatureKind
    body_id: str
    face_indices: tuple[int, ...]
    edge_indices: tuple[int, ...]
    bbox_min: tuple[float, float, float]
    bbox_max: tuple[float, float, float]
    depth_mm: float | None
    opening_radius_mm: float | None
    axis: tuple[float, float, float] | None
    through: bool | None
    area_mm2: float | None
    confidence: float
    provenance: FeatureProvenance
    evidence: tuple[str, ...]
    warnings: tuple[str, ...]


class FeatureRelation(BaseModel):
    parent_id: str
    child_id: str
    kind: Literal["contains", "touches", "coaxial", "overlaps"]


class FeatureGraph(BaseModel):
    body_id: str
    features: tuple[MachiningFeature, ...]
    relations: tuple[FeatureRelation, ...]
    warnings: tuple[str, ...]
```

ID feature:

```text
feat_<sha256(kind + sorted(face_indices) + body_fingerprint)[:12]>
```

Deve essere stabile tra riaperture dello stesso STEP.

---

## 4. Pipeline

```text
1. Body.topology()
2. Face graph:
   - nodi = facce
   - archi = edge condivisi (edge_faces)
   - attributi = surface kind, normal/axis, area, concavità
3. Face classification:
   - plane orizzontale / verticale / inclinato
   - cylinder verticale / orizzontale
   - cone/sphere/torus
   - freeform
4. Seed detection:
   - HOLE: faccia cilindrica con asse ~Z
   - FACE_PLANAR: faccia piana orizzontale
   - CONTOUR: loop esterno di faccia/body
5. Region growing:
   - POCKET: floor planare + pareti connesse
   - SLOT: due pareti parallele + fondo
   - isole: loop interni
6. Geometry extraction:
   - bbox, depth, opening, through/blind, axis
7. Confidence + evidence
8. FeatureGraph + relations
```

---

## 5. Regole di riconoscimento

### 5.1 FACE_PLANAR

- `face.surface["kind"] == "plane"`;
- normale ~Z → faccia orizzontale;
- normale ~X/Y → parete verticale;
- area e bbox;
- confidence alta se area > soglia.

### 5.2 HOLE

Seed:

- faccia `cylinder`;
- asse ~Z (tolleranza configurabile, es. 1°);
- loop circolare o cilindro chiuso;
- diametro = 2 × radius.

Geometria:

- centro XY = asse;
- profondità = top stock − fondo;
- `through` se il cilindro attraversa il body / stock;
- `opening_radius` = raggio;
- countersink/counterbore: se ci sono facce coniche/piane coassiali, aggiungere
  `kind` secondario o warning “countersink/counterbore detected”.

Merge:

- facce cilindriche coassiali e con stesso raggio separate da seam →
  un’unica HOLE;
- usa `seam`/`smooth` se disponibili, altrimenti confronto surface + adiacenza.

### 5.3 CONTOUR

- loop esterno di una faccia planare o del body;
- edge `line`/`circle`/`freeform`;
- area, bbox, lunghezza;
- confidence alta se loop chiuso.

### 5.4 POCKET

Seed:

- floor planare orizzontale;
- pareti verticali connesse al floor;
- loop chiuso.

Geometria:

- bbox del floor;
- profondità = top − floor Z;
- apertura = area del loop superiore;
- isole = loop interni del floor;
- `opening_radius` = metà della dimensione minima.

Regole:

- il floor non deve essere la faccia top del body;
- le pareti devono essere connesse al floor via edge;
- se il loop non è chiuso → warning “open pocket”, confidence media/bassa.

### 5.5 SLOT

- due pareti verticali parallele;
- fondo planare o curvo;
- larghezza ≈ distanza tra pareti;
- aperto/chiuso;
- confidence alta se le pareti sono parallele e il fondo è connesso.

### 5.6 BOSS

Seconda iterazione:

- regione rialzata rispetto al piano circostante;
- floor top + pareti;
- usata per evitare di tagliarla o per lavorarla.

### 5.7 CHAMFER / FILLET

- facce coniche strette → chamfer;
- facce toroidali strette → fillet;
- solo classificazione e warning, non operazioni nella settimana 2.

---

## 6. Confidence

| Condizione | Confidence |
|---|---|
| superficie analitica + loop chiuso + geometria coerente | 0.90–1.00 |
| feature valida ma con seam/facce multiple | 0.75–0.90 |
| loop aperto o interazione con altre feature | 0.50–0.75 |
| geometria ambigua / freeform | 0.20–0.50 |

Regola:

> una feature a bassa confidenza non viene usata per auto-generare operazioni;
> viene mostrata all’utente con evidenze e warning.

---

## 7. Struttura file

```text
src/antcam_rc4/src/antcam_rc4/features/
├── __init__.py
├── models.py          # FeatureKind, MachiningFeature, FeatureGraph
├── graph.py           # face graph, adjacency, merge seams
├── classify.py        # surface/face classification
├── holes.py           # hole detection
├── pockets.py         # pocket/slot detection
├── contours.py        # contour/planar face detection
├── recognizer.py      # FeatureRecognizer.recognize(...)
└── README.md
```

Test:

```text
tests/unit/test_feature_models.py
tests/unit/test_feature_classify.py
tests/unit/test_feature_holes.py
tests/unit/test_feature_pockets.py
tests/integration/test_feature_recognition_corpus.py
```

---

## 8. Piano giornaliero

### Giorno 1 — Contratti e grafo

- `models.py`: FeatureKind, MachiningFeature, FeatureGraph, relations.
- `graph.py`: face graph da `topology.face_edges`/`edge_faces`.
- `classify.py`: plane/cylinder/cone/sphere/torus/freeform; normal/axis.
- test: box, plate, flange.

### Giorno 2 — Holes e planar faces

- `holes.py`: seed cilindrico, asse Z, raggio, profondità, through.
- merge facce coassiali/seam.
- `contours.py`: FACE_PLANAR + CONTOUR.
- test: `flange.step`, `bottle_opener.step`, `washer.step`.

### Giorno 3 — Pockets

- floor planare + pareti connesse.
- isole = loop interni.
- profondità/apertura.
- open pocket warning.
- test: STEP con tasca sintetica.

### Giorno 4 — Slots, confidence, relations

- slot: pareti parallele + fondo.
- confidence/evidence.
- relations contains/touches/coaxial.
- test: slot sintetico, pocket con isola.

### Giorno 5 — Integrazione e hardening

- corpus feature golden.
- performance su `topology()`.
- determinismo ID.
- documentazione.
- review.

---

## 9. Test e criteri di uscita

### Test unit

- surface classification;
- face graph adjacency;
- hole detection (diameter, axis, depth, through);
- planar/contour;
- pocket with island;
- slot;
- confidence/evidence;
- deterministic ID.

### Test integration

- `flange.step` → holes + contour;
- `bottle_opener.step` → holes + planar + contour;
- `mounting_spider.step` → holes/contours;
- STEP sintetico con pocket/slot;
- golden JSON di feature (normalizzato).

### Performance

- `topology()` una volta;
- feature recognition < 100 ms su pezzi hobbisti;
- niente doppia tassellazione.

### Criteri di uscita

- [ ] FeatureGraph con FACE_PLANAR, CONTOUR, HOLE, POCKET, SLOT.
- [ ] ogni feature ha confidence/evidence.
- [ ] ID stabili.
- [ ] test unit/integration/golden verdi.
- [ ] nessuna regressione RC4.
- [ ] documentazione aggiornata.

---

## 10. Rischi

| Rischio | Mitigazione |
|---|---|
| facce split da seam | merge per surface + seam/edge adjacency |
| pocket con floor non planare | classificare come freeform/unsupported, warning |
| hole con countersink | rilevare facce coassiali, warning |
| falsi positivi | confidence + review + corpus |
| performance | usare `topology()` cache; niente doppie chiamate |
| feature interaction | relazioni + warning; non forzare |
| ML temptation | niente ML nella prima iterazione |

---

## 11. Cosa non fare

- non usare ML per la prima versione;
- non riconoscere feature 3D freeform;
- non auto-generare operazioni da feature a bassa confidenza;
- non chiamare `faces()`/`edges()`/`mesh()` separatamente;
- non copiare algoritmi GPL/AGPL;
- non nascondere warning.

---

## 12. Conclusione

La settimana 2 trasforma il binding topologico in un **FeatureGraph**
spiegabile:

```text
Body.topology()
  → face graph
  → seeds
  → region growing
  → MachiningFeature[]
  → FeatureGraph
```

Questo è l’input che mancava all’AI e al CAM per decidere:

- quale utensile entra in un foro;
- quale strategia usare per una tasca;
- dove serve rest machining;
- quale feature è ambigua e va revisionata.

Senza FeatureGraph, l’AI può solo indovinare.
Con FeatureGraph, può proporre e spiegare.

---

## 13. Stato implementazione (week 2)

Implementato in `src/antcam_rc4/src/antcam_rc4/features/`:

- `models.py`: `FeatureKind`, `FeatureOptions`, `MachiningFeature`,
  `FeatureRelation`, `FeatureGraph`, `FaceLoop`;
- `graph.py`: `FaceGraph` da `topology.face_edges` / `edge_faces`;
- `classify.py`: orientamento facce, ruolo, cilindri interni/esterni;
- `contours.py`: ricostruzione loop e segmenti esatti `line`/`arc`;
- `holes.py`: fori su qualsiasi asse, merge di facce coassiali, through/blind,
  coverage circolare, warning countersink/counterbore;
- `pockets.py`: pocket/slot aperti/chiusi con edge-level support e aperture;
- `bosses.py`: BOSS da top face + pareti esterne + base plane;
- `chamfers.py`: CHAMFER da coni stretti, FILLET da tori sottili;
- `recognizer.py`: orchestrazione, ID stabili, relazioni;
- `README.md`: contratti e limiti.

Supporto binding aggiunto:

- `FaceInfo.normal`: normale media area-weighted;
- `FaceInfo.radial_dot`: dot normale/radiale per cilindri, così un cilindro
  esterno full-circle non viene scambiato per un foro.

### Contorni esatti

`ContourSegment` emette segmenti diretti:

- `line`: start/end esatti;
- `arc`: center/axis/radius/angle/start/end esatti;
- `polyline`: fallback per edge freeform, marcato `exact=False`.

L'area dei loop chiusi è calcolata analiticamente con Green (`line` + `arc`),
non dalla polyline campionata.

### Pocket/slot aperti

Algoritmo implementato:

1. loop del floor ricostruito da segmenti esatti;
2. classificazione edge-level: parete interna / parete esterna / apertura;
3. run contigui non supportati → aperture con larghezza e direzione;
4. rapporto di chiusura pesato sulla lunghezza;
5. coppia di pareti planari opposte → candidato slot;
6. dimensioni slot da distanza tra piani e extent lungo l'asse;
7. soglia `slot_min_aspect_ratio`;
8. ruolo `closed_pocket` / `open_pocket` / `closed_slot` / `open_slot`.

Campi nuovi: `open`, `open_sides`, `opening_width_mm`, `opening_direction`,
`slot_width_mm`, `slot_length_mm`, `slot_axis`.

### BOSS / CHAMFER / FILLET

- **BOSS**: faccia top orizzontale + pareti esterne + piano di base intermedio;
  le pareti cilindriche interne sono ammesse come fori passanti nel boss.
- **CHAMFER**: faccia conica con half-angle 10–80°, altezza assiale confrontabile
  col raggio, almeno due facce adiacenti.
- **FILLET**: faccia toroidale con `minor <= 0.25 * major`; il raggio del tubo è
  il raggio del fillet.

### Test

`tests/test_features.py`:

- flange: 5 fori (1 centrale r12 through + 4 r3 blind), planar/contours;
- bottle: fori interni, esclusione cilindro esterno r6;
- mounting_spider: fori r1.8/r3.35/r17, counterbore non classificati pocket;
- pocket sintetica e slot sintetico via STEP OCP;
- contorni esatti line/arc e area analitica;
- determinismo `to_dict()`;
- opzioni include/filtri;
- boss sintetico, chamfer conico e fillet toroidale;
- pocket chiusa, pocket aperta e slot aperto;
- face graph e loop reconstruction.

### Performance

| File | Topology | Recognize | Repeat |
|---|---:|---:|---:|
| flange | ~50 ms | ~3.7 ms | ~2.9 ms |
| bottle_opener | ~23 ms | ~3.1 ms | ~2.9 ms |
| mounting_spider | ~23 ms | ~5.7 ms | ~5.7 ms |

La recognition usa una sola topologia e non richiama `faces()`/`edges()`/`mesh()`
separatamente.

### Limiti residui

- ~~fori orizzontali non riconosciuti come `HOLE`~~ → ora riconosciuti e marcati
  `setup="indexed_4axis"`;
- ~~pocket/slot conservativi~~ → classificazione `closed`/`open`, numero lati
  aperti, larghezza/direzione apertura e geometria slot;
- ~~`BOSS`, `CHAMFER`, `FILLET` non ancora emessi~~ → ora classificati con
  normali/assi, base plane, cono stretto e toro con tubo piccolo;
- nessuna ML e nessuna auto-generazione di operazioni;
- i contorni sono esatti per linee/archi; resta il fallback `polyline` per gli
  edge freeform.
