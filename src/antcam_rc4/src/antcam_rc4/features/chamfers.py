"""Chamfer and fillet classification from cone and torus surfaces."""

from __future__ import annotations

import math
from typing import Any

from antcam_rc4.features.geometry import (
    Vec3,
    bbox,
    dot,
    norm,
    radial_component,
    rounded,
    sub,
)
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


def _axial_range(
    points: tuple[Vec3, ...],
    origin: Vec3,
    axis: Vec3,
) -> tuple[float, float] | None:
    if not points:
        return None
    values = [dot(sub(point, origin), axis) for point in points]
    return min(values), max(values)


def recognize_chamfers_fillets(
    graph: FaceGraph,
    topology: Any,
    body_id: str,
    options: FeatureOptions,
) -> list[MachiningFeature]:
    features: list[MachiningFeature] = []
    for face in graph.faces:
        if face.surface_kind == "cone" and options.include_chamfers:
            features.extend(_recognize_cone(face, graph, topology, body_id))
        elif face.surface_kind == "torus" and options.include_fillets:
            features.extend(_recognize_torus(face, graph, topology, body_id))
    return features


def _recognize_cone(
    face: FaceNode,
    graph: FaceGraph,
    topology: Any,
    body_id: str,
) -> list[MachiningFeature]:
    if face.axis is None or face.origin is None or face.half_angle is None:
        return []
    points = _face_points(face, topology)
    if not points:
        return []
    half_angle_deg = math.degrees(abs(face.half_angle))
    if not 10.0 <= half_angle_deg <= 80.0:
        return []
    axial = _axial_range(points, face.origin, face.axis)
    if axial is None:
        return []
    height = axial[1] - axial[0]
    radial = max(
        (
            norm(radial_component(point, face.origin, face.axis))
            for point in points
        ),
        default=0.0,
    )
    if height <= 1e-6 or height > max(radial * 1.2, 2.0):
        return []
    neighbors = graph.neighbors(face.index)
    if len(neighbors) < 2:
        return []
    low, high = bbox(points)
    confidence = 0.82
    if 25.0 <= half_angle_deg <= 65.0:
        confidence += 0.04
    warnings: list[str] = []
    if half_angle_deg < 25.0 or half_angle_deg > 65.0:
        warnings.append("unusual cone angle for a chamfer")
    if height <= 1e-6:
        return []
    return [
        MachiningFeature(
            id=make_feature_id(
                FeatureKind.CHAMFER,
                body_id,
                (face.index,),
                discriminator=f"{rounded(half_angle_deg)}:{rounded(height)}",
            ),
            kind=FeatureKind.CHAMFER,
            body_id=body_id,
            face_indices=(face.index,),
            edge_indices=face.edges,
            bbox_min=low,
            bbox_max=high,
            depth_mm=height,
            opening_radius_mm=radial,
            axis=face.axis,
            through=None,
            area_mm2=face.area,
            confidence=min(0.95, confidence),
            evidence=(
                f"face={face.index}",
                f"half_angle_deg={half_angle_deg:.3f}",
                f"height={height:.4f}",
                f"neighbors={len(neighbors)}",
            ),
            warnings=tuple(warnings),
            role="chamfer",
        )
    ]


def _recognize_torus(
    face: FaceNode,
    graph: FaceGraph,
    topology: Any,
    body_id: str,
) -> list[MachiningFeature]:
    major = face.surface.get("major")
    minor = face.surface.get("minor")
    if major is None or minor is None or major <= 0.0 or minor <= 0.0:
        return []
    if minor > major * 0.25:
        return []
    points = _face_points(face, topology)
    if not points:
        return []
    low, high = bbox(points)
    confidence = 0.84
    if minor <= major * 0.15:
        confidence += 0.04
    warnings: list[str] = []
    neighbors = graph.neighbors(face.index)
    if not neighbors:
        warnings.append("torus body has no adjacent faces; fillet classification is geometric only")
    return [
        MachiningFeature(
            id=make_feature_id(
                FeatureKind.FILLET,
                body_id,
                (face.index,),
                discriminator=f"{rounded(major)}:{rounded(minor)}",
            ),
            kind=FeatureKind.FILLET,
            body_id=body_id,
            face_indices=(face.index,),
            edge_indices=face.edges,
            bbox_min=low,
            bbox_max=high,
            depth_mm=float(minor),
            opening_radius_mm=float(minor),
            axis=face.axis,
            through=None,
            area_mm2=face.area,
            confidence=min(0.95, confidence),
            evidence=(
                f"face={face.index}",
                f"major_radius={major:.4f}",
                f"minor_radius={minor:.4f}",
                f"neighbors={len(neighbors)}",
            ),
            warnings=tuple(warnings),
            role="fillet",
        )
    ]
