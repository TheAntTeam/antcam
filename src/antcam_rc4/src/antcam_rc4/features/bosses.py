"""Boss recognition: raised top face with external side walls and a base plane."""

from __future__ import annotations

import math
from typing import Any

from antcam_rc4.features.classify import (
    internal_cylinder,
    is_horizontal_plane,
    is_wall,
    surface_orientation,
)
from antcam_rc4.features.geometry import Vec3, bbox, dot, rounded, sub
from antcam_rc4.features.graph import FaceGraph, FaceNode
from antcam_rc4.features.ids import make_feature_id
from antcam_rc4.features.models import FeatureKind, FeatureOptions, MachiningFeature


def _face_points(face: FaceNode, topology: Any) -> tuple[Vec3, ...]:
    edges = {int(edge.index): edge for edge in topology.edges}
    points: list[Vec3] = []
    for edge_index in face.edges:
        edge = edges.get(edge_index)
        if edge is None:
            continue
        points.extend((float(row[0]), float(row[1]), float(row[2])) for row in edge.points)
    return tuple(points)


def _face_z_range(face: FaceNode, topology: Any) -> tuple[float, float] | None:
    points = _face_points(face, topology)
    if not points:
        return None
    return min(point[2] for point in points), max(point[2] for point in points)


def _wall_relation(top: FaceNode, wall: FaceNode, options: FeatureOptions) -> str | None:
    if not is_wall(wall, options):
        return None
    if wall.is_cylindrical:
        internal = internal_cylinder(wall)
        if internal is True:
            return "internal"
        if internal is False:
            return "external"
        return "unknown"
    if not wall.is_planar:
        return None
    if surface_orientation(wall, options) != "vertical":
        return None
    normal = wall.plane_normal or wall.normal
    if normal is None:
        return None
    direction = sub(top.centroid, wall.centroid)
    value = dot(normal, direction)
    if value < 0.0:
        return "external"
    if value > 0.0:
        return "internal"
    return "unknown"


def _boundary_faces(graph: FaceGraph, face: FaceNode) -> tuple[FaceNode, ...]:
    found: set[int] = set()
    for edge_index in face.edges:
        for other in graph.faces_of_edge(edge_index):
            if other != face.index:
                found.add(other)
    return tuple(graph.nodes[index] for index in sorted(found))


def _base_plane_at(graph: FaceGraph, z: float, tolerance: float, options: FeatureOptions) -> FaceNode | None:
    for face in graph.faces:
        if not is_horizontal_plane(face, options):
            continue
        if abs(face.centroid[2] - z) <= tolerance:
            return face
    return None


def recognize_bosses(
    graph: FaceGraph,
    topology: Any,
    body_id: str,
    options: FeatureOptions,
    *,
    top_z: float | None = None,
    bottom_z: float | None = None,
) -> list[MachiningFeature]:
    top_limit = graph.top_z if top_z is None else top_z
    bottom_limit = graph.bottom_z if bottom_z is None else bottom_z
    tolerance = max(options.through_tolerance_mm, 1e-6)
    features: list[MachiningFeature] = []
    for top in graph.faces:
        if not top.is_planar or top.area < options.min_face_area_mm2:
            continue
        if not is_horizontal_plane(top, options):
            continue
        normal = top.plane_normal or top.normal
        if normal is None or normal[2] <= 0.0:
            continue
        top_face_z = top.centroid[2]
        if top_face_z <= bottom_limit + tolerance:
            continue
        walls = _boundary_faces(graph, top)
        relations: list[tuple[FaceNode, str]] = []
        for wall in walls:
            relation = _wall_relation(top, wall, options)
            if relation is not None:
                relations.append((wall, relation))
        if not relations:
            continue
        external = tuple(wall for wall, relation in relations if relation == "external")
        internal = tuple(wall for wall, relation in relations if relation == "internal")
        # A cylindrical internal wall is a hole through the boss and is allowed.
        # A planar internal wall would mean the top is a pocket floor, not a boss.
        blocking_internal = tuple(wall for wall in internal if not wall.is_cylindrical)
        if not external or blocking_internal:
            continue
        if len(external) < 2 and not any(wall.is_cylindrical for wall in external):
            continue
        wall_ranges = [_face_z_range(wall, topology) for wall in external]
        wall_ranges = [value for value in wall_ranges if value is not None]
        if not wall_ranges:
            continue
        base_z = min(value[0] for value in wall_ranges)
        height = top_face_z - base_z
        if height <= tolerance:
            continue
        if base_z <= bottom_limit + tolerance:
            # The whole body would look like a boss; require a real step/base.
            continue
        base_face = _base_plane_at(graph, base_z, tolerance, options)
        if base_face is None or base_face.index == top.index:
            continue

        points = list(_face_points(top, topology))
        for wall in external:
            points.extend(_face_points(wall, topology))
        if not points:
            continue
        low, high = bbox(points)
        opening_radius = math.sqrt(max(top.area, 0.0) / math.pi)
        confidence = 0.92
        if len(external) < len(relations):
            confidence -= 0.08
        if base_face is not None:
            confidence += 0.02
        confidence = max(0.0, min(0.99, confidence))
        warnings: list[str] = []
        if top_face_z >= top_limit - tolerance:
            warnings.append("boss top lies on the body's top plane")
        if any(wall.is_cylindrical for wall in external):
            warnings.append("cylindrical boss walls; split faces may be merged")
        if internal:
            warnings.append(f"boss top contains {len(internal)} internal cylindrical wall(s)")
        features.append(
            MachiningFeature(
                id=make_feature_id(
                    FeatureKind.BOSS,
                    body_id,
                    (top.index, *(wall.index for wall in external)),
                    discriminator=f"{rounded(base_z)}:{rounded(height)}:{rounded(top.area)}",
                ),
                kind=FeatureKind.BOSS,
                body_id=body_id,
                face_indices=(top.index, *(wall.index for wall in external)),
                edge_indices=top.edges,
                bbox_min=low,
                bbox_max=high,
                depth_mm=height,
                opening_radius_mm=opening_radius,
                axis=(0.0, 0.0, 1.0),
                through=False,
                area_mm2=float(top.area),
                confidence=confidence,
                evidence=(
                    f"top_face={top.index}",
                    f"top_z={top_face_z:.4f}",
                    f"base_z={base_z:.4f}",
                    f"base_face={base_face.index}",
                    f"walls={','.join(str(wall.index) for wall in external)}",
                    f"height={height:.4f}",
                ),
                warnings=tuple(warnings),
                role="boss",
                entry_z_mm=top_face_z,
            )
        )
    return features
