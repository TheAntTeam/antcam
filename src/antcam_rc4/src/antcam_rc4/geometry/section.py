"""2-D sections of a tessellated body at a given Z (plan `PLAN_STOCK_AWARE_PLANNER.md`, M1).

The planner needs to know what the part looks like *at a level* to compute the material the stock still
has around it. A section plane through the display mesh gives that as closed loops: the outer silhouette
and the holes inside it.

Conventions, so that nothing downstream has to guess:

- loops are **closed** (the first point is not repeated at the end);
- the outer silhouette is counter-clockwise, islands (holes) clockwise, and ``is_hole`` says which one a
  loop is — the sign of the shoelace area is not left to the reader;
- ``area_mm2`` is the absolute area of the loop, always positive.

The section is exact for the tessellation: a triangle that touches the plane with one vertex or one edge is
handled explicitly (the flange has flat faces at z = 0, 5 and 18, exactly the planes we ask for).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from antcam_rc4.geometry.step import PartBody, PartModel

__all__ = ["SectionLoop", "area_at", "cross_section", "silhouette"]

Point2 = tuple[float, float]

#: Two points closer than this are the same point when chaining the segments of a section. It is far
#: below the tessellation tolerance (0.01 mm) and far above the float noise of the intersection.
WELD_TOLERANCE_MM = 1e-6


@dataclass(frozen=True, slots=True)
class SectionLoop:
    """One closed loop of a section: the silhouette (CCW) or an island (CW)."""

    points: tuple[Point2, ...]
    area_mm2: float
    length_mm: float
    is_hole: bool

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        xs = [point[0] for point in self.points]
        ys = [point[1] for point in self.points]
        return (min(xs), min(ys), max(xs), max(ys))

    @property
    def signed_area_mm2(self) -> float:
        return -self.area_mm2 if self.is_hole else self.area_mm2


def _triangle_section(
    a: np.ndarray, b: np.ndarray, c: np.ndarray, z: float, tolerance: float
) -> tuple[Point2, Point2] | None:
    """The segment where one triangle meets the plane ``z``, or ``None`` when it does not cross it."""
    heights = (a[2] - z, b[2] - z, c[2] - z)
    below = [height < -tolerance for height in heights]
    on = [abs(height) <= tolerance for height in heights]
    above = [height > tolerance for height in heights]

    if all(on) or (any(below) and any(above) and sum(on) == 0):
        # Coplanar: the neighbouring triangles cut the plane along its boundary, so this one adds nothing.
        # Genuinely straddling: two edges cross the plane.
        pass
    if all(on):
        return None
    if sum(on) == 2:
        # An edge lies on the plane: that edge *is* the section (the two triangles sharing it both report
        # it; the caller de-duplicates).
        indices = [index for index, flag in enumerate(on) if flag]
        first, second = (a, b, c)[indices[0]], (a, b, c)[indices[1]]
        return ((float(first[0]), float(first[1])), (float(second[0]), float(second[1])))
    if sum(on) == 1:
        on_index = on.index(True)
        vertices = (a, b, c)
        point = vertices[on_index]
        others = [vertices[index] for index in range(3) if index != on_index]
        if abs(others[0][2] - z) <= tolerance or abs(others[1][2] - z) <= tolerance:
            return None
        if (others[0][2] - z) * (others[1][2] - z) > 0.0:
            # The other two are on the same side: the plane only touches a vertex.
            return None
        crossing = _crossing(others[0], others[1], z)
        return ((float(point[0]), float(point[1])), crossing)
    if sum(on) == 0 and (any(below) and any(above)):
        vertices = (a, b, c)
        edges = [(0, 1), (1, 2), (2, 0)]
        crossings: list[Point2] = []
        for first, second in edges:
            if (vertices[first][2] - z) * (vertices[second][2] - z) < 0.0:
                crossings.append(_crossing(vertices[first], vertices[second], z))
        if len(crossings) != 2:
            return None
        return (crossings[0], crossings[1])
    return None


def _crossing(first: np.ndarray, second: np.ndarray, z: float) -> Point2:
    """Point where the segment ``first``-``second`` crosses the plane ``z`` (the two are on opposite sides)."""
    t = (z - first[2]) / (second[2] - first[2])
    return (float(first[0] + t * (second[0] - first[0])), float(first[1] + t * (second[1] - first[1])))


def _weld_key(point: Point2, tolerance: float) -> tuple[int, int]:
    return (round(point[0] / tolerance), round(point[1] / tolerance))


def _chain(segments: list[tuple[Point2, Point2]], tolerance: float) -> list[list[Point2]]:
    """Chain segments into closed loops, welding endpoints closer than ``tolerance``."""
    welded: dict[tuple[int, int], Point2] = {}
    adjacency: dict[tuple[int, int], list[int]] = {}
    kept: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for start, end in segments:
        key_start = _weld_key(start, tolerance)
        key_end = _weld_key(end, tolerance)
        if key_start == key_end:
            continue
        welded.setdefault(key_start, start)
        welded.setdefault(key_end, end)
        kept.append((key_start, key_end))
        adjacency.setdefault(key_start, []).append(len(kept) - 1)
        adjacency.setdefault(key_end, []).append(len(kept) - 1)

    used = [False] * len(kept)
    loops: list[list[Point2]] = []
    for first_index, (start, _end) in enumerate(kept):
        if used[first_index]:
            continue
        loop: list[Point2] = [welded[start]]
        used[first_index] = True
        current = kept[first_index][1]
        closed = False
        while True:
            if current == start:
                closed = True
                break
            loop.append(welded[current])
            step = next(
                (index for index in adjacency.get(current, []) if not used[index]),
                None,
            )
            if step is None:
                break
            used[step] = True
            begin, end = kept[step]
            current = end if begin == current else begin
        if closed and len(loop) >= 3:
            loops.append(loop)
    return loops


def _signed_area(points: list[Point2]) -> float:
    total = 0.0
    for index, point in enumerate(points):
        following = points[(index + 1) % len(points)]
        total += point[0] * following[1] - following[0] * point[1]
    return 0.5 * total


def _inside(point: Point2, loop: list[Point2]) -> bool:
    """Ray casting: is ``point`` inside ``loop``?"""
    x, y = point
    inside = False
    count = len(loop)
    for index in range(count):
        x1, y1 = loop[index]
        x2, y2 = loop[(index + 1) % count]
        if (y1 > y) != (y2 > y):
            x_cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x_cross > x:
                inside = not inside
    return inside


def _drop_collinear(points: list[Point2], tolerance: float) -> list[Point2]:
    if len(points) < 4:
        return points
    kept: list[Point2] = []
    count = len(points)
    for index in range(count):
        previous = points[index - 1]
        current = points[index]
        following = points[(index + 1) % count]
        ax, ay = current[0] - previous[0], current[1] - previous[1]
        bx, by = following[0] - current[0], following[1] - current[1]
        cross = ax * by - ay * bx
        norm = math.hypot(ax, ay) * math.hypot(bx, by)
        if norm > 0.0 and abs(cross) / norm <= tolerance:
            continue
        kept.append(current)
    return kept if len(kept) >= 3 else points


def _loops_to_sections(loops: list[list[Point2]], tolerance: float) -> tuple[SectionLoop, ...]:
    """Order loops (outer first) and mark the ones nested in another loop as islands."""
    prepared = [_drop_collinear(loop, tolerance) for loop in loops]
    sections: list[SectionLoop] = []
    for index, loop in enumerate(prepared):
        signed = _signed_area(loop)
        if abs(signed) <= tolerance:
            continue
        nested = any(_inside(loop[0], other) for position, other in enumerate(prepared) if position != index)
        length = sum(math.dist(loop[position], loop[(position + 1) % len(loop)]) for position in range(len(loop)))
        points = tuple(reversed(loop)) if nested != (signed < 0.0) else tuple(loop)
        sections.append(
            SectionLoop(
                points=points,
                area_mm2=abs(signed),
                length_mm=length,
                is_hole=nested,
            )
        )
    sections.sort(key=lambda section: (section.is_hole, -section.area_mm2))
    return tuple(sections)


def cross_section(body: PartBody, z: float, *, tolerance_mm: float = WELD_TOLERANCE_MM) -> tuple[SectionLoop, ...]:
    """Closed loops where the body meets the plane ``z`` (empty when the plane misses the body)."""
    if tolerance_mm <= 0.0:
        raise ValueError("tolerance_mm must be positive")
    positions = np.asarray(body.positions, dtype=np.float64)
    triangles = np.asarray(body.triangles, dtype=np.int64)
    if triangles.size == 0:
        return ()
    low = float(positions[:, 2].min())
    high = float(positions[:, 2].max())
    if z < low - tolerance_mm or z > high + tolerance_mm:
        return ()

    vertices = positions[triangles]
    segments: list[tuple[Point2, Point2]] = []
    seen: set[tuple[tuple[int, int], ...]] = set()
    for a, b, c in vertices:
        segment = _triangle_section(a, b, c, z, tolerance_mm)
        if segment is None:
            continue
        first, second = segment
        # An edge on the plane is reported by both triangles that share it: keep it once.
        key = tuple(sorted((_weld_key(first, tolerance_mm), _weld_key(second, tolerance_mm))))
        if key in seen:
            continue
        seen.add(key)
        segments.append(segment)
    if not segments:
        return ()
    return _loops_to_sections(_chain(segments, tolerance_mm), tolerance_mm)


def silhouette(model: PartModel, z: float, *, tolerance_mm: float = WELD_TOLERANCE_MM) -> tuple[SectionLoop, ...]:
    """The section of every body of ``model`` at ``z``, concatenated in body order."""
    loops: list[SectionLoop] = []
    for body in model.bodies:
        loops.extend(cross_section(body, z, tolerance_mm=tolerance_mm))
    return tuple(loops)


def area_at(model: PartModel, z: float, *, tolerance_mm: float = WELD_TOLERANCE_MM) -> float:
    """Material area of the part at ``z``: silhouettes minus islands."""
    return float(sum(loop.signed_area_mm2 for loop in silhouette(model, z, tolerance_mm=tolerance_mm)))
