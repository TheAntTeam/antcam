# ADR-001 — SolidCraft come kernel geometrico unico, OCP rimosso

- Stato: **accettato e attuato** (decisione RC4; rimozione OCP completata il 2026-12-01, fase 3 di
  `PLAN_RC4_STABILIZATION.md`; benchmark in `reports/kernel/STEP_IMPORT_BENCH.md`)
- Data: 2026-11-01
- Contesto: AntCAM RC4, import STEP, B-rep, mesh con face ID, futura pipeline CAM

---

## 1. Decisione

RC4 adotta **`solidcraft-kernel` (truck) come unico kernel B-rep** per:

- import STEP;
- geometria e topologia (shell, facce, edge, vertici);
- mesh di display;
- face ID / edge ID / provenienza;
- query geometriche (bbox, volume, contains, nearest edge, faces, edges);
- operazioni B-rep disponibili nel kernel (booleane, offset, sezioni, misure).

**OpenCascade (OCP) viene rimosso dalle dipendenze runtime di RC4.**

Il binding Python `antcam_solidcraft` è il confine tra Python e il kernel Rust.

---

## 2. Perché

### 2.1 Una sola verità B-rep

Con OCP + SolidCraft avremmo due B-rep dello stesso STEP:

```text
STEP → OCP TopoDS     → CAM
STEP → truck Solid    → mesh/display
```

Due kernel, due interpretazioni, due import. Rischio di facce/edge disallineati e
toolpath che non corrispondono alla mesh mostrata.

Con un kernel unico:

```text
STEP → truck Solid → mesh + face/edge ID + CAM
```

una sola verità, una sola numerazione, una sola tolleranza.

### 2.2 Import e mesh migliori per tolleranze fini

SolidCraft ha dimostrato:

- import STEP con product tree, assembly, unità, colori, nomi, provenienza;
- mesh di display con chord/angle controllati (`fine`/`ultra`);
- refinement view-dependent;
- cache per livello;
- nessun caso patologico OCP `BRepMesh` a 0,05 mm sui file di test.

### 2.3 Peso runtime

Misure sul nostro ambiente:

| Voce | Dimensione |
|---|---:|
| `OCP/` | ~155 MB |
| `cadquery_ocp.libs/` | ~285 MB |
| `vtkmodules/` | ~638 MB |
| `matplotlib/` | ~25 MB |
| **Totale OCP + dipendenze** | **~1,1 GB** |
| Wheel `antcam_solidcraft` | **~1,9 MB** |

Il binding elimina OCP, VTK e matplotlib dal runtime.

### 2.4 Face/edge ID già pronti

`Mesh.tri_face` mappa ogni triangolo alla faccia B-rep.
`Body.faces()` e `Body.edges()` restituiscono indici, area, centroide, normale, polilinee.
È esattamente il modello richiesto per picking e feature selection.

---

## 3. Conseguenze

### 3.1 Positive

- Kernel unico e coerente.
- Import STEP di qualità, con assembly e provenienza.
- Mesh fine senza OCP patologico.
- Runtime molto più piccolo.
- Face/edge ID nativi.
- Possibilità di usare le operazioni B-rep del kernel (booleane, offset, sezioni).
- Il binding isola Python dall'API Rust 0.x.

### 3.2 Negative / costi

- Serve toolchain Rust per buildare il binding.
- ~~Serve un checkout SolidCraft (`third_party/solidcraft`, ~227 MB) in sviluppo.~~
  Superato: il kernel è in-tree in `kernel/` (~7 MB, decisione D3 di `PLAN_RC4_STABILIZATION.md`).
- ~~Il kernel è 0.x: API e comportamento possono cambiare.~~ Superato: il kernel è codice AntCAM,
  le modifiche sono nostre e tracciate in `kernel/PROVENANCE.md`.
- Il kernel ha molti più LOC di quanto serve per il CAM; compile time iniziale ~50 s.
- **SolidCraft è un kernel CAD, non un CAM**: offset utensile, pocketing, rest
  machining, finishing, engagement, usura e post-processing restano da costruire.
- Alcune operazioni CAM-specific non esistono nel kernel:
  - offset di contorni 2D per compensazione utensile;
  - offset di tasche con isole;
  - rest machining;
  - generazione di passate;
  - simulazione material removal.
- Rischio di bug del kernel su geometrie CAM complesse; serve una suite di regressione.

### 3.3 Cosa resta in Python

Il kernel non sostituisce tutto. Restano nostri:

- toolpath engine e strategie;
- offset 2D (pyclipper/shapely) per compensazione e pocket;
- simulazione stock (heightfield/SDF);
- collisioni e verifica;
- post-processor;
- AI decision layer;
- UI.

La regola:

> Tutto ciò che è B-rep/topologia passa da SolidCraft.
> Tutto ciò che è CAM/percorso/simulazione resta nel nostro codice.

---

## 4. Architettura target

```text
┌──────────────────────────────────────────────────────────┐
│ UI / applicazione                                        │
├──────────────────────────────────────────────────────────┤
│ CAM Python                                               │
│  feature selection · toolpath · offset 2D · simulation   │
│  post · AI                                               │
├──────────────────────────────────────────────────────────┤
│ antcam_solidcraft (PyO3)                                 │
│  StepDocument · Body · Mesh · FaceInfo · EdgeInfo        │
├──────────────────────────────────────────────────────────┤
│ solidcraft-kernel (Rust/truck)                           │
│  STEP parser · B-rep · topology · mesh · B-rep ops       │
└──────────────────────────────────────────────────────────┘
```

Nessun `import OCP` deve restare in RC4.

---

## 5. Piano di migrazione

### Fase 0 — Binding stabile (fatto)

- [x] PyO3 + maturin.
- [x] `StepDocument`, `StepDocumentReader`.
- [x] mesh con `tri_face`.
- [x] faces/edges/nearest_edge/contains.
- [x] smoke test.

### Fase 1 — Adapter Python e rimozione OCP

- creare `antcam_rc4/geometry/` con API Python stabile:
  - `StepImportService`;
  - `BodyHandle`;
  - `MeshData`;
  - `FaceRef`, `EdgeRef`.
- sostituire l'import STEP RC4 con `antcam_solidcraft`.
- rimuovere `cadquery-ocp` da `pyproject.toml`.
- test end-to-end: import → mesh → viewer → picking faccia.

### Fase 2 — Feature selection e 2.5D

- selezione faccia/edge dal viewport tramite `tri_face` e `EdgeInfo`.
- estrazione contorni/piani.
- offset 2D con pyclipper/shapely.
- prima operazione CAM: profiling/pocketing.
- verifica su face ID: il toolpath deve riferirsi alla faccia B-rep originale.

### Fase 3 — Operazioni B-rep CAM

- usare `boolean`, `offset_faces`, `offset_surface`, `planar_boolean`,
  `section`, `distance`, `boundary` dove servono.
- stock model e rest machining.
- simulazione heightfield/SDF.
- test di regressione su geometrie reali.

### Fase 4 — Packaging

- wheel Windows/Linux.
- bootstrap SolidCraft solo in sviluppo.
- `cargo-deny` / NOTICE.
- pin `v0.22.1`; fork se serve un patch.
- CI: build wheel, smoke STEP, mesh fine, face ID, no OCP import.

---

## 6. Rischi e mitigazioni

| Rischio | Mitigazione |
|---|---|
| API 0.x instabile | pin tag/commit, adapter Python, contract test |
| Bug kernel su geometrie CAM | corpus di regressione, fork con patch, fallback |
| Mancano offset CAM | implementare in Python (pyclipper) o nel kernel |
| Build Rust su Windows | CI Windows/MSVC, wheel prebuilt |
| Checkout 227 MB | bootstrap dev, non committare; wheel 1.9 MB |
| Doppio kernel residuo | vietare `import OCP` in RC4, test CI |
| Licenze | NOTICE, cargo-deny, attribution |
| Performance build | CI cache Cargo, release profile, wheel |

---

## 7. Criteri di accettazione

- [x] RC4 importa STEP senza OCP (`geometry/`).
- [x] Nessun `import OCP` nel codice RC4 (`tests/test_no_opencascade.py`; solo tool dev opzionali in `tools/`).
- [x] Mesh con `tri_face` e face/edge ID usata dal viewport (evidenziazione feature).
- [ ] Picking faccia → `FaceRef` B-rep.
- [ ] Toolpath 2.5D generato su geometria importata.
- [x] Test su `bottle_opener`, `flange`, `mounting_spider` (Python) e `plate_100_holes` (kernel Rust).
- [ ] Wheel Windows + Linux.
- [x] Dimensione runtime senza OCP/VTK (venv da ~2,0 GB a ~0,9 GB incluse le dipendenze dev).
- [x] Documentazione bootstrap e licenze (`kernel/PROVENANCE.md`, `kernel/THIRD-PARTY.md`).

---

## 8. Nota finale

La decisione non è “SolidCraft fa tutto il CAM”. È:

> SolidCraft diventa l'unico kernel B-rep; il CAM resta nostro e viene costruito sopra
> l'API del kernel.

Questa è la scelta che elimina la doppia verità geometrica e sfrutta il miglior
import/mesh disponibile, al costo di mantenere un binding Rust e di costruire la parte
CAM-specific sopra `truck`.
