"""Deterministic feature recognizer: B-rep topology -> FeatureGraph."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from antcam_rc4.features.bosses import recognize_bosses
from antcam_rc4.features.chamfers import recognize_chamfers_fillets
from antcam_rc4.features.classify import classify_face
from antcam_rc4.features.contours import recognize_contours
from antcam_rc4.features.geometry import (
    Vec3,
    axis_angle_deg,
    bbox,
    dot,
    mul,
    point_line_distance,
    sub,
    unit,
)
from antcam_rc4.features.graph import FaceGraph, FaceNode
from antcam_rc4.features.holes import recognize_holes
from antcam_rc4.features.ids import make_feature_id
from antcam_rc4.features.models import (
    FeatureGraph,
    FeatureKind,
    FeatureOptions,
    FeatureRelation,
    FeatureRelationKind,
    MachiningFeature,
)
from antcam_rc4.features.pockets import recognize_pockets


@dataclass(frozen=True, slots=True)
class FeatureRecognizer:
    """Rule-based recognizer with no learned parameters and no hidden state."""

    options: FeatureOptions = FeatureOptions()

    def recognize(
        self,
        body: Any,
        *,
        topology: Any | None = None,
        body_id: str | None = None,
    ) -> FeatureGraph:
        if body is None and topology is None:
            raise ValueError("body or topology is required")
        if topology is None:
            tolerance = self.options.tolerance_mm
            topology = body.topology(tolerance_mm=tolerance, include_circles=True)

        body_id = body_id or _body_id(body)
        bbox_min = _body_bbox(body, "bbox_min")
        bbox_max = _body_bbox(body, "bbox_max")
        graph = FaceGraph.from_topology(topology, bbox_min=bbox_min, bbox_max=bbox_max)
        top_z = self.options.top_z_mm if self.options.top_z_mm is not None else graph.top_z
        bottom_z = self.options.bottom_z_mm if self.options.bottom_z_mm is not None else graph.bottom_z

        features: list[MachiningFeature] = []
        if self.options.include_planar:
            features.extend(_recognize_planar(graph, topology, body_id, self.options, top_z, bottom_z))
        hole_features: list[MachiningFeature] = []
        if self.options.include_holes:
            hole_features = recognize_holes(
                graph,
                topology,
                body_id,
                self.options,
                top_z=top_z,
                bottom_z=bottom_z,
            )
            features.extend(hole_features)
        if self.options.include_bosses:
            features.extend(
                recognize_bosses(
                    graph,
                    topology,
                    body_id,
                    self.options,
                    top_z=top_z,
                    bottom_z=bottom_z,
                )
            )
        if self.options.include_pockets:
            features.extend(
                recognize_pockets(
                    graph,
                    topology,
                    body_id,
                    self.options,
                    top_z=top_z,
                    bottom_z=bottom_z,
                    holes=tuple(hole_features),
                )
            )
        if self.options.include_chamfers or self.options.include_fillets:
            features.extend(
                recognize_chamfers_fillets(
                    graph,
                    topology,
                    body_id,
                    self.options,
                )
            )
        if self.options.include_contours:
            features.extend(
                recognize_contours(
                    graph,
                    topology,
                    body_id,
                    self.options,
                    top_z=top_z,
                    bottom_z=bottom_z,
                )
            )

        unique = {feature.id: feature for feature in features}
        ordered = tuple(sorted(unique.values(), key=lambda feature: (feature.kind.value, feature.id)))
        relations = _relations(ordered)
        warnings: list[str] = []
        if not ordered:
            warnings.append("no features recognized")
        return FeatureGraph(
            body_id=body_id,
            features=ordered,
            relations=relations,
            warnings=tuple(warnings),
        )


def recognize_features(
    body: Any,
    *,
    options: FeatureOptions | None = None,
    topology: Any | None = None,
    body_id: str | None = None,
) -> FeatureGraph:
    return FeatureRecognizer(options or FeatureOptions()).recognize(
        body,
        topology=topology,
        body_id=body_id,
    )


def _body_id(body: Any) -> str:
    if body is None:
        return "body"
    source = getattr(body, "source_item", None)
    if source is not None:
        return f"body_{source}"
    name = getattr(body, "name", "") or "body"
    return f"body_{name}"


def _body_bbox(body: Any, attribute: str) -> Vec3 | None:
    if body is None:
        return None
    value = getattr(body, attribute, None)
    if value is None:
        return None
    return (float(value[0]), float(value[1]), float(value[2]))


def _face_points(face: FaceNode, topology: Any) -> tuple[Vec3, ...]:
    edges = {int(edge.index): edge for edge in topology.edges}
    points: list[Vec3] = []
    for edge_index in face.edges:
        edge = edges.get(edge_index)
        if edge is None:
            continue
        points.extend((float(row[0]), float(row[1]), float(row[2])) for row in edge.points)
    return tuple(points)


def _face_bbox(face: FaceNode, topology: Any) -> tuple[Vec3, Vec3]:
    points = _face_points(face, topology)
    if not points:
        return face.centroid, face.centroid
    return bbox(points)


def _recognize_planar(
    graph: FaceGraph,
    topology: Any,
    body_id: str,
    options: FeatureOptions,
    top_z: float,
    bottom_z: float,
) -> list[MachiningFeature]:
    features: list[MachiningFeature] = []
    for face in graph.faces:
        if not face.is_planar or face.area < options.min_face_area_mm2:
            continue
        classification = classify_face(face, graph, options, top_z=top_z, bottom_z=bottom_z)
        low, high = _face_bbox(face, topology)
        confidence = {
            "top": 0.98,
            "bottom": 0.96,
            "floor": 0.94,
            "ceiling": 0.84,
            "wall": 0.9,
            "inclined": 0.86,
        }.get(classification.role, 0.8)
        warnings: list[str] = []
        if classification.role == "ceiling":
            warnings.append("downward-facing planar face; check accessibility")
        features.append(
            MachiningFeature(
                id=make_feature_id(FeatureKind.FACE_PLANAR, body_id, (face.index,)),
                kind=FeatureKind.FACE_PLANAR,
                body_id=body_id,
                face_indices=(face.index,),
                edge_indices=face.edges,
                bbox_min=low,
                bbox_max=high,
                depth_mm=None,
                opening_radius_mm=None,
                axis=face.plane_normal or face.normal,
                through=None,
                area_mm2=face.area,
                confidence=confidence,
                evidence=(face.evidence(), *classification.evidence),
                warnings=tuple(warnings),
                role=classification.role,
            )
        )
    return features


def _relations(features: tuple[MachiningFeature, ...]) -> tuple[FeatureRelation, ...]:
    by_face: dict[int, list[MachiningFeature]] = {}
    for feature in features:
        if feature.kind is FeatureKind.FACE_PLANAR and len(feature.face_indices) == 1:
            by_face.setdefault(feature.face_indices[0], []).append(feature)

    relations: list[FeatureRelation] = []
    seen: set[tuple[str, str, str]] = set()

    def add(
        parent: MachiningFeature,
        child: MachiningFeature,
        kind: FeatureRelationKind,
        evidence: str,
    ) -> None:
        key = (parent.id, child.id, kind)
        if key in seen:
            return
        seen.add(key)
        relations.append(
            FeatureRelation(
                parent_id=parent.id,
                child_id=child.id,
                kind=kind,
                evidence=(evidence,),
            )
        )

    for contour in (feature for feature in features if feature.kind is FeatureKind.CONTOUR):
        for face_index in contour.face_indices:
            for planar in by_face.get(face_index, ()):
                add(planar, contour, "contains", "contour lies on planar face")

    pockets = tuple(
        feature for feature in features if feature.kind in {FeatureKind.POCKET, FeatureKind.SLOT}
    )
    contours = tuple(feature for feature in features if feature.kind is FeatureKind.CONTOUR)
    for pocket in pockets:
        floor_index = pocket.face_indices[0] if pocket.face_indices else None
        for contour in contours:
            if contour.face_indices == (floor_index,):
                add(pocket, contour, "contains", "contour bounds the pocket floor")
        for hole in (feature for feature in features if feature.kind is FeatureKind.HOLE):
            if _contains(pocket.bbox_min, pocket.bbox_max, hole.bbox_min, hole.bbox_max):
                add(pocket, hole, "contains", "hole lies inside pocket bounds")

    holes = tuple(feature for feature in features if feature.kind is FeatureKind.HOLE)
    for index, first in enumerate(holes):
        for second in holes[index + 1 :]:
            if _coaxial(first, second):
                add(first, second, "coaxial", "same vertical axis line")
    return tuple(sorted(relations, key=lambda relation: (relation.parent_id, relation.child_id, relation.kind)))


def _contains(parent_min: Vec3, parent_max: Vec3, child_min: Vec3, child_max: Vec3) -> bool:
    return all(
        parent_min[axis] - 1e-6 <= child_min[axis] and child_max[axis] <= parent_max[axis] + 1e-6
        for axis in range(3)
    )


def _line_point(feature: MachiningFeature) -> Vec3 | None:
    if feature.axis is None:
        return None
    axis = unit(feature.axis)
    if axis is None:
        return None
    center = (
        (feature.bbox_min[0] + feature.bbox_max[0]) * 0.5,
        (feature.bbox_min[1] + feature.bbox_max[1]) * 0.5,
        (feature.bbox_min[2] + feature.bbox_max[2]) * 0.5,
    )
    return sub(center, mul(axis, dot(center, axis)))


def _coaxial(first: MachiningFeature, second: MachiningFeature) -> bool:
    if first.opening_radius_mm is None or second.opening_radius_mm is None:
        return False
    if first.axis is None or second.axis is None:
        return False
    first_axis = unit(first.axis)
    second_axis = unit(second.axis)
    if first_axis is None or second_axis is None:
        return False
    if axis_angle_deg(first_axis, second_axis) > 1.0:
        return False
    first_point = _line_point(first)
    second_point = _line_point(second)
    if first_point is None or second_point is None:
        return False
    tolerance = max(first.opening_radius_mm, second.opening_radius_mm) * 0.15
    return point_line_distance(second_point, first_point, first_axis) <= tolerance
