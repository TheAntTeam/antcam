"""Closed shell around a local 2.5D column mesh."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from antcam_rc4.simulation.experimental.local_columns import LocalColumnsResult

Point3 = tuple[float, float, float]
PointKey = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class ShellFace:
    kind: str
    vertices: tuple[Point3, ...]
    source_cell: int = -1

    @property
    def area_mm2(self) -> float:
        if len(self.vertices) < 3:
            return 0.0
        # Top and bottom faces are horizontal polygons. Triangulating them with
        # a fan would create chords on clipped/concave cells.
        if all(abs(point[2] - self.vertices[0][2]) <= 1e-9 for point in self.vertices):
            from shapely.geometry import Polygon

            return float(Polygon([(x, y) for x, y, _ in self.vertices]).area)
        total = 0.0
        origin = self.vertices[0]
        for index in range(1, len(self.vertices) - 1):
            a = self.vertices[index]
            b = self.vertices[index + 1]
            ab = (a[0] - origin[0], a[1] - origin[1], a[2] - origin[2])
            ac = (b[0] - origin[0], b[1] - origin[1], b[2] - origin[2])
            cross = (
                ab[1] * ac[2] - ab[2] * ac[1],
                ab[2] * ac[0] - ab[0] * ac[2],
                ab[0] * ac[1] - ab[1] * ac[0],
            )
            total += 0.5 * (cross[0] ** 2 + cross[1] ** 2 + cross[2] ** 2) ** 0.5
        return total


@dataclass(frozen=True, slots=True)
class LocalShellResult:
    columns: LocalColumnsResult
    faces: tuple[ShellFace, ...]
    top_faces: int
    bottom_faces: int
    side_faces: int

    @property
    def top_area_mm2(self) -> float:
        return sum(face.area_mm2 for face in self.faces if face.kind == "top")

    @property
    def bottom_area_mm2(self) -> float:
        return sum(face.area_mm2 for face in self.faces if face.kind == "bottom")

    @property
    def wall_area_mm2(self) -> float:
        return sum(face.area_mm2 for face in self.faces if face.kind == "side")

    @property
    def volume_mm3(self) -> float:
        return self.columns.volume_mm3

    def edge_incidence(self) -> dict[tuple[PointKey, PointKey], int]:
        counts: dict[tuple[PointKey, PointKey], int] = {}
        for face in self.faces:
            vertices = face.vertices
            for index in range(len(vertices)):
                a = vertices[index]
                b = vertices[(index + 1) % len(vertices)]
                ka, kb = point_key(a), point_key(b)
                key = (ka, kb) if ka <= kb else (kb, ka)
                counts[key] = counts.get(key, 0) + 1
        return counts

    @property
    def closed(self) -> bool:
        # No free boundary edges. A count of 4 can occur at a non-manifold
        # corner where several local columns meet; it is not an open boundary.
        incidence = self.edge_incidence()
        return bool(incidence) and all(count % 2 == 0 for count in incidence.values())

    @property
    def manifold(self) -> bool:
        incidence = self.edge_incidence()
        return bool(incidence) and all(count == 2 for count in incidence.values())

    def to_dict(self) -> dict[str, Any]:
        return {
            "faces": len(self.faces),
            "top_faces": self.top_faces,
            "bottom_faces": self.bottom_faces,
            "side_faces": self.side_faces,
            "top_area_mm2": self.top_area_mm2,
            "bottom_area_mm2": self.bottom_area_mm2,
            "wall_area_mm2": self.wall_area_mm2,
            "volume_mm3": self.volume_mm3,
            "closed": self.closed,
            "manifold": self.manifold,
        }


def _canonical_direction(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float, float, float, float]:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    length = (dx * dx + dy * dy) ** 0.5
    if length <= 1e-12:
        return (0.0, 0.0, 0.0, 0.0, 0.0)
    ux, uy = dx / length, dy / length
    if ux < -1e-12 or (abs(ux) <= 1e-12 and uy < 0.0):
        ux, uy = -ux, -uy
    constant = ux * a[1] - uy * a[0]
    t0 = ux * a[0] + uy * a[1]
    t1 = ux * b[0] + uy * b[1]
    if t0 > t1:
        t0, t1 = t1, t0
    return (ux, uy, constant, t0, t1)


def _point_on_line(ux: float, uy: float, constant: float, t: float) -> tuple[float, float]:
    # u * t + n * d, with n = (-uy, ux)
    return (ux * t - uy * constant, uy * t + ux * constant)


@dataclass(frozen=True, slots=True)
class _Wall:
    ux: float
    uy: float
    constant: float
    t0: float
    t1: float
    z0: float
    z1: float


def point_key(point: Point3, digits: int = 5) -> PointKey:
    return (round(point[0], digits), round(point[1], digits), round(point[2], digits))


def _split_edge_vertices(
    coords: list[tuple[float, float]],
    z: float,
    points: list[Point3],
    tolerance: float = 1e-5,
) -> tuple[Point3, ...]:
    """Split a horizontal polygon edge at every nearby vertex on the same Z."""
    result: list[Point3] = []
    for index, a in enumerate(coords):
        b = coords[(index + 1) % len(coords)]
        ax, ay = a
        bx, by = b
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        ts = {0.0, 1.0}
        if length2 > 1e-18:
            for point in points:
                if abs(point[2] - z) > tolerance:
                    continue
                t = ((point[0] - ax) * dx + (point[1] - ay) * dy) / length2
                if -tolerance <= t <= 1.0 + tolerance:
                    px, py = ax + t * dx, ay + t * dy
                    if (px - point[0]) ** 2 + (py - point[1]) ** 2 <= tolerance * tolerance:
                        ts.add(min(1.0, max(0.0, t)))
        ordered = sorted(ts)
        for t in ordered[:-1]:
            result.append((ax + t * dx, ay + t * dy, z))
    return tuple(result)


def _boundary_side_faces(result: LocalColumnsResult) -> tuple[list[ShellFace], list[Point3]]:
    walls: dict[tuple[float, float, float], list[_Wall]] = {}
    for column in result.columns:
        coords = list(column.polygon.exterior.coords)[:-1]
        for index in range(len(coords)):
            nxt = (index + 1) % len(coords)
            ux, uy, constant, t0, t1 = _canonical_direction(coords[index], coords[nxt])
            if t1 - t0 <= 1e-12:
                continue
            key = (round(ux, 6), round(uy, 6), round(constant, 6))
            walls.setdefault(key, []).append(_Wall(ux, uy, constant, t0, t1, column.z0, column.z1))

    faces: list[ShellFace] = []
    vertices: list[Point3] = []
    for candidates in walls.values():
        t_values = sorted({round(wall.t0, 6) for wall in candidates} | {round(wall.t1, 6) for wall in candidates})
        for t0, t1 in zip(t_values, t_values[1:], strict=False):
            if t1 - t0 <= 1e-9:
                continue
            middle_t = (t0 + t1) * 0.5
            covering = [wall for wall in candidates if wall.t0 - 1e-9 <= middle_t <= wall.t1 + 1e-9]
            if not covering:
                continue
            z_values = sorted({round(wall.z0, 6) for wall in covering} | {round(wall.z1, 6) for wall in covering})
            for z0, z1 in zip(z_values, z_values[1:], strict=False):
                if z1 - z0 <= 1e-9:
                    continue
                middle_z = (z0 + z1) * 0.5
                count = sum(1 for wall in covering if wall.z0 - 1e-9 <= middle_z <= wall.z1 + 1e-9)
                if count % 2 == 0:
                    continue
                wall = covering[0]
                a = _point_on_line(wall.ux, wall.uy, wall.constant, t0)
                b = _point_on_line(wall.ux, wall.uy, wall.constant, t1)
                face_vertices = (
                    (a[0], a[1], z0),
                    (b[0], b[1], z0),
                    (b[0], b[1], z1),
                    (a[0], a[1], z1),
                )
                faces.append(ShellFace("side", face_vertices))
                vertices.extend(face_vertices)
    return faces, vertices


def build_local_shell(result: LocalColumnsResult) -> LocalShellResult:
    """Closed shell with exact duplicate side faces removed.

    This is the safe rendering/volume shell. The full T-junction boundary
    extraction remains a separate, harder step.
    """
    top_faces: list[ShellFace] = []
    bottom_faces: list[ShellFace] = []
    side_map: dict[tuple[Point3, ...], ShellFace] = {}
    side_counts: dict[tuple[Point3, ...], int] = {}

    for column in result.columns:
        coords = list(column.polygon.exterior.coords)[:-1]
        top_faces.append(ShellFace("top", tuple((x, y, column.z1) for x, y in coords), -1))
        bottom_faces.append(ShellFace("bottom", tuple((x, y, column.z0) for x, y in coords), -1))
        for index in range(len(coords)):
            nxt = (index + 1) % len(coords)
            a = coords[index]
            b = coords[nxt]
            vertices = (
                (a[0], a[1], column.z0),
                (b[0], b[1], column.z0),
                (b[0], b[1], column.z1),
                (a[0], a[1], column.z1),
            )
            key = tuple(sorted(point_key(point) for point in vertices))
            side_map.setdefault(key, ShellFace("side", vertices, -1))
            side_counts[key] = side_counts.get(key, 0) + 1

    side_faces = [side_map[key] for key, count in side_counts.items() if count == 1]
    faces = tuple(top_faces + bottom_faces + side_faces)
    return LocalShellResult(
        columns=result,
        faces=faces,
        top_faces=len(top_faces),
        bottom_faces=len(bottom_faces),
        side_faces=len(side_faces),
    )
