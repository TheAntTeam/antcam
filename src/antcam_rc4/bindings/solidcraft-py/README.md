# antcam-solidcraft

PyO3 binding del kernel Rust di SolidCraft, limitato a:

- import STEP;
- B-rep opaco (`Body`);
- mesh di display con `tri_face` (face id per triangolo);
- facce, edge, bbox, volume, nearest edge, contains;
- import incrementale via `StepReading`.

Non lega UI, documento, engine o formati diversi da STEP.

## Perché serve un checkout SolidCraft

SolidCraft applica `[patch.crates-io]` ai fork vendored di `truck` dentro il suo workspace.
Una dipendenza git esterna non eredita quei patch e non compila. Questo crate usa path
dependency + gli stessi patch, quindi richiede:

```text
src/antcam_rc4/third_party/solidcraft/
```

Pinnato a `v0.22.1` (commit `72ad6383ef7f7b6dae73cf8c81324ca60f81f9a2`).

## Bootstrap

Da `src/antcam_rc4`:

```bat
git clone --depth 1 --branch v0.22.1 https://github.com/tangency-labs/solidcraft.git third_party\solidcraft
```

Il checkout è ignorato da git: non va committato.

### Patch locale obbligatoria

Il binding usa `edge_circles()`, una funzione batch che non è presente in
SolidCraft v0.22.1. Dopo il clone applica la patch locale:

Windows cmd, da `src/antcam_rc4`:

```bat
python tools\apply_solidcraft_patches.py
```

Linux/macOS:

```bash
python3 tools/apply_solidcraft_patches.py
```

La patch è in `third_party/patches/solidcraft-edge-circles.patch`. Lo script è
idempotente: se la patch è già applicata non fa nulla.

Senza questa patch il binding non compila, perché importa
`solidcraft_kernel::edge_circles`.

Misure kernel della patch (`plate_100_holes`, 524 edge):

```text
batch edge_circles():  0.48 ms
per-edge edge_circle: 31.59 ms
speedup:              66x
```

## Build / install in sviluppo

Windows cmd, dalla cartella del binding:

```bat
set "VIRTUAL_ENV=..\..\.venv"
uvx maturin develop --release
```

Linux/macOS:

```bash
VIRTUAL_ENV=../../.venv uvx maturin develop --release
```

Alternativa: costruire la wheel e installarla a mano:

```bat
uvx maturin build --release -o dist
uv pip install --python ..\..\.venv\Scripts\python.exe --force-reinstall dist\antcam_solidcraft-0.1.0-cp313-cp313-win_amd64.whl
```

## Uso

```python
from antcam_solidcraft import StepDocument

doc = StepDocument.from_path(r"C:\parts\bracket.step")
print(doc.schema, doc.system, doc.warnings)

for body in doc.bodies:
    print(body.name, body.closed, body.face_count, body.edge_count)
    print(body.bbox_min, body.bbox_max)

    mesh = body.mesh(tolerance_mm=0.02, angle_deg=2.0)
    print(mesh.positions.shape, mesh.triangles.shape, mesh.tri_face.shape)
    print(mesh.edges)

    for face in body.faces():
        print(face.index, face.area, face.centroid, face.plane_normal, face.surface)

    for edge in body.edges():
        print(edge.index, edge.length, edge.mid, edge.curve_kind, edge.circle)

    # fast listing: skip exact circle fitting (curve_kind may be "unknown"
    # for two-point edges that could be tiny arcs)
    fast = body.edges(include_circles=False)

    print(mesh.edge_faces)          # face ids per edge
    print(mesh.face_edges(0))       # edges bounding face 0

    # one tessellation for faces + edges + adjacency (cached per tolerance)
    topo = body.topology()
    print(topo.faces[0].surface, topo.edges[0].curve_kind)
    print(topo.face_edges(0), topo.edge_faces_of(0))
```

Import incrementale:

```python
from antcam_solidcraft import StepReading

reader = StepReading.from_path(r"C:\parts\large.step")
while reader.step():
    print(reader.progress())
doc = reader.finish()
```

## Topology / feature recognition data

Oltre a mesh e polilinee, il binding espone:

- `face.surface`: dict `plane/cylinder/cone/sphere/torus` con normal/axis/radius;
- `face.normal`: normale media area-weighted, orientata verso l'esterno;
- `face.radial_dot`: per i cilindri, dot normale/radiale area-weighted
  (negativo = foro interno, positivo = cilindro esterno);
- `edge.circle`: center, axis, radius, start, end, angle per edge circolari;
- `edge.curve_kind`: `line`, `circle`, `freeform`, `unknown`;
- `body.edges(include_circles=False)`: modalità veloce per liste/UI;
- `edge_circles()` batch nel kernel: una sola scansione degli edge unici per
  riconoscere tutti i cerchi, invece di O(E²);
- `mesh.edge_faces`: facce per ogni edge;
- `mesh.face_edges(face_index)`: edge che delimitano una faccia;
- `body.topology()`: snapshot unico di faces + edges + edge_faces, con cache per
  tolleranza e `include_circles`.

Sono i dati minimi per feature recognition deterministica (fori, tasche, slot,
contorni).

## Stato

- [x] import STEP da path/bytes
- [x] body metadata
- [x] mesh con positions/normals/triangles/tri_face/edges
- [x] faces/edges/nearest_edge/contains/bbox/volume
- [x] StepReading incrementale
- [ ] names/up options
- [ ] cache mesh per (body, tol, angle)
- [ ] cancellazione mid-body
- [ ] wheel CI Windows/Linux
