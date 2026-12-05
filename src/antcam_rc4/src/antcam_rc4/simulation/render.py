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
from antcam_rc4.simulation.local_smooth import SmoothColumn, SmoothMeshSnapshot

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


Snapshot = SmoothMeshSnapshot | HeightfieldSnapshot | SelfRendering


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


def _is_convex(points: list[tuple[float, float]]) -> bool:
    sign = 0
    count = len(points)
    for index in range(count):
        ax, ay = points[index]
        bx, by = points[(index + 1) % count]
        cx, cy = points[(index + 2) % count]
        cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
        if abs(cross) < 1e-12:
            continue
        current = 1 if cross > 0 else -1
        if sign == 0:
            sign = current
        elif current != sign:
            return False
    return True


def _fan_indices(count: int) -> tuple[tuple[int, int, int], ...]:
    return tuple((0, index, index + 1) for index in range(1, count - 1))


def _ear_clip_indices(base: list[tuple[float, float]]) -> tuple[tuple[int, int, int], ...]:
    """Ear clipping for a simple (possibly concave) polygon; returns () when degenerate.

    Inlined point-in-triangle test: machining footprints have < 10 vertices, so the O(n^3)
    Python loops are fast enough and avoid any Shapely call.
    """
    count = len(base)
    if count < 3:
        return ()
    if count == 3:
        return ((0, 1, 2),)
    area = 0.0
    for index in range(count):
        ax, ay = base[index]
        bx, by = base[(index + 1) % count]
        area += ax * by - bx * ay
    if abs(area) < 1e-12:
        return ()
    ccw = area > 0.0
    indices = list(range(count))
    result: list[tuple[int, int, int]] = []
    guard = 0
    while len(indices) > 3 and guard < count * 64:
        guard += 1
        clipped = False
        size = len(indices)
        for position in range(size):
            prev = indices[(position - 1) % size]
            curr = indices[position]
            nxt = indices[(position + 1) % size]
            ax, ay = base[prev]
            bx, by = base[curr]
            cx, cy = base[nxt]
            cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
            if (ccw and cross <= 1e-12) or (not ccw and cross >= -1e-12):
                continue
            blocked = False
            for other in indices:
                if other == prev or other == curr or other == nxt:
                    continue
                px, py = base[other]
                d1 = (px - bx) * (ay - by) - (ax - bx) * (py - by)
                d2 = (px - cx) * (by - cy) - (bx - cx) * (py - cy)
                d3 = (px - ax) * (cy - ay) - (cx - ax) * (py - ay)
                has_neg = d1 < -1e-12 or d2 < -1e-12 or d3 < -1e-12
                has_pos = d1 > 1e-12 or d2 > 1e-12 or d3 > 1e-12
                if not (has_neg and has_pos):
                    blocked = True
                    break
            if blocked:
                continue
            result.append((prev, curr, nxt))
            indices.pop(position)
            clipped = True
            break
        if not clipped:
            return ()
    if len(indices) == 3:
        result.append((indices[0], indices[1], indices[2]))
    return tuple(result)


def _add_smooth_column(
    flat_vertices: list[float],
    flat_triangles: list[int],
    column: SmoothColumn,
    *,
    sides: bool = True,
) -> None:
    """Append one column to the flat vertex/triangle buffers.

    The buffers are flat float/int lists: converting them with ``np.asarray(flat).reshape(-1, n)``
    is measurably faster than building a list of tuples and letting numpy unpack it.
    """
    top = column.top
    count = len(top)
    if count < 3:
        return
    base = [(float(x), float(y)) for x, y, _ in top]
    z0 = column.z0
    zs = [float(z) for _, _, z in top]
    if count <= 4 or _is_convex(base):
        tri_indices = _fan_indices(count)
    else:
        tri_indices = _ear_clip_indices(base)
        if not tri_indices:
            top_map = {(round(x, 7), round(y, 7)): z for x, y, z in top}
            for triangle in base_triangles(base):
                top_pts = [(x, y, top_map.get((round(x, 7), round(y, 7)), column.top_z_min)) for x, y in triangle]
                for x, y, z in top_pts:
                    flat_vertices.extend((x, y, z))
                for x, y in triangle:
                    flat_vertices.extend((x, y, z0))
                offset = len(flat_vertices) // 3 - 6
                flat_triangles.extend((offset, offset + 1, offset + 2))
                flat_triangles.extend((offset + 3, offset + 5, offset + 4))
            if sides:
                for index in range(count):
                    nxt = (index + 1) % count
                    ax, ay = base[index]
                    bx, by = base[nxt]
                    z_a = top_map.get((round(ax, 7), round(ay, 7)), column.top_z_min)
                    z_b = top_map.get((round(bx, 7), round(by, 7)), column.top_z_min)
                    offset = len(flat_vertices) // 3
                    flat_vertices.extend((ax, ay, z0, bx, by, z0, bx, by, z_b))
                    flat_triangles.extend((offset, offset + 1, offset + 2))
                    flat_vertices.extend((ax, ay, z_a))
                    flat_triangles.extend((offset, offset + 2, offset + 3))
            return
    top_offset = len(flat_vertices) // 3
    bottom_offset = top_offset + count
    for i in range(count):
        flat_vertices.extend((base[i][0], base[i][1], zs[i]))
    for i in range(count):
        flat_vertices.extend((base[i][0], base[i][1], z0))
    for i, j, k in tri_indices:
        flat_triangles.extend((top_offset + i, top_offset + j, top_offset + k))
        flat_triangles.extend((bottom_offset + k, bottom_offset + j, bottom_offset + i))
    if not sides:
        return
    for index in range(count):
        nxt = (index + 1) % count
        flat_triangles.extend((bottom_offset + index, bottom_offset + nxt, top_offset + nxt))
        flat_triangles.extend((bottom_offset + index, top_offset + nxt, top_offset + index))


def smooth_snapshot_to_mesh(
    snapshot: SmoothMeshSnapshot,
    *,
    name: str = "stock",
    color: Color = (0.56, 0.65, 0.76, 1.0),
    kind: str | None = None,
    sides: bool = True,
) -> RenderMesh:
    flat_vertices: list[float] = []
    flat_triangles: list[int] = []
    columns = snapshot.columns if kind is None else tuple(column for column in snapshot.columns if column.kind == kind)
    for column in columns:
        _add_smooth_column(flat_vertices, flat_triangles, column, sides=sides)
    # No per-vertex normals: the columns are flat-topped prisms, so the viewers fall back to
    # per-face flat normals (the original look). Averaged vertex normals showed seams between
    # columns because adjacent columns do not share vertices.
    return RenderMesh(
        name=name,
        vertices=np.asarray(flat_vertices, dtype=np.float32).reshape(-1, 3),
        triangles=np.asarray(flat_triangles, dtype=np.int32).reshape(-1, 3),
        color=color,
        face_count=len(columns),
    )


def smooth_wireframe(snapshot: SmoothMeshSnapshot) -> tuple[LineSegment, ...]:
    lines: list[LineSegment] = []
    for column in snapshot.columns:
        base = [(float(x), float(y)) for x, y in list(column.polygon.exterior.coords)[:-1]]
        top_map = {(round(x, 7), round(y, 7)): z for x, y, z in column.top}
        color = (0.20, 0.85, 0.40, 0.95) if column.kind == "stock" else (1.00, 0.45, 0.15, 0.95)
        for index in range(len(base)):
            nxt = (index + 1) % len(base)
            ax, ay = base[index]
            bx, by = base[nxt]
            az = top_map.get((round(ax, 7), round(ay, 7)), column.top_z_min)
            bz = top_map.get((round(bx, 7), round(by, 7)), column.top_z_min)
            lines.append(LineSegment((ax, ay, column.z0), (bx, by, column.z0), color))
            lines.append(LineSegment((ax, ay, az), (bx, by, bz), color))
            lines.append(LineSegment((ax, ay, column.z0), (ax, ay, az), color))
    return tuple(lines)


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


def snapshot_to_mesh(
    snapshot: Snapshot,
    *,
    name: str = "stock",
    color: Color = (0.56, 0.65, 0.76, 1.0),
) -> RenderMesh:
    """One mesh for the whole material state (stock + cut surfaces)."""
    if isinstance(snapshot, SmoothMeshSnapshot):
        return smooth_snapshot_to_mesh(snapshot, name=name, color=color)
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

    This is the expensive part of :func:`make_scene`: for ``smooth_columns`` it rebuilds the
    triangle mesh from Shapely polygons. Precompute it once per playback frame instead of on
    every slider tick.
    """
    if isinstance(snapshot, SmoothMeshSnapshot):
        stock_mesh = smooth_snapshot_to_mesh(
            snapshot,
            name="stock",
            color=(0.52, 0.67, 0.82, 1.0),
            kind="stock",
        )
        cut_mesh = smooth_snapshot_to_mesh(
            snapshot,
            name="cut",
            color=(0.95, 0.57, 0.20, 1.0),
            kind="cut",
            sides=False,
        )
        return (stock_mesh, cut_mesh)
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
    if wireframe:
        if isinstance(snapshot, SmoothMeshSnapshot):
            lines.extend(smooth_wireframe(snapshot))
        elif not isinstance(snapshot, HeightfieldSnapshot):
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
    "smooth_snapshot_to_mesh",
    "smooth_wireframe",
    "snapshot_to_mesh",
    "tool_to_mesh",
    "vertex_normals",
]
