# SolidCraft — binding Python del kernel Rust

> **Documento storico.** Dal commit di distacco il kernel è in-tree (`kernel/`) e il binding è
> `kernel/crates/py/`; `third_party/` e le patch non esistono più. Vedi `kernel/PROVENANCE.md`
> e `kernel/crates/py/README.md`.

> Obiettivo: usare `solidcraft-kernel` da Python per import STEP, B-rep, mesh fine,
> face/edge ID e query geometriche, mantenendo il B-rep come verità.
>
> Verdetto: **fattibile e sensato**, ma non è un simple `pip install`.
> Richiede un fork/submodule del workspace SolidCraft e una scelta architetturale sul kernel.
>
> **PoC realizzato**: `src/antcam_rc4/bindings/solidcraft-py/` compila con PyO3/maturin
> e funziona su STEP reali. Dettagli in fondo al documento.

---

## 1. Cosa ho verificato nel codice

`solidcraft-kernel` è una libreria Rust pubblica, non solo un binario. Espone:

```rust
pub use step_in::{
    ImportedBody, StepImport, StepNode, StepReading,
    step_import, step_import_shared, ...
};

pub use ops::{place_matrix, transform_matrix, ...};
```

`ImportedBody` contiene:

- `name`, `color`, `path`, `instance`, `closed`, `file_faces`;
- `source_item`, `face_origin`;
- `body: Body` (B-rep + topologia).

`Body` espone:

- `display_mesh(tol)`;
- `display_mesh_angular(tol, angle)`;
- `reference_display_mesh_angular(tol, angle)`;
- `faces(tol)` -> area, centroid, normal;
- `edges(tol)` -> polylines;
- `nearest_edge(point, tol)`;
- `contains(point)`;
- `outline_bounds()`;
- `face_count()`, `edge_count()`, `vertex_count()`;
- `validity()`, `volume_at(tol)`.

`solidcraft_geom::Mesh` contiene:

```rust
pub struct Mesh {
    pub positions: Vec<Vec3>,
    pub normals: Vec<Vec3>,
    pub triangles: Vec<[u32; 3]>,
    pub tri_face: Vec<u32>,   // face id per triangolo
    pub edges: Vec<Vec<Vec3>>,
    ...
}
```

Questo è **esattamente** ciò che serve per visualizzazione + picking con face/edge ID.

---

## 2. Il problema del build: i vendor patch

Ho provato un crate esterno:

```toml
[dependencies]
solidcraft-kernel = { git = "https://github.com/tangency-labs/solidcraft", tag = "v0.22.1" }
```

Risultato: **29 errori di compilazione**. Motivo:

- il workspace SolidCraft ha un `[patch.crates-io]` che sostituisce `truck-geometry`,
  `truck-shapeops`, `truck-stepio`, `truck-meshalgo`, `matext4cgmath` con fork in `vendor/`;
- una dipendenza git esterna **non eredita** quel `[patch.crates-io]`;
- quindi `solidcraft-kernel` viene compilato contro i crate `truck` di crates.io, che non hanno
  le API/fix usati da SolidCraft.

Conclusione: per un binding nativo serve una di queste tre strade:

1. **Fork del workspace SolidCraft** con dentro il crate PyO3 (consigliato).
2. **Submodule** `third_party/solidcraft` + wrapper crate nostro con gli stessi `[patch.crates-io]`
   puntati ai vendor del submodule.
3. **Vendor selettivo** di `crates/kernel`, `crates/geom` e dei `vendor/truck-*`, con un workspace
   nostro che definisce `version.workspace`, `edition.workspace`, `[patch.crates-io]`, ecc.

La strada 1 è la più semplice da mantenere: il binding è un membro del workspace, quindi eredita
automaticamente patch, profili e dipendenze vendor.

---

## 3. Architettura consigliata: PyO3 + maturin

```text
solidcraft/                         # fork o submodule, pin v0.22.1
├── crates/kernel/                  # già esiste
├── crates/geom/                    # già esiste
├── vendor/truck-*                  # già esiste
└── bindings/
    └── solidcraft-py/
        ├── Cargo.toml              # crate cdylib, PyO3
        ├── pyproject.toml          # maturin
        └── src/lib.rs
```

Il crate binding espone **solo**:

- import STEP;
- B-rep handle opaco;
- mesh + face ID + edge polylines;
- face/edge query;
- eventualmente transform/place.

Non espone UI, `solidcraft-doc`, `solidcraft-engine`, `solidcraft-io` intero.

### Perché non esporre il B-rep a Python

Il B-rep è un `truck::Solid`, con tipi Rust e lifetime non banali. Esporlo direttamente a Python
sarebbe fragile. Meglio:

```python
doc = StepDocument.from_path("part.step")
body = doc.bodies[0]
mesh = body.mesh(tolerance_mm=0.02, angle_deg=2.0)
faces = body.faces(tolerance_mm=0.02)
edges = body.edges(tolerance_mm=0.02)
```

Il B-rep resta in Rust dietro un handle opaco; Python riceve solo dati piatti e query.

---

## 4. API Python proposta

```python
from antcam_solidcraft import StepDocument, StepReading

# import completo
doc = StepDocument.from_path("part.step", names="auto")
print(doc.schema, doc.system, doc.warnings)
print(doc.tree)  # prodotti/occorrenze

for body in doc.bodies:
    print(body.name, body.closed, body.face_count, body.edge_count)
    print(body.bbox_min, body.bbox_max)

    mesh = body.mesh(tolerance_mm=0.02, angle_deg=2.0)
    mesh.positions   # np.ndarray (N, 3) float32/float64
    mesh.normals     # np.ndarray (N, 3)
    mesh.triangles   # np.ndarray (M, 3) uint32
    mesh.tri_face    # np.ndarray (M,) uint32
    mesh.edges       # list[np.ndarray]

    faces = body.faces()   # index, area, centroid, plane_normal
    edges = body.edges()   # index, points, mid, length

    hit = body.nearest_edge((x, y, z), tolerance_mm=0.1)
    inside = body.contains((x, y, z))
```

Import incrementale per progress/cancel:

```python
reader = StepReading.from_bytes(data, file_name="part.step")
while reader.step():
    print(reader.progress())  # (done, total)
doc = reader.finish()
```

Per file grandi, il loop `step()` converte un batch di solidi per volta. È il modello già usato
dalla web app di SolidCraft.

### Implementazione PyO3

- `#[pyclass]` opachi: `StepDocument`, `StepBody`, `StepReading`, `MeshArrays`.
- `Python::allow_threads` intorno a `step_import`, `display_mesh_angular`, `faces`, `edges`.
- `numpy` crate per restituire `PyArray2<f32>` / `PyArray1<u32>`.
- Errori Rust -> eccezioni Python (`StepImportError`, `GeometryError`).
- `MeshArrays` restituisce array C-contiguous; copia dai `Vec<Vec3>`/`Vec<[u32;3]>`.
- Per le mesh grandi, valutare zero-copy con owner Rust + `PyArray` view; la copia è più semplice
  e sicura per la prima versione.
- GIL: tutto il lavoro pesante fuori dal GIL; la creazione degli array riacquisisce il GIL.

### Progress/cancel

`solidcraft_kernel::watch` è pubblico:

```rust
pub trait Watch: Send + Sync {
    fn cancelled(&self) -> bool;
    fn progress(&self, stage: &'static str, done: usize, total: usize);
}
pub fn watching<R>(watch: Arc<dyn Watch>, f: impl FnOnce() -> R) -> R;
```

Si può esporre un `CancelToken` opaco con un `AtomicBool`; il watch Rust lo legge. Per il progress,
si può:

- usare `StepReading::step()` e `progress()` (semplice, consigliato);
- oppure implementare un `Watch` che aggiorna un contatore atomico, letto da Python.

Evitare callback Python dentro `Watch`: verrebbero chiamate da thread worker senza GIL e
complicherebbero il lifecycle. Meglio polling di un contatore.

---

## 5. Build e distribuzione

- **maturin** per costruire wheel.
- Target iniziale: CPython 3.13 x86_64.
- Windows: toolchain MSVC + Rust stable; SolidCraft ha già build Windows.
- Linux: wheel manylinux; dipendenze Rust statiche, niente OCP.
- `abi3` opzionale: PyO3 `abi3-py313` riduce il numero di wheel, ma `numpy` e alcune API possono
  limitare la scelta. Per la prima versione, wheel per CPython 3.13 è più semplice.
- CI:
  - build wheel Linux + Windows;
  - smoke test su 3-5 STEP (box, flange, assembly, NURBS, plate_100_holes);
  - test mesh fine/ultra, face IDs, edge IDs, progress, cancel;
  - test che un file enorme venga rifiutato dal limite byte;
  - test di non-regressione sul numero di facce/triangoli.
- Dimensioni: il kernel + truck compilato è nell’ordine di decine di MB per wheel; accettabile per
  un’app desktop, da misurare.

---

## 6. Licenza

SolidCraft workspace: `MIT OR Apache-2.0` (il repository GitHub indica Apache-2.0).
`truck` e le altre dipendenze sono permissive (Apache-2.0/MIT).

Obblighi pratici:

- includere `LICENSE`/`NOTICE` di SolidCraft e delle dipendenze;
- indicare che il binding usa codice SolidCraft e che è un fork/derivato;
- non usare trademark SolidCraft per il nostro prodotto;
- `cargo-deny` / `cargo-about` in CI per il controllo licenze;
- se modifichiamo i crate vendor, mantenere le notice e documentare le modifiche.

Non è un problema legale, ma va fatto con ordine.

---

## 7. Il problema architetturale: quale B-rep è la verità?

Questo è il punto più importante.

Se usiamo il binding SolidCraft, il B-rep è un `truck::Solid`. Il nostro CAM, oggi, ragiona su
OCP `TopoDS_Shape`. Non sono convertibili direttamente.

Due scenari:

### A. SolidCraft/truck diventa il kernel unico

```text
STEP → solidcraft-kernel (truck B-rep) → Python binding
     → mesh + face/edge ID per viewport
     → toolpath engine costruito su truck/SolidCraft
```

Vantaggi:

- una sola verità geometrica;
- import/mesh/face ID eccellenti;
- niente doppio import.

Costo:

- il CAM deve usare truck/SolidCraft, non OCP;
- offset, compensazione, drilling, pocketing, finishing vanno implementati su quel kernel;
- è una scelta di lungo periodo, non un “binding accessorio”.

### B. OCP resta il kernel CAM, SolidCraft è solo mesher

```text
STEP → OCP (TopoDS)  → CAM toolpath
STEP → SolidCraft    → mesh display + face/edge ID
```

Vantaggi:

- OCP resta la verità per il CAM;
- il binding serve solo per visualizzazione/picking.

Costo:

- due B-rep dello stesso file, potenzialmente diversi;
- doppio import;
- rischio di disallineamento tra facce OCP e facce SolidCraft;
- la mesh non è derivata dal B-rep usato per il toolpath.

### C. SolidCraft importa, OCP riceve via STEP

```text
STEP → SolidCraft (verità/display)
     → export STEP → OCP (CAM)
```

Vantaggi:

- una sola sorgente per l’import;
- OCP può usare il STEP normalizzato.

Costo:

- export/import STEP in più;
- possibili perdite/trasformazioni;
- lento e ridondante.

### Raccomandazione

- Se l’obiettivo è **solo mesh fine + face ID per viewport**, il binding SolidCraft come servizio
  di meshing è ragionevole, ma va accettato il doppio kernel o il doppio import.
- Se l’obiettivo è **una sola verità B-rep per tutto il CAM**, allora il binding SolidCraft è il
  primo passo per adottare `truck` come kernel unico. È una decisione molto più grande.
- Non userei il binding SolidCraft solo per “avere mesh più belle” mantenendo OCP come verità CAM:
  è la combinazione con più rischio di incoerenza.

---

## 8. Rischi

| Rischio | Mitigazione |
|---|---|
| API 0.x instabile | pin tag `v0.22.1` / commit, adapter layer, contract tests |
| Vendor patch complicate | fork/submodule del workspace, non dipendenza git esterna |
| Build lungo/pesante | CI cache Cargo, wheel prebuilt, build release |
| Windows/MSVC | CI Windows, test wheel, static CRT |
| Doppio B-rep | decidere kernel unico o accettare doppio import con verifica bbox/volume/faces |
| GIL/thread | allow_threads, niente callback Python nei worker |
| Memoria mesh | numpy copy, limiti triangoli, mesh per livelli/cache |
| Licenze | NOTICE, cargo-deny, attribution |
| `dome.step` display 0 | test conformance, fallback `reference_display_mesh_angular` |

---

## 9. Piano consigliato

### Fase 0 — Proof of concept (1-2 giorni)

- fork/submodule SolidCraft pinnato `v0.22.1`;
- crate PyO3 minimale con:
  - `StepDocument.from_path`;
  - `body.mesh(tol, angle)` -> numpy arrays;
  - `body.faces()`, `body.edges()`;
- build con maturin;
- test su 3 STEP reali e `plate_100_holes`.

### Fase 1 — Binding di produzione (3-5 giorni)

- `StepReading` incrementale + progress;
- gestione errori, limiti byte/body/triangoli;
- `tri_face`, `edges`, `nearest_edge`, `contains`;
- cache mesh per (body, tol, angle);
- CI Linux + Windows.

### Fase 2 — Decisione kernel

- misurare il costo di implementare il CAM su truck/SolidCraft;
- oppure mantenere OCP come kernel CAM e usare SolidCraft come mesher;
- scrivere un ADR con la scelta.

---

## 10. Verdetto

- **Binding Python del kernel SolidCraft: sì, è fattibile.**
- **Non come dipendenza git esterna**: serve fork/submodule/workspace wrapper per i vendor patch.
- **API pubblica adatta**: `step_import`, `StepReading`, `Body::display_mesh_angular`,
  `Mesh.tri_face`, `Body::faces/edges`, `place_matrix`.
- **Licenza permissiva**: ok, con attribution.
- **Costo principale**: non il binding in sé, ma la scelta del B-rep unico. Se SolidCraft diventa
  il kernel, il CAM deve vivere su truck; se OCP resta il kernel CAM, SolidCraft è un mesher
  separato e va gestito il doppio import.

La strada più solida: **proof of concept di binding come mesher/import**, poi decidere se adottare
`truck` come kernel unico. Non legherei l’intero SolidCraft: solo `solidcraft-kernel` +
`solidcraft-geom`, con un’API Python piccola e stabile.


---

## 11. Stato del PoC (realizzato)

Il binding minimale è in `src/antcam_rc4/bindings/solidcraft-py/`.

- PyO3 0.30 + numpy 0.30 + maturin.
- Dipende da `solidcraft-kernel`/`solidcraft-geom` via path + `[patch.crates-io]`.
- Richiede `src/antcam_rc4/third_party/solidcraft` (v0.22.1), ignorato da git.
- Richiede la patch locale `third_party/patches/solidcraft-edge-circles.patch`
  (`edge_circles()` batch nel kernel), applicabile con
  `python tools/apply_solidcraft_patches.py`.
- Espone:
  - `StepDocument.from_path/from_bytes`;
  - `StepDocumentReader` incrementale;
  - `Body` metadata + `mesh`, `faces`, `edges`, `nearest_edge`, `contains`;
  - `Mesh` con `positions`, `normals`, `triangles`, `tri_face`, `edges`.
- Build verificata: `cargo check --release` e `maturin develop --release`.
- Smoke test: 2 passed.

Misure sul PoC, mesh a `tolerance_mm=0.03`, `angle_deg=2.0`:

| File | Facce | Edge | Vertici mesh | Triangoli |
|---|---:|---:|---:|---:|
| `bottle_opener` | 44 | 120 | 9.831 | 10.648 |
| `flange` | 35 | 96 | 8.371 | 9.250 |
| `mounting_spider` | 65 | 168 | 81.917 | 150.020 |

Il `tri_face` è popolato per triangolo; `faces()` e `edges()` restituiscono gli indici B-rep.
Il reader incrementale completa con un solo `step()` sui file di prova.

Limiti attuali:

- nessuna opzione `up`/`names`;
- decodifica UTF-8 (manca il fallback legacy di `solidcraft-io`);
- nessuna cancellazione mid-body;
- nessuna cache mesh per (body, tolerance, angle);
- nessuna wheel CI.

La decisione sul kernel unico (truck/SolidCraft vs OCP) resta aperta ed è il punto
architetturale da affrontare prima di usare il binding nel CAM.
