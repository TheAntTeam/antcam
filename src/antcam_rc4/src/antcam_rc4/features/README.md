# features — deterministic feature recognition

Input: one `Body.topology()` snapshot.

Output: `FeatureGraph` with:

- `FACE_PLANAR`
- `CONTOUR`
- `HOLE`
- `POCKET`
- `SLOT`
- `BOSS`
- `CHAMFER`
- `FILLET`

Each feature carries face/edge indices, bounds, depth, axis, through/blind,
confidence, evidence and warnings. IDs are stable hashes of the body and face set.

## Usage

```python
from antcam_rc4.features import FeatureOptions, recognize_features

topology = body.topology(include_circles=True)
graph = recognize_features(
    body,
    topology=topology,
    options=FeatureOptions(min_hole_diameter_mm=1.0),
)

for feature in graph.by_kind("hole"):
    print(feature.id, feature.opening_radius_mm, feature.depth_mm, feature.through)
```

The recognizer is rule-based. There is no ML, no hidden state and no automatic
operation generation.

## Rules

- **HOLE**: internal cylindrical faces with any axis, grouped by axis line and
  radius. Split/seam faces are merged. `through` is true when the cylinder spans
  the body along its own axis. Vertical holes get `setup="3axis"`; other holes
  get `setup="indexed_4axis"` and a warning. Coaxial radius steps are reported as
  warnings.
- **FACE_PLANAR**: every planar face above the minimum area, with role
  `top`/`bottom`/`floor`/`ceiling`/`wall`/`inclined`.
- **CONTOUR**: outer boundary loop of horizontal planar faces. Edges are emitted
  as exact `line` / `arc` segments (center, axis, radius, angle); only freeform
  edges fall back to `polyline`. Duplicate seam edges are removed. Closed-loop
  area is computed analytically from line/arc integrals when all segments are
  exact.
- **BOSS**: raised horizontal top face with external vertical/cylindrical walls
  and a base plane below the body top. `depth_mm` is the boss height; a cylindrical
  hole through the boss is allowed.
- **CHAMFER**: narrow cone face (10°–80° half-angle) adjacent to at least two
  faces, with axial height comparable to its radius.
- **FILLET**: torus face with `minor_radius <= 0.25 * major_radius`.
- **POCKET**: horizontal floor with internal vertical walls. The floor boundary is
  traversed in order; every edge is classified `supported`, `external` or `open`.
  Contiguous unsupported runs are openings. A closed floor has no openings; an open
  pocket reports `open=True`, `open_sides`, `opening_width_mm` and
  `opening_direction`.
- **SLOT**: a pocket with at most three supporting walls, one opposing planar wall
  pair, and an elongated floor (`slot_length_mm / slot_width_mm >=
  slot_min_aspect_ratio`). It can be `closed_slot` or `open_slot`.

## Important geometric distinction

`FaceInfo.normal` is the area-weighted outward normal from the tessellated mesh.
`FaceInfo.radial_dot` is the area-weighted dot between triangle normals and the
radial direction of a cylinder:

- negative → internal cylinder (hole);
- positive → external cylinder (boss / outer wall).

This is what prevents an outer boss from being reported as a hole even when the
face is a full 360° cylinder with a near-zero average normal.

## Current limits

- Horizontal/inclined holes are recognized but marked `indexed_4axis`; they are
  not machinable in a pure 3-axis setup without a side/indexed fixture.
- Pockets/slots now distinguish closed/open and report the opening geometry;
  ambiguous partial walls still reduce confidence rather than inventing a wall.
- No freeform/3D feature recognition.
- No ML and no auto-apply.
