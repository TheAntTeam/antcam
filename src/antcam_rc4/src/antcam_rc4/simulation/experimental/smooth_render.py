"""Rendering of the experimental smooth-columns representation (Shapely-based prototype).

Kept out of the product render module: the product simulation is vectorized (numpy) and this
prototype uses per-column Python objects (violates the AGENTS.md vectorized/GPU rule).
"""

from __future__ import annotations

import numpy as np

from antcam_rc4.simulation.experimental.local_smooth import SmoothColumn, SmoothMeshSnapshot
from antcam_rc4.simulation.render import Color, LineSegment, RenderMesh, base_triangles

__all__ = ["smooth_snapshot_to_mesh", "smooth_wireframe"]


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
    """Ear clipping for a simple (possibly concave) polygon; returns () when degenerate."""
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
