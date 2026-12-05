"""Signed distance to the **design part**, from the kernel's B-rep mesh (plan step C2).

The machining engine (`simulation/sdf3d.py`) answers "what is left of the stock". This module answers
the other half of a verification: "what should be there". With both on the same grid, a gouge is a
cell that is *inside the part* and *removed*:

    gouged = (part_distance < -tolerance) & (machining_field > 0)   # material of the part, gone
    leftover = (part_distance > +tolerance) & (machining_field < 0)  # stock the tool should have cut

`overcut_report` returns the deepest gouge with its volume and position, plus the leftover, so a test
can assert both "nothing was gouged" and "everything was machined".

Why the mesh and not the B-rep directly: the kernel already tessellates each body (`PartBody`), and a
vectorized point-to-triangle distance over the triangles of a narrow band is exact to the mesh
tolerance and fast enough to sample a whole grid in one call. No OpenCascade, no per-cell objects
(`AGENTS.md`): a KD-tree over the mesh vertices picks ~20 candidate triangles per point, then Ericson's
closest-point test decides, all in numpy.

The sign comes from the winding of the closest triangle (the kernel tessellates with outward normals),
which is exact for a closed, consistently wound mesh — `PartBody.closed` is asserted by the caller when
it matters.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from scipy.spatial import KDTree

from antcam_rc4.geometry.step import PartBody
from antcam_rc4.simulation.contracts import Point3
from antcam_rc4.simulation.sdf3d import SdfGrid

__all__ = ["OvercutReport", "PartField", "overcut_report", "part_signed_distance_on_grid"]


@dataclass(frozen=True, slots=True)
class PartField:
    """Signed distance to a closed triangle mesh, negative inside the part."""

    triangles: np.ndarray  # (M, 3, 3) float64
    normals: np.ndarray  # (M, 3) float64, outward
    vertex_tree: KDTree  # over the triangles' vertices, flat (3 per triangle)
    centroid_tree: KDTree  # over the triangle centroids
    centroid_radius_mm: float  # largest centroid-to-vertex distance

    @classmethod
    def from_body(cls, body: PartBody) -> PartField:
        if body.triangle_count == 0:
            raise ValueError(f"body {body.name!r} has no triangles")
        mesh_triangles = np.asarray(body.triangles, dtype=np.int64)
        triangles = np.asarray(body.positions, dtype=np.float64)[mesh_triangles]
        edges = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        lengths = np.linalg.norm(edges, axis=1)
        if np.any(lengths <= 1e-12):
            raise ValueError(f"body {body.name!r} has degenerate triangles")
        normals = edges / lengths[:, None]

        centroids = triangles.mean(axis=1)
        centroid_radius = float(np.linalg.norm(triangles - centroids[:, None, :], axis=2).max())
        return cls(
            triangles=triangles,
            normals=normals,
            vertex_tree=KDTree(triangles.reshape(-1, 3)),
            centroid_tree=KDTree(centroids),
            centroid_radius_mm=centroid_radius,
        )

    def sample(self, points: np.ndarray, *, chunk: int = 20_000) -> np.ndarray:
        """Signed distance at ``(N, 3)`` world points, negative inside the part.

        Chunked, because the candidate triangles of a chunk of points are
        ``chunk * candidates * 9`` float64 values: 20 k points with ~30 candidates is 40 MB.
        """
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        result = np.empty(pts.shape[0], dtype=np.float64)
        for start in range(0, pts.shape[0], int(chunk)):
            stop = min(start + int(chunk), pts.shape[0])
            block = pts[start:stop]
            candidates = self._candidates(block)
            closest, pseudo_normal = _closest_with_pseudo_normal(block, self.triangles, self.normals, candidates)
            offset = block - closest
            sign = np.where(np.einsum("ij,ij->i", offset, pseudo_normal) < 0.0, -1.0, 1.0)
            result[start:stop] = sign * np.linalg.norm(offset, axis=1)
        return result

    def _candidates(self, pts: np.ndarray) -> np.ndarray:
        """``(N, C)`` triangle indices that can hold the closest point, padded with -1.

        Exact broadphase: the nearest vertex gives an upper bound ``d`` on the true distance, so every
        triangle that could be closest has its centroid within ``d + r`` of the point, where ``r`` is
        the largest centroid-to-vertex radius of the mesh. Coarse meshes (a 10x30 face split in two
        triangles) end up testing all their triangles — which is what brute force would do, and they
        are small; fine meshes (the kernel's 48 k triangle cylinders) test a handful.
        """
        nearest_vertex, _ = self.vertex_tree.query(pts, k=1)
        radius = np.asarray(nearest_vertex, dtype=np.float64) + self.centroid_radius_mm
        neighbours = self.centroid_tree.query_ball_point(pts, radius)
        widest = max((len(found) for found in neighbours), default=1)
        candidates = np.full((pts.shape[0], max(1, widest)), -1, dtype=np.int64)
        for row, found in enumerate(neighbours):
            if found:
                candidates[row, : len(found)] = found
        return candidates


def _closest_with_pseudo_normal(
    pts: np.ndarray, triangles: np.ndarray, normals: np.ndarray, candidates: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Closest point of each point to its candidates, and the normal to take the sign from.

    The normal of the single winning triangle is not enough: when the closest point lies on an edge or
    a corner, that triangle can be the one the point is *inside* of (a point 5 mm under a box, next to
    its vertical face, would read "inside"). The robust rule is the angle-weighted pseudo-normal, here
    approximated by the sum of the normals of the candidates at the minimum distance — for a box edge
    that is the two faces meeting there, which is exactly what the sign needs.
    """
    valid = candidates >= 0
    safe = np.where(valid, candidates, 0)
    triangle_normals = normals[safe]  # (N, C, 3)
    closest = _closest_point_on_triangles(pts[:, None, :], triangles[safe])  # (N, C, 3)
    distance = np.where(valid, np.linalg.norm(pts[:, None, :] - closest, axis=2), np.inf)
    best = np.argmin(distance, axis=1)
    rows = np.arange(pts.shape[0])
    at_minimum = distance <= distance[rows, best][:, None] + 1e-6
    pseudo = np.einsum("nc,nci->ni", at_minimum.astype(np.float64), triangle_normals)
    lengths = np.linalg.norm(pseudo, axis=1)
    fallback = triangle_normals[rows, best]
    pseudo = np.where(lengths[:, None] > 1e-9, pseudo / np.maximum(lengths, 1e-12)[:, None], fallback)
    return closest[rows, best], pseudo


def _closest_point_on_triangles(p: np.ndarray, tri: np.ndarray) -> np.ndarray:
    """Vectorized closest point on a batch of triangles (Ericson, Real-Time Collision Detection 5.1.5)."""
    a = tri[..., 0, :]
    b = tri[..., 1, :]
    c = tri[..., 2, :]
    ab = b - a
    ac = c - a
    ap = p - a
    d1 = np.einsum("...i,...i->...", ab, ap)
    d2 = np.einsum("...i,...i->...", ac, ap)
    bp = p - b
    d3 = np.einsum("...i,...i->...", ab, bp)
    d4 = np.einsum("...i,...i->...", ac, bp)
    cp = p - c
    d5 = np.einsum("...i,...i->...", ab, cp)
    d6 = np.einsum("...i,...i->...", ac, cp)
    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4

    denom = va + vb + vc
    denom = np.where(np.abs(denom) < 1e-30, 1e-30, denom)
    v = vb / denom
    w = vc / denom
    result = a + ab * v[..., None] + ac * w[..., None]

    # Edge regions, applied in the same order as the reference implementation.
    region_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    t_ab = d1 / np.where(np.abs(d1 - d3) < 1e-30, 1e-30, d1 - d3)
    result = np.where(region_ab[..., None], a + ab * t_ab[..., None], result)

    region_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    t_ac = d2 / np.where(np.abs(d2 - d6) < 1e-30, 1e-30, d2 - d6)
    result = np.where(region_ac[..., None], a + ac * t_ac[..., None], result)

    region_bc = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    t_bc = (d4 - d3) / np.where(np.abs((d4 - d3) + (d5 - d6)) < 1e-30, 1e-30, (d4 - d3) + (d5 - d6))
    result = np.where(region_bc[..., None], b + (c - b) * t_bc[..., None], result)

    # Vertex regions.
    result = np.where(((d1 <= 0.0) & (d2 <= 0.0))[..., None], a, result)
    result = np.where(((d3 >= 0.0) & (d4 <= d3))[..., None], b, result)
    result = np.where(((d6 >= 0.0) & (d5 <= d6))[..., None], c, result)
    return result


def part_signed_distance_on_grid(
    part: PartField, grid: SdfGrid, *, surface_offset_mm: float | None = None
) -> np.ndarray:
    """Signed distance to the part sampled **on the machining grid**, negative inside.

    Point-triangle queries are the right tool for a handful of points, but not for a whole grid: with
    the kernel's 9 k triangle flange a per-point search costs ~3 ms and a 200 k cell grid would take
    ten minutes. On a grid the standard route is faster and more robust:

    1. rasterize the triangles into the cells they cross;
    2. close the shell with one dilation and flood fill from the outside: the cells the fill does not
       reach are inside the part (the sign is exact, no normals involved);
    3. take the Euclidean distance transform from the shell for the distance, and subtract the voxel
       the dilation added.

    Accuracy is one voxel, which is what a grid comparison can use.
    """
    from scipy import ndimage

    res = float(grid.resolution_mm)
    # Pad before closing: the machining grid only has a two-voxel margin, so the dilated shell can
    # reach its border and cut the outside region into pockets, which breaks the flood fill.
    pad = 2
    shell = np.pad(_rasterize_shell(part.triangles, grid), pad)
    closed = ndimage.binary_dilation(shell, iterations=1)
    outside = _flood_from_boundary(closed)
    # The dilation ring *outside* the shell must not count as part material: on the margin cells of
    # the machining grid it would report a gouge where the part does not even reach.
    inside = ~outside & (~closed | shell)
    # Distance to the rasterized shell: the transform counts distance to the *background*, so invert.
    # The shell is about two voxels thick (±one voxel around the real surface), hence the offset.
    distance = ndimage.distance_transform_edt(~shell, sampling=res)
    offset = 0.0 if surface_offset_mm is None else float(surface_offset_mm)
    distance = np.maximum(distance - offset, 0.0)
    field = np.where(inside, -distance, distance).astype(np.float32)
    return field[pad:-pad, pad:-pad, pad:-pad]


#: Box count per triangle above which the octree pays for itself: refining a ``L`` cell box costs up to
#: ``8 + 64 + ...`` pairs, so a triangle needs at least ``8 * L**3`` cells to gain anything. Level 2 is
#: not worth it (measured: the margin is then two cells wide and prunes almost nothing), level 4 is.
_OCTREE_LEVEL = 4
_OCTREE_MIN_CELLS = 512  # 8 * _OCTREE_LEVEL**3


def _rasterize_shell(triangles: np.ndarray, grid: SdfGrid, *, chunk_pairs: int = 100_000) -> np.ndarray:
    """Cells whose centre is within one voxel of a triangle, vectorized and chunked.

    There is no Python loop over triangles: the work per triangle is tiny compared to the interpreter
    (9 250 triangles on the flange took 8,8 s at 0,25 mm), so the per-triangle boxes become one flat
    list of (triangle, cell) pairs with ``np.repeat`` and the point-triangle distances are evaluated
    for all of them at once. The list is generated in batches of triangles, because on a part without
    the octree below it runs to tens of millions of entries.

    Those boxes are also much bigger than the surfaces inside them: the exhaustive enumeration of the
    flange is 32,9 M pairs for 0,6 M shell cells (2 % hits), because on a plate-like part the boxes of
    neighbouring faces overlap. So a triangle with a large box is found through an **octree**: boxes
    of ``_OCTREE_LEVEL`` cells are tested from their centre with a margin equal to the box
    circumradius (a superset of the hits, so no cell can be lost), the survivors are halved three
    times, and only the last level pays the exact per-cell distance. Triangles whose box is small skip
    it — it could not save anything there, and fine meshes (the 150 k triangle spider) are entirely in
    that group (measured: the octree is a 3,8x win on the flange, 1,7x on the bottle opener, 1,5x on
    the spider).

    The result is identical to the exhaustive enumeration:
    ``test_rasterized_shell_matches_brute_force``.
    """
    res = float(grid.resolution_mm)
    reach = 0.55 * res
    counts = _box_counts(triangles, grid, 1, reach)
    shell = np.zeros((grid.nx, grid.ny, grid.nz), dtype=bool)
    if counts.size == 0:
        return shell

    levels = np.full(counts.size, 1, dtype=np.int64)
    levels[counts >= _OCTREE_MIN_CELLS] = _OCTREE_LEVEL
    for level in np.unique(levels):
        group = triangles[levels == level]
        for batch, batch_counts in _batches(group, counts[levels == level], int(chunk_pairs)):
            _rasterize_batch(batch, batch_counts, grid, int(level), reach, int(chunk_pairs), shell)
    return shell


def _batches(group: np.ndarray, counts: np.ndarray, max_pairs: int) -> list[tuple[np.ndarray, np.ndarray]]:
    """Split the triangles into batches whose box lists stay under ``max_pairs`` pairs."""
    ends = np.cumsum(counts)
    batches: list[tuple[np.ndarray, np.ndarray]] = []
    start_row, start_pairs = 0, 0
    for row, end in enumerate(ends):
        if end - start_pairs > max_pairs and row > start_row:
            batches.append((group[start_row:row], counts[start_row:row]))
            start_row, start_pairs = row, ends[row - 1]
    if start_row < group.shape[0]:
        batches.append((group[start_row:], counts[start_row:]))
    return batches


def _rasterize_batch(
    triangles: np.ndarray,
    counts: np.ndarray,
    grid: SdfGrid,
    level: int,
    reach: float,
    chunk_pairs: int,
    shell: np.ndarray,
) -> None:
    """Octree refinement (``level`` > 1) or exact enumeration (``level`` == 1) of one batch."""
    res = float(grid.resolution_mm)
    origin = np.asarray(grid.min_corner, dtype=np.float64)
    if level == 1:
        # The exact level needs no margin: the boxes padded by `reach` already hold every hit.
        pair_triangle, boxes = _pairs_in_boxes(triangles, grid, 1, reach, counts=counts)
    else:
        margin = reach + _circumradius(level, res)
        pair_triangle, boxes = _pairs_in_boxes(triangles, grid, level, margin)
        while pair_triangle.size and level > 1:
            pair_triangle, boxes = _prune(pair_triangle, boxes, origin, triangles, level * res, margin)
            if pair_triangle.size == 0:
                return
            level //= 2
            boxes = _subdivide(boxes)
            pair_triangle = np.repeat(pair_triangle, 8)
            margin = reach + _circumradius(level, res)
    if pair_triangle.size == 0:
        return
    for start in range(0, pair_triangle.size, chunk_pairs):
        stop = min(start + chunk_pairs, pair_triangle.size)
        own_index = pair_triangle[start:stop]
        chunk = boxes[start:stop]
        # Neighbouring faces share cells, so most of them are found by an earlier triangle: those
        # need no distance at all.
        fresh = ~shell[chunk[:, 0], chunk[:, 1], chunk[:, 2]]
        if not np.any(fresh):
            continue
        hit = _within(own_index[fresh], chunk[fresh], origin, triangles, res, reach)
        if np.any(hit):
            cells = chunk[fresh][hit]
            shell[cells[:, 0], cells[:, 1], cells[:, 2]] = True


def _circumradius(level: int, res: float) -> float:
    """Distance from the centre of a ``level`` cell box to a corner of the box."""
    return 0.5 * np.sqrt(3.0) * level * res


def _prune(
    pair_triangle: np.ndarray,
    boxes: np.ndarray,
    origin: np.ndarray,
    triangles: np.ndarray,
    size_mm: float,
    margin: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Keep only the pairs whose box centre is within ``margin`` of its triangle."""
    hit = _within(pair_triangle, boxes, origin, triangles, size_mm, margin)
    return pair_triangle[hit], boxes[hit]


def _within(
    own_index: np.ndarray,
    boxes: np.ndarray,
    origin: np.ndarray,
    triangles: np.ndarray,
    size_mm: float,
    reach: float,
) -> np.ndarray:
    """True where the centre of the box lies within ``reach`` of its triangle."""
    centres = origin + (boxes + 0.5) * size_mm
    closest = _closest_point_on_triangles(centres[:, None, :], triangles[own_index][:, None, :, :])[:, 0, :]
    return np.linalg.norm(centres - closest, axis=1) <= reach


def _subdivide(boxes: np.ndarray) -> np.ndarray:
    """Each box of ``L`` cells into its 8 children of ``L/2`` cells, in child-lattice units."""
    offsets = np.stack(np.unravel_index(np.arange(8, dtype=np.int64), (2, 2, 2)), axis=-1)
    return (boxes[:, None, :] * 2 + offsets[None, :, :]).reshape(-1, 3)


def _box_counts(triangles: np.ndarray, grid: SdfGrid, block: int, reach: float) -> np.ndarray:
    """Number of ``block``-sized boxes in the padded bounding box of each triangle."""
    low, high = _box_range(triangles, grid, block, reach)
    return np.maximum(high - low + 1, 0).prod(axis=1)


def _box_range(triangles: np.ndarray, grid: SdfGrid, block: int, reach: float) -> tuple[np.ndarray, np.ndarray]:
    """First and last ``block``-sized box of the padded bounding box of each triangle, clipped."""
    res = float(grid.resolution_mm)
    size = block * res
    counts_per_axis = np.maximum(np.ceil(np.array([grid.nx, grid.ny, grid.nz]) / block).astype(np.int64), 1)
    origin = np.asarray(grid.min_corner, dtype=np.float64)
    low = np.maximum(np.floor((triangles.min(axis=1) - reach - origin) / size).astype(np.int64), 0)
    high = np.minimum(np.ceil((triangles.max(axis=1) + reach - origin) / size).astype(np.int64), counts_per_axis - 1)
    return low, high


def _pairs_in_boxes(
    triangles: np.ndarray, grid: SdfGrid, block: int, reach: float, *, counts: np.ndarray | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """``(triangle, box)`` pairs covering the padded bounding box of every triangle.

    ``block`` is the box size in cells (1 = plain grid cells), ``reach`` the padding in mm, and
    ``counts`` the box count per triangle when the caller already has it. Boxes are clipped to the
    grid; this is the arithmetic of a 3D bbox rasterizer, expressed in units of ``block`` cells so the
    octree levels share it.
    """
    low, high = _box_range(triangles, grid, block, reach)
    sizes = np.maximum(high - low + 1, 0)
    counts = sizes.prod(axis=1) if counts is None else counts
    keep = counts > 0
    if not np.any(keep):
        return np.zeros(0, dtype=np.int64), np.zeros((0, 3), dtype=np.int64)

    kept = np.flatnonzero(keep)
    # Local row of each pair inside the *kept* arrays; the triangles keep their original indices.
    pair_local = np.repeat(np.arange(kept.size), counts[kept])
    low, sizes, counts = low[kept], sizes[kept], counts[kept]
    sizes_of_pair = sizes[pair_local]
    plane = sizes_of_pair[:, 1] * sizes_of_pair[:, 2]
    flat = np.arange(pair_local.size, dtype=np.int64) - np.repeat(np.cumsum(counts) - counts, counts)
    box_x = flat // plane
    remainder = flat - box_x * plane
    depth = sizes_of_pair[:, 2]
    box_y = remainder // depth
    box_z = remainder - box_y * depth
    boxes = np.column_stack(
        (
            low[pair_local, 0] + box_x,
            low[pair_local, 1] + box_y,
            low[pair_local, 2] + box_z,
        )
    )
    return kept[pair_local], boxes


def _flood_from_boundary(blocked: np.ndarray) -> np.ndarray:
    """Cells connected to the outside of the grid without crossing ``blocked`` (6-connectivity)."""
    from scipy import ndimage

    free = ~blocked
    labels, count = ndimage.label(free)
    if count == 0:
        return np.zeros_like(blocked, dtype=bool)
    border = np.unique(
        np.concatenate(
            (
                labels[0, :, :].ravel(),
                labels[-1, :, :].ravel(),
                labels[:, 0, :].ravel(),
                labels[:, -1, :].ravel(),
                labels[:, :, 0].ravel(),
                labels[:, :, -1].ravel(),
            )
        )
    )
    border = border[border > 0]
    return np.isin(labels, border)


@dataclass(frozen=True, slots=True)
class OvercutReport:
    """What the tool did to the design part: gouged material, and material it should have removed."""

    max_depth_mm: float
    volume_mm3: float
    point: Point3 | None
    cells: int
    leftover_volume_mm3: float
    leftover_cells: int
    sampled_cells: int

    @property
    def gouged(self) -> bool:
        return self.cells > 0

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(
            repr(
                (
                    round(self.max_depth_mm, 6),
                    round(self.volume_mm3, 6),
                    self.cells,
                    round(self.leftover_volume_mm3, 6),
                    self.leftover_cells,
                    None if self.point is None else tuple(round(v, 6) for v in self.point),
                )
            ).encode("utf-8")
        )
        return digest.hexdigest()


def overcut_report(
    grid: SdfGrid,
    part: PartField | np.ndarray | Callable[[np.ndarray], np.ndarray],
    *,
    tolerance_mm: float = 0.0,
    chunk_cells: int = 400_000,
) -> OvercutReport:
    """Compare the machined field with the design part on the same grid.

    ``grid`` is the machined material (negative inside the remaining stock, positive where the tool
    removed it); ``part`` is the design part: an array on the same grid (what
    ``part_signed_distance_on_grid`` returns — the recommended path), a ``PartField`` or any
    ``(N, 3) -> (N,)`` sampler. ``tolerance_mm`` is a band around the design surface where neither
    gouge nor leftover is counted (mesh tessellation and the machining grid both have a voxel of
    error).

    A per-point sampler is sampled in chunks, so a fine grid does not need the whole point cloud in
    memory at once.
    """
    if isinstance(part, np.ndarray):
        field = np.asarray(part, dtype=np.float64)
        if field.shape != grid.values.shape:
            raise ValueError(f"part field shape {field.shape} does not match the grid {grid.values.shape}")
        return _compare_grids(grid, field, float(tolerance_mm))
    sample = part.sample if isinstance(part, PartField) else part
    machines = np.asarray(grid.values, dtype=np.float64)
    xx, yy, zz = np.meshgrid(grid.x, grid.y, grid.z, indexing="ij")
    points = np.column_stack((xx.ravel(), yy.ravel(), zz.ravel()))
    machine_field = machines.ravel()

    depth = np.zeros(points.shape[0], dtype=np.float32)
    leftover = np.zeros(points.shape[0], dtype=np.float32)
    for start in range(0, points.shape[0], int(chunk_cells)):
        stop = min(start + int(chunk_cells), points.shape[0])
        distance = np.asarray(sample(points[start:stop]), dtype=np.float64)
        removed = machine_field[start:stop] > 0.0
        inside = distance < -float(tolerance_mm)
        outside = distance > float(tolerance_mm)
        # Gouge: part material that is gone. Leftover: stock the tool should have taken and did not.
        depth[start:stop] = np.where(inside & removed, -distance, 0.0)
        leftover[start:stop] = np.where(outside & (machine_field[start:stop] < 0.0), distance, 0.0)

    return _report_from_masks(grid, depth, leftover)


def _compare_grids(grid: SdfGrid, part_field: np.ndarray, tolerance_mm: float) -> OvercutReport:
    machines = np.asarray(grid.values, dtype=np.float64)
    removed = machines > 0.0
    depth = np.where((part_field < -tolerance_mm) & removed, -part_field, 0.0).astype(np.float32)
    leftover = np.where((part_field > tolerance_mm) & (machines < 0.0), part_field, 0.0).astype(np.float32)
    return _report_from_masks(grid, depth, leftover)


def _report_from_masks(grid: SdfGrid, depth: np.ndarray, leftover: np.ndarray) -> OvercutReport:
    cell_volume = float(grid.resolution_mm) ** 3
    points = np.stack(np.meshgrid(grid.x, grid.y, grid.z, indexing="ij"), axis=-1).reshape(-1, 3)
    shape = depth.shape
    gouged = depth > 0.0
    cells = int(gouged.sum())
    if cells:
        worst = int(np.argmax(depth))
        point: Point3 | None = (float(points[worst, 0]), float(points[worst, 1]), float(points[worst, 2]))
    else:
        point = None
    leftover_cells = int((leftover > 0.0).sum())
    return OvercutReport(
        max_depth_mm=float(depth.max()) if cells else 0.0,
        volume_mm3=cells * cell_volume,
        point=point,
        cells=cells,
        leftover_volume_mm3=leftover_cells * cell_volume,
        leftover_cells=leftover_cells,
        sampled_cells=int(shape[0] * shape[1] * shape[2]),
    )
