# antcam-solidcraft — binding Python del kernel geometrico

Binding PyO3 del kernel AntCAM (`kernel/crates/kernel`, derivato da SolidCraft v0.22.1,
vedi `kernel/PROVENANCE.md`). Modulo Python: `antcam_solidcraft` (nome storico; la rinomina in
`antcam_kernel` è pianificata).

Espone:

- import STEP (path/bytes) e import incrementale (`StepDocumentReader`);
- B-rep opaco (`Body`) con metadata, bbox, volume, `contains`, `nearest_edge`;
- mesh di display con `positions`, `normals`, `triangles`, `tri_face` (face id per triangolo), edge;
- facce, edge, adiacenza faccia/edge e dati per la feature recognition.

Non lega UI, documento, engine o formati diversi da STEP.

## Build

Il crate è membro del workspace Cargo `src/antcam_rc4/kernel/` e viene compilato da `uv` tramite
maturin quando si sincronizza l'ambiente di RC4 (è una dipendenza path di `antcam-rc4`).
Serve una toolchain Rust ≥ 1.95.

Da `src/antcam_rc4`:

```bash
uv sync                                          # prima installazione
uv sync --reinstall-package antcam-solidcraft    # dopo modifiche al codice Rust
```

Ciclo rapido durante lo sviluppo del kernel (build debug ottimizzata, solo nel venv di RC4):

```bash
cd kernel/crates/py
VIRTUAL_ENV=../../../.venv uvx maturin develop --release
```

Windows cmd:

```bat
cd kernel\crates\py
set "VIRTUAL_ENV=..\..\..\.venv"
uvx maturin develop --release
```

Test Rust del kernel, da `src/antcam_rc4/kernel`:

```bash
cargo test --profile ci -p solidcraft-kernel
```

## Uso

```python
from antcam_solidcraft import StepDocument

doc = StepDocument.from_path("bracket.step")
print(doc.schema, doc.system, doc.warnings)

for body in doc.bodies:
    print(body.name, body.closed, body.face_count, body.edge_count)
    print(body.bbox_min, body.bbox_max)

    mesh = body.mesh(tolerance_mm=0.02, angle_deg=2.0)
    print(mesh.positions.shape, mesh.triangles.shape, mesh.tri_face.shape)

    for face in body.faces():
        print(face.index, face.area, face.centroid, face.plane_normal, face.surface)

    for edge in body.edges():
        print(edge.index, edge.length, edge.mid, edge.curve_kind, edge.circle)

    # listing veloce: niente fitting esatto dei cerchi
    fast = body.edges(include_circles=False)

    print(mesh.edge_faces)          # facce per edge
    print(mesh.face_edges(0))       # edge che delimitano la faccia 0

    # una tessellazione per facce + edge + adiacenza (cache per tolleranza)
    topo = body.topology()
    print(topo.faces[0].surface, topo.edges[0].curve_kind)
    print(topo.face_edges(0), topo.edge_faces_of(0))
```

Import incrementale:

```python
from antcam_solidcraft import StepDocumentReader

reader = StepDocumentReader.from_path("large.step")
while reader.step():
    print(reader.progress())
doc = reader.finish()
```

## Dati topologici per la feature recognition

- `face.surface`: dict `plane/cylinder/cone/sphere/torus` con normal/axis/radius;
- `face.normal`: normale media area-weighted, orientata verso l'esterno;
- `face.radial_dot`: per i cilindri, dot normale/radiale area-weighted
  (negativo = foro interno, positivo = cilindro esterno);
- `edge.circle`: center, axis, radius, start, end, angle per edge circolari;
- `edge.curve_kind`: `line`, `circle`, `freeform`, `unknown`;
- `edge_circles()` batch nel kernel: una sola scansione degli edge unici (O(E) invece di O(E²);
  `plate_100_holes`, 524 edge: 0,48 ms contro 31,59 ms);
- `mesh.edge_faces`, `mesh.face_edges(face_index)`;
- `body.topology()`: snapshot unico di faces + edges + edge_faces, con cache per
  tolleranza e `include_circles`.

## Stato

- [x] import STEP da path/bytes
- [x] body metadata
- [x] mesh con positions/normals/triangles/tri_face/edges
- [x] faces/edges/nearest_edge/contains/bbox/volume
- [x] StepDocumentReader incrementale
- [x] kernel in-tree, build riproducibile da checkout pulito
- [ ] names/up options
- [ ] cache mesh per (body, tol, angle)
- [ ] cancellazione mid-body
- [ ] wheel CI Windows/Linux
