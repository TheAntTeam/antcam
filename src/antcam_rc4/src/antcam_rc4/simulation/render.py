"""Pure simulation rendering models and snapshot converters.

No Qt, no kernel, no STEP import. Converts material snapshots into plain triangle meshes and
path lines for the OpenGL viewers:

- ``SmoothMeshSnapshot`` (``smooth_columns``, display backend) and ``HeightfieldSnapshot``
  (``heightfield``, verification backend) are converted here;
- any other snapshot can render itself through the :class:`SelfRendering` protocol
  (e.g. the experimental prism mesh).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import numpy as np
from shapely.geometry import Polygon
from shapely.ops import triangulate

from antcam_rc4.simulation.backends.heightfield import HeightfieldSnapshot
from antcam_rc4.simulation.contracts import StockBounds, ToolProfile

Point3 = tuple[float, float, float]
Color = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class LineSegment:
    start: Point3
    end: Point3
    color: Color


@dataclass(frozen=True, slots=True)
class RenderMesh:
    name: str
    vertices: np.ndarray
    triangles: np.ndarray
    color: Color
    face_count: int = 0
    normals: np.ndarray | None = None
    """Per-vertex normals (N, 3); when set they override flat face normals in the viewers."""
    colors: np.ndarray | None = None
    """Per-vertex RGB colors (N, 3); when set they override the uniform ``color``."""

    @property
    def triangle_count(self) -> int:
        return int(self.triangles.shape[0])


@runtime_checkable
class SelfRendering(Protocol):
    """A snapshot type that converts itself (used by experimental backends)."""

    @property
    def bounds(self) -> StockBounds: ...

    @property
    def element_count(self) -> int: ...

    def render_meshes(self) -> tuple[RenderMesh, ...]: ...

    def render_wireframe(self) -> tuple[LineSegment, ...]: ...


Snapshot = HeightfieldSnapshot | SelfRendering


@dataclass(frozen=True, slots=True)
class RenderScene:
    meshes: tuple[RenderMesh, ...]
    bbox_min: Point3
    bbox_max: Point3
    lines: tuple[LineSegment, ...] = field(default_factory=tuple)
    metadata: tuple[tuple[str, Any], ...] = ()
    wireframe: bool = False


def add_triangle(
    positions: list[Point3],
    triangles: list[tuple[int, int, int]],
    points: tuple[Point3, Point3, Point3],
) -> None:
    start = len(positions)
    positions.extend(points)
    triangles.append((start, start + 1, start + 2))


def vertex_normals(vertices: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Smooth per-vertex normals by accumulating adjacent face normals (area weighted)."""
    vertices = np.asarray(vertices, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.int64)
    if triangles.size == 0:
        return np.zeros((len(vertices), 3), dtype=np.float32)
    p0 = vertices[triangles[:, 0]]
    p1 = vertices[triangles[:, 1]]
    p2 = vertices[triangles[:, 2]]
    face_normals = np.cross(p1 - p0, p2 - p0)
    acc = np.zeros_like(vertices)
    np.add.at(acc, triangles[:, 0], face_normals)
    np.add.at(acc, triangles[:, 1], face_normals)
    np.add.at(acc, triangles[:, 2], face_normals)
    lengths = np.linalg.norm(acc, axis=1, keepdims=True)
    return (acc / np.maximum(lengths, 1e-12)).astype(np.float32)


def base_triangles(base: list[tuple[float, float]]) -> tuple[tuple[tuple[float, float], ...], ...]:
    """Triangulate a possibly concave prism base without fan chords."""
    if len(base) == 3:
        return (tuple(base),)
    if len(base) == 4:
        return ((base[0], base[1], base[2]), (base[0], base[2], base[3]))
    polygon = Polygon(base)
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    result: list[tuple[tuple[float, float], ...]] = []
    for triangle in triangulate(polygon):
        # triangulate() covers the convex hull; keep only triangles inside.
        overlap = polygon.intersection(triangle)
        if overlap.is_empty:
            continue
        if abs(overlap.area - triangle.area) <= max(1e-7, triangle.area * 1e-5):
            result.append(tuple((float(x), float(y)) for x, y in list(triangle.exterior.coords)[:3]))
    if not result:
        # Conservative fallback for a degenerate/self-intersecting base.
        result.append((base[0], base[1], base[2]))
    return tuple(result)


def heightfield_to_mesh(
    snapshot: HeightfieldSnapshot,
    *,
    name: str = "stock",
    color: Color = (0.52, 0.67, 0.82, 1.0),
) -> RenderMesh:
    """Closed material mesh with smooth top normals and flat walls/bottom.

    The top surface passes through the cell centres. Its vertices carry normals from the
    heightfield gradient (so curved cuts shade smoothly), while wall and bottom vertices are
    duplicated at the crease so they keep their own flat normals (sharp pocket edges).
    """
    z = snapshot.z.astype(np.float32, copy=False)
    inside = snapshot.inside
    ny, nx = z.shape
    xx, yy = np.meshgrid(snapshot.x.astype(np.float32), snapshot.y.astype(np.float32))
    top = np.stack((xx, yy, z), axis=-1).reshape(-1, 3)
    index = np.arange(ny * nx, dtype=np.int32).reshape(ny, nx)
    quad = inside[:-1, :-1] & inside[:-1, 1:] & inside[1:, :-1] & inside[1:, 1:]
    a = index[:-1, :-1][quad]
    b = index[:-1, 1:][quad]
    c = index[1:, 1:][quad]
    d = index[1:, :-1][quad]
    triangles = [np.stack((a, b, c), axis=1), np.stack((a, c, d), axis=1)]
    vertices = [top]

    # Top normals from the heightfield gradient. Steep ramps are snapped to a horizontal
    # wall normal so the one-cell pocket sides read as vertical walls (research phase A).
    res = snapshot.resolution_mm
    zp = np.pad(z, 1, mode="edge")
    dzdx = (zp[1:-1, 2:] - zp[1:-1, :-2]) / (2.0 * res)
    dzdy = (zp[2:, 1:-1] - zp[:-2, 1:-1]) / (2.0 * res)
    slope = np.hypot(dzdx, dzdy)
    steep = slope >= 1.0
    nx_ = -dzdx
    ny_ = -dzdy
    nz_ = np.where(steep, 0.0, 1.0).astype(np.float32)
    smooth_len = np.sqrt(nx_ * nx_ + ny_ * ny_ + 1.0)
    wall_len = np.maximum(slope, 1e-9)
    normal_len = np.where(steep, wall_len, smooth_len)
    top_normals = np.stack((nx_, ny_, nz_), axis=-1) / normal_len[..., None]
    top_normals = top_normals.reshape(-1, 3).astype(np.float32)
    normals = [top_normals]

    # Per-cell color: untouched stock vs cut surface, darkened by a baked ambient-occlusion
    # term (cells that sit below a neighbour, e.g. pocket floors near walls, get darker).
    top_z = np.float32(snapshot.bounds.top_z)
    stock_color = np.array((0.52, 0.67, 0.82), dtype=np.float32)
    cut_color = np.array((0.95, 0.57, 0.20), dtype=np.float32)
    is_cut = z < top_z - 1e-4
    padded = np.pad(z, 1, mode="constant", constant_values=-1e9)
    higher = np.maximum.reduce((padded[1:-1, :-2], padded[1:-1, 2:], padded[:-2, 1:-1], padded[2:, 1:-1]))
    shade = np.clip(higher - z, 0.0, None)
    ao = 1.0 - 0.7 * np.clip(shade / (2.0 * res), 0.0, 1.0)
    base = np.where(is_cut[..., None], cut_color, stock_color)
    top_colors = (base * ao[..., None]).astype(np.float32).reshape(-1, 3)
    colors = [top_colors]

    bottom_z = np.float32(snapshot.bounds.bottom_z)
    rows, cols = np.nonzero(inside)
    if rows.size and rows.min() < rows.max() and cols.min() < cols.max():
        r0, r1, c0, c1 = rows.min(), rows.max(), cols.min(), cols.max()
        # One closed boundary loop (counter-clockwise seen from +Z), corners not repeated.
        loop = np.concatenate(
            (
                index[r0, c0:c1],
                index[r0:r1, c1],
                index[r1, c1:c0:-1],
                index[r1:r0:-1, c0],
            )
        ).astype(np.int32)
        loop_count = len(loop)

        # Wall: duplicated top/bottom ring vertices with flat horizontal outward normals.
        wall_top = top[loop].copy()
        wall_bottom = wall_top.copy()
        wall_bottom[:, 2] = bottom_z
        wall_xy = wall_top[:, :2]
        center = np.array(
            (
                (snapshot.bounds.min_x + snapshot.bounds.max_x) * 0.5,
                (snapshot.bounds.min_y + snapshot.bounds.max_y) * 0.5,
            ),
            dtype=np.float32,
        )
        edges = np.roll(wall_xy, -1, axis=0) - wall_xy
        side = np.stack((edges[:, 1], -edges[:, 0]), axis=1)
        mid = (wall_xy + np.roll(wall_xy, -1, axis=0)) * 0.5
        sign = np.where(np.sum((mid - center) * side, axis=1) >= 0.0, 1.0, -1.0)
        outward = side * sign[:, None]
        segment = np.concatenate((outward, np.zeros((loop_count, 1), dtype=np.float32)), axis=1)
        lengths = np.linalg.norm(segment, axis=1, keepdims=True)
        segment = segment / np.maximum(lengths, 1e-9)
        wall_normal = (segment + np.roll(segment, 1, axis=0)) * 0.5
        wall_normal = wall_normal / np.maximum(np.linalg.norm(wall_normal, axis=1, keepdims=True), 1e-9)

        offset = len(top)
        vertices.extend((wall_top, wall_bottom))
        normals.extend((wall_normal.astype(np.float32), wall_normal.astype(np.float32)))
        wall_colors = np.tile(stock_color, (loop_count, 1))
        colors.extend((wall_colors, wall_colors))
        lower = np.arange(offset, offset + loop_count, dtype=np.int32)
        lower_bottom = np.arange(offset + loop_count, offset + 2 * loop_count, dtype=np.int32)
        upper_next = np.roll(lower, -1)
        lower_next = np.roll(lower_bottom, -1)
        triangles.append(np.stack((lower, lower_bottom, lower_next), axis=1))
        triangles.append(np.stack((lower, lower_next, upper_next), axis=1))

        # Bottom: separate fan ring with -Z normals, so the crease stays sharp.
        bottom = wall_bottom.copy()
        bottom_offset = top.shape[0] + 2 * loop_count
        vertices.append(bottom)
        normals.append(np.full_like(bottom, (0.0, 0.0, -1.0), dtype=np.float32))
        colors.append(np.tile(stock_color, (loop_count, 1)))
        fan = np.arange(bottom_offset, bottom_offset + loop_count, dtype=np.int32)
        triangles.append(np.stack((np.full(loop_count - 2, fan[0]), fan[2:], fan[1:-1]), axis=1))
    all_triangles = np.concatenate(triangles, axis=0) if triangles else np.empty((0, 3), dtype=np.int32)
    return RenderMesh(
        name=name,
        vertices=np.concatenate(vertices, axis=0).astype(np.float32, copy=False),
        triangles=all_triangles.astype(np.int32, copy=False),
        color=color,
        face_count=int(quad.sum()),
        normals=np.concatenate(normals, axis=0).astype(np.float32, copy=False),
        colors=np.concatenate(colors, axis=0).astype(np.float32, copy=False),
    )


def sdf_values_to_mesh(
    values: np.ndarray,
    min_corner: tuple[float, float, float],
    resolution_mm: float,
    bounds: StockBounds,
    *,
    name: str = "stock",
    stock_color: Color = (0.56, 0.65, 0.76, 1.0),
    cut_color: Color = (0.95, 0.62, 0.35, 1.0),
) -> RenderMesh:
    """Marching cubes on a signed distance grid (level 0), coloured stock vs cut surface."""
    from skimage import measure

    vertices, faces, _, _ = measure.marching_cubes(
        np.asarray(values, dtype=np.float32), level=0.0, spacing=(resolution_mm,) * 3, method="lewiner"
    )
    vertices = vertices.astype(np.float32)
    # `marching_cubes` puts voxel *centres* at integer coordinates, while the grid stores them at
    # min_corner + (i + 0.5) * res: without the half-voxel the whole mesh is shifted by that much.
    half = 0.5 * float(resolution_mm)
    vertices[:, 0] += float(min_corner[0]) + half
    vertices[:, 1] += float(min_corner[1]) + half
    vertices[:, 2] += float(min_corner[2]) + half
    cutoff = bounds.top_z - resolution_mm
    # RenderMesh.colors is RGB per vertex; the parameters carry an alpha for the material colour.
    stock_rgb = np.asarray(stock_color[:3], dtype=np.float32)
    cut_rgb = np.asarray(cut_color[:3], dtype=np.float32)
    colours = np.where((vertices[:, 2] < cutoff)[:, None], cut_rgb, stock_rgb)
    return RenderMesh(
        name=name,
        vertices=vertices,
        triangles=faces.astype(np.uint32),
        color=stock_color,
        face_count=int(len(faces)),
        colors=colours.astype(np.float32),
    )


def sdf_bricks_to_mesh(
    grid,
    *,
    name: str = "stock",
    stock_color: Color = (0.56, 0.65, 0.76, 1.0),
    cut_color: Color = (0.95, 0.62, 0.35, 1.0),
    cluster: int = 4,
) -> RenderMesh:
    """Marching cubes over the **bricks**, with the dense mesher's surface (plan point 3).

    `sdf_values_to_mesh` needs one float32 per cell of the whole envelope (4,9 GB on the flange at
    0,05 mm). But a triangle is only ever produced by a cell whose eight corners straddle zero, and those
    cells live in the bricks near the surface. This mesher extracts them in **clusters** of bricks (with a
    one-cell halo so a cluster sees its neighbours, exactly like the dense call), keeps only the
    triangles generated by the cluster's own cells, and offsets them to world coordinates. Same surface,
    memory proportional to the machined area.

    ``grid`` is a `BandedGrid` (or a `PyramidGrid`, whose level 0 is what gets meshed).
    """
    from scipy import ndimage

    from antcam_rc4.simulation.banded import BAND, SOLID

    if hasattr(grid, "finest"):
        grid = grid.finest
    resolution = float(grid.resolution_mm)
    block = int(grid.block)
    origin = np.asarray(grid.min_corner, dtype=np.float64)
    shape = np.array([grid.nx, grid.ny, grid.nz], dtype=np.int64)
    lattice = np.array(grid.state.shape, dtype=np.int64)

    # Candidate bricks: a band brick whose own cells straddle zero, and a solid brick the stock surface
    # passes through (inside on one side, air on the other). One brick of dilation covers the cells whose
    # eight-corner stencil reaches into a neighbour.
    straddle = np.zeros(grid.state.size, dtype=bool)
    band = np.flatnonzero(grid.state.reshape(-1) == BAND)
    if band.size:
        values = np.asarray(grid.brick_values(band), dtype=np.float32)
        straddle[band] = (values.min(axis=1) <= 0.0) & (values.max(axis=1) >= 0.0)
    solid = np.flatnonzero(grid.state.reshape(-1) == SOLID)
    if solid.size:
        coords = np.stack(np.unravel_index(solid, tuple(lattice)), axis=-1).astype(np.int64)
        start = coords * block
        stop = np.minimum(start + block, shape)
        bounds = grid.bounds
        inside_low = np.ceil(
            (np.array([bounds.min_x, bounds.min_y, bounds.bottom_z]) - origin) / resolution - 0.5
        ).astype(np.int64)
        inside_high = np.floor(
            (np.array([bounds.max_x, bounds.max_y, bounds.top_z]) - origin) / resolution - 0.5
        ).astype(np.int64)
        reaches_in = np.any(stop > inside_low, axis=1) & np.any(start <= inside_high, axis=1)
        fully_in = np.all((start >= inside_low) & (stop - 1 <= inside_high), axis=1)
        straddle[solid] = reaches_in & ~fully_in
    candidate = straddle.reshape(tuple(lattice))
    candidate = ndimage.binary_dilation(candidate, structure=np.ones((3, 3, 3), dtype=bool))
    if not candidate.any():
        return RenderMesh(
            name=name,
            vertices=np.zeros((0, 3), dtype=np.float32),
            triangles=np.zeros((0, 3), dtype=np.uint32),
            color=stock_color,
            face_count=0,
            colors=np.zeros((0, 3), dtype=np.float32),
        )

    cluster = max(1, int(cluster))
    hits = np.argwhere(candidate)
    clusters_used = np.unique(hits // cluster, axis=0)

    vertices_out: list[np.ndarray] = []
    triangles_out: list[np.ndarray] = []
    offset = 0
    for cluster_index in clusters_used:
        brick_low = np.asarray(cluster_index, dtype=np.int64) * cluster
        brick_high = np.minimum(brick_low + cluster, lattice)
        cell_low = np.maximum(brick_low * block - 1, 0)
        cell_high = np.minimum(brick_high * block + 1, shape)
        size = cell_high - cell_low
        if np.any(size < 2):
            continue
        subgrid = _brick_cluster_values(grid, brick_low, brick_high, cell_low, cell_high, size, resolution, origin)
        vertices, faces = _marching_cubes_or_empty(subgrid)
        if len(faces) == 0:
            continue
        # Keep the triangles generated by this cluster's own cells: the halo exists only so their
        # stencils are complete, and its triangles belong to the neighbouring cluster.
        centroid = vertices[faces].mean(axis=1)
        own_low = brick_low * block - cell_low
        own_high = np.minimum(brick_high * block, shape) - cell_low
        keep = np.all((centroid >= own_low - 1e-6) & (centroid < own_high - 1e-6), axis=1)
        if not np.any(keep):
            continue
        kept = vertices[faces[keep]].reshape(-1, 3)
        # `kept` is in cell units of the cluster array: cells start at `cell_low`, centres are at +0.5.
        world = kept * resolution + origin + (cell_low + 0.5) * resolution
        vertices_out.append(world.astype(np.float32))
        triangles_out.append(np.arange(kept.shape[0], dtype=np.uint32).reshape(-1, 3) + offset)
        offset += kept.shape[0]

    if not vertices_out:
        return RenderMesh(
            name=name,
            vertices=np.zeros((0, 3), dtype=np.float32),
            triangles=np.zeros((0, 3), dtype=np.uint32),
            color=stock_color,
            face_count=0,
            colors=np.zeros((0, 3), dtype=np.float32),
        )
    vertices_all = np.concatenate(vertices_out, axis=0)
    triangles_all = np.concatenate(triangles_out, axis=0)
    cutoff = grid.bounds.top_z - resolution
    stock_rgb = np.asarray(stock_color[:3], dtype=np.float32)
    cut_rgb = np.asarray(cut_color[:3], dtype=np.float32)
    colours = np.where((vertices_all[:, 2] < cutoff)[:, None], cut_rgb, stock_rgb)
    return RenderMesh(
        name=name,
        vertices=vertices_all,
        triangles=triangles_all,
        color=stock_color,
        face_count=int(len(triangles_all)),
        colors=colours.astype(np.float32),
    )


def _marching_cubes_or_empty(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Marching cubes in **cell units**, tolerating a block with no crossing at all.

    ``spacing`` is left at 1 on purpose: the caller filters triangles by *cell*, and a vertex scaled to
    millimetres cannot be compared with a cell index. A cluster of bricks can also be a pure neighbour
    of the surface (its own cells straddle nothing) and ``skimage`` then raises instead of returning an
    empty surface.
    """
    from skimage import measure

    try:
        vertices, faces, _, _ = measure.marching_cubes(values, level=0.0, method="lewiner")
    except (RuntimeError, ValueError):
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    return vertices, faces


def _brick_cluster_values(
    grid,
    brick_low: np.ndarray,
    brick_high: np.ndarray,
    cell_low: np.ndarray,
    cell_high: np.ndarray,
    size: np.ndarray,
    resolution: float,
    origin: np.ndarray,
) -> np.ndarray:
    """Dense values of one cluster of bricks (with its halo), assembled from the bricks themselves."""
    from antcam_rc4.simulation.banded import AIR, BAND, SOLID
    from antcam_rc4.simulation.sdf3d import box_sdf

    block = int(grid.block)
    subgrid = np.zeros(tuple(size), dtype=np.float32)
    world = None
    # The halo cells belong to the *neighbouring* bricks: they must be filled too, or their zeros read
    # as a surface (every cell of the block must carry its real value).
    expanded_low = np.maximum(cell_low // block, 0)
    expanded_high = np.minimum(-(-cell_high // block), np.array(grid.state.shape, dtype=np.int64))
    for brick_z in range(int(expanded_low[2]), int(expanded_high[2])):
        for brick_y in range(int(expanded_low[1]), int(expanded_high[1])):
            for brick_x in range(int(expanded_low[0]), int(expanded_high[0])):
                state = int(grid.state[brick_x, brick_y, brick_z])
                start = np.array([brick_x, brick_y, brick_z]) * block
                stop = np.minimum(start + block, [grid.nx, grid.ny, grid.nz])
                low = np.maximum(start, cell_low)
                high_ = np.minimum(stop, cell_high)
                if np.any(high_ <= low):
                    continue
                # Slices of the cluster array: brick cells start at `low` and end at `high_`, and the
                # array's index 0 is cell `cell_low`.
                target = tuple(slice(int(a - c), int(b - c)) for a, b, c in zip(low, high_, cell_low, strict=True))
                if state == BAND:
                    flat = int(np.ravel_multi_index((brick_x, brick_y, brick_z), tuple(grid.state.shape)))
                    values = np.asarray(grid.brick_values(np.array([flat]))[0], dtype=np.float32).reshape(
                        (block, block, block)
                    )
                    local = tuple(slice(int(a - c), int(b - c)) for a, b, c in zip(low, high_, start, strict=True))
                    subgrid[target] = values[local]
                elif state == AIR:
                    subgrid[target] = grid.band_mm
                elif state == SOLID:
                    if world is None:
                        axes = [
                            origin[axis] + (np.arange(cell_low[axis], cell_high[axis]) + 0.5) * resolution
                            for axis in range(3)
                        ]
                        world = np.meshgrid(*axes, indexing="ij")
                    subgrid[target] = box_sdf(world[0][target], world[1][target], world[2][target], grid.bounds).astype(
                        np.float32
                    )
    return subgrid


def snapshot_to_mesh(
    snapshot: Snapshot,
    *,
    name: str = "stock",
    color: Color = (0.56, 0.65, 0.76, 1.0),
) -> RenderMesh:
    """One mesh for the whole material state (stock + cut surfaces)."""
    if isinstance(snapshot, HeightfieldSnapshot):
        return heightfield_to_mesh(snapshot, name=name, color=color)
    meshes = snapshot.render_meshes()
    if len(meshes) == 1:
        return meshes[0]
    vertices: list[np.ndarray] = []
    triangles: list[np.ndarray] = []
    offset = 0
    for mesh in meshes:
        vertices.append(mesh.vertices)
        triangles.append(mesh.triangles + offset)
        offset += len(mesh.vertices)
    return RenderMesh(
        name=name,
        vertices=np.concatenate(vertices, axis=0),
        triangles=np.concatenate(triangles, axis=0),
        color=color,
        face_count=sum(mesh.face_count for mesh in meshes),
    )


def tool_to_mesh(
    tool: ToolProfile,
    tip: Point3,
    *,
    length_mm: float = 20.0,
    segments: int = 32,
    profile_steps: int = 24,
    name: str = "tool",
    color: Color = (0.78, 0.80, 0.84, 1.0),
) -> RenderMesh:
    """Revolve the tool bottom profile into a display mesh.

    Flat, ball, bull, V-bit and drill share the same generator; the profile is
    queried through ``ToolProfile.bottom_z``.
    """
    radius = tool.radius_mm
    cx, cy, tip_z = tip
    radial = np.linspace(0.0, radius, profile_steps + 1, dtype=np.float64)
    profile_z = np.asarray(tool.bottom_z(tip_z, radial, np.zeros_like(radial)), dtype=np.float64)
    profile_z[~np.isfinite(profile_z)] = tip_z
    top_z = max(tip_z + length_mm, float(profile_z.max()) + 2.0)
    positions: list[Point3] = []
    triangles: list[tuple[int, int, int]] = []

    def ring(r: float, z: float) -> list[int]:
        indices: list[int] = []
        for index in range(segments):
            angle = 2.0 * np.pi * index / segments
            indices.append(len(positions))
            positions.append((cx + r * float(np.cos(angle)), cy + r * float(np.sin(angle)), z))
        return indices

    bottom_center = len(positions)
    positions.append((cx, cy, tip_z))
    rings: list[list[int]] = []
    for r, z in zip(radial[1:], profile_z[1:], strict=True):
        rings.append(ring(float(r), float(z)))
    if rings:
        first = rings[0]
        for index in range(segments):
            nxt = (index + 1) % segments
            triangles.append((bottom_center, first[nxt], first[index]))
        for lower, upper in zip(rings, rings[1:], strict=False):
            for index in range(segments):
                nxt = (index + 1) % segments
                triangles.append((lower[index], lower[nxt], upper[nxt]))
                triangles.append((lower[index], upper[nxt], upper[index]))
    top_ring = ring(radius, top_z)
    if rings:
        lower = rings[-1]
        for index in range(segments):
            nxt = (index + 1) % segments
            triangles.append((lower[index], lower[nxt], top_ring[nxt]))
            triangles.append((lower[index], top_ring[nxt], top_ring[index]))
    top_center = len(positions)
    positions.append((cx, cy, top_z))
    for index in range(segments):
        nxt = (index + 1) % segments
        triangles.append((top_center, top_ring[index], top_ring[nxt]))
    return RenderMesh(
        name=name,
        vertices=np.asarray(positions, dtype=np.float32),
        triangles=np.asarray(triangles, dtype=np.int32),
        color=color,
        face_count=segments * (len(rings) * 2 + 2),
    )


def material_meshes(snapshot: Snapshot) -> tuple[RenderMesh, ...]:
    """The material meshes of a snapshot, independent of tool/path/wireframe.

    Precompute it once per playback frame instead of on every slider tick. The product snapshot
    is a ``HeightfieldSnapshot`` (vectorized); experimental snapshots provide ``render_meshes()``.
    """
    if isinstance(snapshot, HeightfieldSnapshot):
        return (heightfield_to_mesh(snapshot),)
    return snapshot.render_meshes()


def make_scene(
    snapshot: Snapshot,
    tool: ToolProfile,
    tip: Point3,
    *,
    tool_length_mm: float = 20.0,
    path_segments: tuple[tuple[Point3, Point3], ...] = (),
    wireframe: bool = False,
    precomputed_meshes: tuple[RenderMesh, ...] | None = None,
) -> RenderScene:
    meshes = precomputed_meshes if precomputed_meshes is not None else material_meshes(snapshot)
    tool_mesh = tool_to_mesh(tool, tip, length_mm=tool_length_mm)
    bounds = snapshot.bounds
    lines = list(LineSegment(start, end, (0.96, 0.62, 0.20, 0.9)) for start, end in path_segments)
    if wireframe and not isinstance(snapshot, HeightfieldSnapshot):
        lines.extend(snapshot.render_wireframe())
    return RenderScene(
        meshes=meshes + (tool_mesh,),
        bbox_min=(bounds.min_x, bounds.min_y, min(bounds.bottom_z, tip[2])),
        bbox_max=(bounds.max_x, bounds.max_y, max(bounds.top_z, tip[2] + tool_length_mm)),
        lines=tuple(lines),
        metadata=(("elements", _element_count(snapshot)),),
        wireframe=wireframe,
    )


def _element_count(snapshot: Snapshot) -> int:
    if isinstance(snapshot, HeightfieldSnapshot):
        return int(snapshot.inside.sum())
    return int(snapshot.element_count)


__all__ = [
    "Color",
    "LineSegment",
    "Point3",
    "RenderMesh",
    "RenderScene",
    "SelfRendering",
    "Snapshot",
    "add_triangle",
    "base_triangles",
    "heightfield_to_mesh",
    "make_scene",
    "material_meshes",
    "snapshot_to_mesh",
    "tool_to_mesh",
    "vertex_normals",
]
