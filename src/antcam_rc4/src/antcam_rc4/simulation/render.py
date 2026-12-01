"""Pure simulation rendering models and snapshot converters.

This module has no OCP dependency and no STEP import. It converts a
``PrismMeshSnapshot`` into plain triangle meshes and path lines for a standalone
OpenGL viewer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from shapely.geometry import Polygon
from shapely.ops import triangulate

from antcam_rc4.simulation.contracts import ToolProfile
from antcam_rc4.simulation.local_smooth import SmoothColumn, SmoothMeshSnapshot
from antcam_rc4.simulation.mesh import Prism, PrismKind, PrismMeshSnapshot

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

    @property
    def triangle_count(self) -> int:
        return int(self.triangles.shape[0])


@dataclass(frozen=True, slots=True)
class RenderScene:
    meshes: tuple[RenderMesh, ...]
    bbox_min: Point3
    bbox_max: Point3
    lines: tuple[LineSegment, ...] = field(default_factory=tuple)
    metadata: tuple[tuple[str, Any], ...] = ()
    wireframe: bool = False


def _add_triangle(
    positions: list[Point3],
    triangles: list[tuple[int, int, int]],
    points: tuple[Point3, Point3, Point3],
) -> None:
    start = len(positions)
    positions.extend(points)
    triangles.append((start, start + 1, start + 2))


def _base_triangles(base: list[tuple[float, float]]) -> tuple[tuple[tuple[float, float], ...], ...]:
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


def _add_prism(
    positions: list[Point3],
    triangles: list[tuple[int, int, int]],
    prism: Prism,
) -> None:
    base = [(float(x), float(y)) for x, y in prism.base]
    if len(base) < 3:
        return
    for triangle in _base_triangles(base):
        top = [(x, y, prism.z1) for x, y in triangle]
        bottom = [(x, y, prism.z0) for x, y in triangle]
        _add_triangle(positions, triangles, (top[0], top[1], top[2]))
        _add_triangle(positions, triangles, (bottom[0], bottom[2], bottom[1]))
    for index in range(len(base)):
        nxt = (index + 1) % len(base)
        a0 = (base[index][0], base[index][1], prism.z0)
        b0 = (base[nxt][0], base[nxt][1], prism.z0)
        b1 = (base[nxt][0], base[nxt][1], prism.z1)
        a1 = (base[index][0], base[index][1], prism.z1)
        _add_triangle(positions, triangles, (a0, b0, b1))
        _add_triangle(positions, triangles, (a0, b1, a1))




def _add_smooth_column(
    positions: list[Point3],
    triangles: list[tuple[int, int, int]],
    column: SmoothColumn,
    *,
    sides: bool = True,
) -> None:
    base = [(float(x), float(y)) for x, y in list(column.polygon.exterior.coords)[:-1]]
    if len(base) < 3:
        return
    top_map = {(round(x, 7), round(y, 7)): z for x, y, z in column.top}
    for triangle in _base_triangles(base):
        top = [
            (x, y, top_map.get((round(x, 7), round(y, 7)), column.top_z_min))
            for x, y in triangle
        ]
        bottom = [(x, y, column.z0) for x, y in triangle]
        _add_triangle(positions, triangles, (top[0], top[1], top[2]))
        _add_triangle(positions, triangles, (bottom[0], bottom[2], bottom[1]))
    if not sides:
        return
    for index in range(len(base)):
        nxt = (index + 1) % len(base)
        ax, ay = base[index]
        bx, by = base[nxt]
        a0 = (ax, ay, column.z0)
        b0 = (bx, by, column.z0)
        b1 = (bx, by, top_map.get((round(bx, 7), round(by, 7)), column.top_z_min))
        a1 = (ax, ay, top_map.get((round(ax, 7), round(ay, 7)), column.top_z_min))
        _add_triangle(positions, triangles, (a0, b0, b1))
        _add_triangle(positions, triangles, (a0, b1, a1))


def smooth_snapshot_to_mesh(
    snapshot: SmoothMeshSnapshot,
    *,
    name: str = "stock",
    color: Color = (0.56, 0.65, 0.76, 1.0),
    kind: str | None = None,
    sides: bool = True,
) -> RenderMesh:
    positions: list[Point3] = []
    triangles: list[tuple[int, int, int]] = []
    columns = snapshot.columns if kind is None else tuple(column for column in snapshot.columns if column.kind == kind)
    for column in columns:
        _add_smooth_column(positions, triangles, column, sides=sides)
    return RenderMesh(
        name=name,
        vertices=np.asarray(positions, dtype=np.float32),
        triangles=np.asarray(triangles, dtype=np.int32),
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


def snapshot_to_mesh(
    snapshot: PrismMeshSnapshot,
    *,
    name: str = "stock",
    color: Color = (0.56, 0.65, 0.76, 1.0),
) -> RenderMesh:
    if isinstance(snapshot, SmoothMeshSnapshot):
        return smooth_snapshot_to_mesh(snapshot, name=name, color=color)
    positions: list[Point3] = []
    triangles: list[tuple[int, int, int]] = []
    for layer in snapshot.layers:
        for prism in layer.prisms:
            _add_prism(positions, triangles, prism)
    return RenderMesh(
        name=name,
        vertices=np.asarray(positions, dtype=np.float32),
        triangles=np.asarray(triangles, dtype=np.int32),
        color=color,
        face_count=sum(len(layer.prisms) for layer in snapshot.layers),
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


def prism_wireframe(snapshot: PrismMeshSnapshot) -> tuple[LineSegment, ...]:
    """Every prism edge, colored by cell kind, for geometry inspection."""
    colors = {
        PrismKind.QUAD: (0.20, 0.85, 0.40, 0.95),
        PrismKind.TRI: (1.00, 0.45, 0.15, 0.95),
        PrismKind.POLY: (0.20, 0.55, 1.00, 0.95),
    }
    lines: list[LineSegment] = []
    for layer in snapshot.layers:
        for prism in layer.prisms:
            base = [(float(x), float(y)) for x, y in prism.base]
            if len(base) < 3:
                continue
            color = colors.get(prism.kind, (1.0, 1.0, 1.0, 0.9))
            for index in range(len(base)):
                nxt = (index + 1) % len(base)
                ax, ay = base[index]
                bx, by = base[nxt]
                lines.append(LineSegment((ax, ay, prism.z0), (bx, by, prism.z0), color))
                lines.append(LineSegment((ax, ay, prism.z1), (bx, by, prism.z1), color))
                lines.append(LineSegment((ax, ay, prism.z0), (ax, ay, prism.z1), color))
    return tuple(lines)


def make_scene(
    snapshot: PrismMeshSnapshot,
    tool: ToolProfile,
    tip: Point3,
    *,
    tool_length_mm: float = 20.0,
    path_segments: tuple[tuple[Point3, Point3], ...] = (),
    wireframe: bool = False,
) -> RenderScene:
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
        meshes = (stock_mesh, cut_mesh)
    else:
        meshes = (snapshot_to_mesh(snapshot),)
    tool_mesh = tool_to_mesh(tool, tip, length_mm=tool_length_mm)
    bounds = snapshot.bounds
    lines = list(
        LineSegment(start, end, (0.96, 0.62, 0.20, 0.9))
        for start, end in path_segments
    )
    if wireframe:
        if isinstance(snapshot, SmoothMeshSnapshot):
            lines.extend(smooth_wireframe(snapshot))
        else:
            lines.extend(prism_wireframe(snapshot))
    return RenderScene(
        meshes=meshes + (tool_mesh,),
        bbox_min=(bounds.min_x, bounds.min_y, min(bounds.bottom_z, tip[2])),
        bbox_max=(bounds.max_x, bounds.max_y, max(bounds.top_z, tip[2] + tool_length_mm)),
        lines=tuple(lines),
        metadata=(("elements", snapshot.element_count),),
        wireframe=wireframe,
    )


__all__ = [
    "Color",
    "LineSegment",
    "Point3",
    "RenderMesh",
    "RenderScene",
    "make_scene",
    "prism_wireframe",
    "smooth_snapshot_to_mesh",
    "smooth_wireframe",
    "snapshot_to_mesh",
    "tool_to_mesh",
]
