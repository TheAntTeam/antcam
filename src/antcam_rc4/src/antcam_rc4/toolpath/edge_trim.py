"""Perimeter trim: the last pass, along the edges where two faces meet (report step 3).

A finishing pass that stops at a face boundary always leaves a line there: the neighbouring face was
finished by another pass, and the corner between them is nobody's surface. The object is closed by a pass
whose ball is **tangent to both faces at once**: the contact is the edge curve from the B-rep, and the tool
axis sits a radius away along the *outward* bisector of the two face normals.

That is why it comes last: any finishing pass that runs afterwards re-draws a witness line over it.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.spatial import KDTree

from antcam_rc4.geometry.step import PartBody
from antcam_rc4.simulation.contracts import MotionKind, Move

__all__ = ["TrimEdge", "convex_trim_edges", "trim_moves"]

#: How far the trim digs under the edge, so the cut is real instead of a rub.
TRIM_PENETRATION_MM = 0.03


class TrimEdge:
    """One edge to trim: its polyline, the bisector the tool axis follows, and how far along it.

    The offset is *not* the radius: along the bisector of two normals at angle ``alpha`` an offset of ``d``
    leaves a distance ``d cos(alpha/2)`` to each face, so the radius needs ``d = R / cos(alpha/2)``. With
    ``d = R`` the ball would sit closer than its radius and cut both faces (3.4 % on a 30 degree edge).
    """

    __slots__ = ("bisector", "offset_mm", "points")

    def __init__(self, points: np.ndarray, bisector: np.ndarray, offset_mm: float) -> None:
        self.points = points
        self.bisector = bisector
        self.offset_mm = offset_mm

    def __len__(self) -> int:
        return int(self.points.shape[0])


def _face_normals(body: PartBody) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """Area-weighted normal and centroid per B-rep face, from the tessellation."""
    positions = np.asarray(body.positions, dtype=np.float64)
    triangles = np.asarray(body.triangles, dtype=np.int64)
    faces = np.asarray(body.tri_face, dtype=np.int64)
    normals: dict[int, np.ndarray] = {}
    centroids: dict[int, np.ndarray] = {}
    counts: dict[int, int] = {}
    corner = positions[triangles]
    for index in range(corner.shape[0]):
        a, b, c = corner[index, 0], corner[index, 1], corner[index, 2]
        normal = np.cross(b - a, c - a)
        face = int(faces[index])
        normals[face] = normals.get(face, np.zeros(3)) + normal
        centroids[face] = centroids.get(face, np.zeros(3)) + (a + b + c) / 3.0
        counts[face] = counts.get(face, 0) + 1
    result: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for face, normal in normals.items():
        length = float(np.linalg.norm(normal))
        if length <= 1e-12:
            continue
        result[face] = (normal / length, centroids[face] / counts[face])
    return result


def _is_slanted(normal: np.ndarray) -> bool:
    """A face that is neither flat nor a wall: the ones whose perimeter needs a trim."""
    nz = float(normal[2])
    if nz <= 1e-3:
        return False
    horizontal = math.hypot(float(normal[0]), float(normal[1])) / nz
    return 0.05 < horizontal < 25.0


def convex_trim_edges(
    body: PartBody,
    *,
    sample_mm: float = 0.5,
    tolerance_mm: float = 0.3,
) -> tuple[TrimEdge, ...]:
    """Edges where a slanted face meets another one, convex, with the outward bisector of the two normals."""
    faces = _face_normals(body)
    if not faces:
        return ()
    positions = np.asarray(body.positions, dtype=np.float64)
    triangles = np.asarray(body.triangles, dtype=np.int64)
    face_of_triangle = np.asarray(body.tri_face, dtype=np.int64)
    # Query the *vertices*: a point on an edge is a vertex of both faces that share it, while the
    # centroids of those triangles can be millimetres away.
    corner_vertices = positions[triangles].reshape(-1, 3)
    face_of_vertex = np.repeat(face_of_triangle, 3)
    tree = KDTree(corner_vertices)
    edges: list[TrimEdge] = []
    for polyline in body.edges:
        points = np.asarray(polyline, dtype=np.float64)
        if points.shape[0] < 2:
            continue
        bisector: np.ndarray | None = None
        cosine_half = 1.0
        for point in points[:: max(1, int(round(sample_mm / 0.5)))]:
            distances, indices = tree.query(point, k=12)
            found: list[int] = []
            for distance, index in zip(np.atleast_1d(distances), np.atleast_1d(indices), strict=True):
                if float(distance) > tolerance_mm:
                    continue
                face = int(face_of_vertex[int(index)])
                if face not in found:
                    found.append(face)
                if len(found) == 2:
                    break
            if len(found) < 2:
                continue
            first, second = faces.get(found[0]), faces.get(found[1])
            if first is None or second is None:
                continue
            n1, n2 = first[0], second[0]
            if float(np.dot(n1, n2)) > 0.999:
                continue
            if not (_is_slanted(n1) or _is_slanted(n2)):
                continue
            candidate = n1 + n2
            length = float(np.linalg.norm(candidate))
            if length <= 1e-6:
                continue
            candidate = candidate / length
            # Convex when both faces lie behind the bisector as seen from the edge point.
            behind = (
                float(np.dot(candidate, first[1] - point)) < 0.0 and float(np.dot(candidate, second[1] - point)) < 0.0
            )
            if behind:
                bisector = candidate
                cosine_half = math.sqrt(max(0.5 * (1.0 + float(np.dot(n1, n2))), 1e-6))
                break
        if bisector is not None and len(points) >= 2:
            edges.append(TrimEdge(points=points, bisector=bisector, offset_mm=cosine_half))
    return tuple(edges)


def trim_moves(
    bodies: tuple[PartBody, ...] | list[PartBody],
    *,
    radius_mm: float,
    cut_feed_mm_min: float,
    plunge_feed_mm_min: float,
    rapid_feed_mm_min: float = 3000.0,
    clearance_z: float,
    sample_mm: float = 0.5,
    penetration_mm: float = TRIM_PENETRATION_MM,
) -> tuple[Move, ...]:
    """One pass along every convex slanted edge, with the ball tangent to both faces."""
    if radius_mm <= 0.0:
        raise ValueError("radius_mm must be positive")
    if penetration_mm < 0.0:
        raise ValueError("penetration_mm must not be negative")
    moves: list[Move] = []
    position = (0.0, 0.0, clearance_z)
    previous_end: np.ndarray | None = None
    for body in bodies:
        for edge in convex_trim_edges(body, sample_mm=sample_mm):
            points = edge.points
            if previous_end is not None:
                # Start from the nearest end of the edge, to keep the links short.
                if np.linalg.norm(points[0] - previous_end) > np.linalg.norm(points[-1] - previous_end):
                    points = points[::-1]
            offset = radius_mm / max(edge.offset_mm, 1e-6)
            tips = points + offset * edge.bisector
            tips[:, 2] -= radius_mm + penetration_mm
            first = tips[0]
            position = _rapid(moves, position, (position[0], position[1], clearance_z), rapid_feed_mm_min)
            position = _rapid(moves, position, (float(first[0]), float(first[1]), clearance_z), rapid_feed_mm_min)
            position = _rapid(
                moves, position, (float(first[0]), float(first[1]), float(first[2]) + 0.5), rapid_feed_mm_min
            )
            position = _cut(moves, position, tuple(float(value) for value in first), plunge_feed_mm_min)
            for tip in tips[1:]:
                position = _cut(moves, position, tuple(float(value) for value in tip), cut_feed_mm_min)
            previous_end = points[-1]
    if moves and position[2] < clearance_z:
        position = _rapid(moves, position, (position[0], position[1], clearance_z), rapid_feed_mm_min)
    return tuple(moves)


def _rapid(moves: list[Move], start, end, feed: float):
    if math.dist(start, end) <= 1e-9:
        return start
    moves.append(Move(MotionKind.RAPID, start, end, feed))
    return end


def _cut(moves: list[Move], start, end, feed: float):
    if math.dist(start, end) <= 1e-9:
        return start
    moves.append(Move(MotionKind.CUT, start, end, feed))
    return end
