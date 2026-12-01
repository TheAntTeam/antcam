"""Hole recognition from internal cylindrical faces, any orientation."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, replace
from typing import Any

from antcam_rc4.features.classify import internal_cylinder
from antcam_rc4.features.geometry import (
    Vec3,
    add,
    axis_angle_deg,
    canonical_axis,
    dot,
    is_axis_vertical,
    mul,
    point_line_distance,
    rounded,
    sub,
    unit,
)
from antcam_rc4.features.graph import FaceGraph, FaceNode
from antcam_rc4.features.ids import make_feature_id
from antcam_rc4.features.models import FeatureKind, FeatureOptions, MachiningFeature


@dataclass(frozen=True, slots=True)
class _HoleGroup:
    key: tuple[float, ...]
    axis: Vec3
    line_point: Vec3
    radius: float
    faces: tuple[FaceNode, ...]


def _line_point(origin: Vec3, axis: Vec3) -> Vec3:
    """Closest point of the axis line to the world origin."""
    return sub(origin, mul(axis, dot(origin, axis)))


def _group_key(node: FaceNode, tolerance_mm: float) -> tuple[float, ...] | None:
    if not node.is_cylindrical or node.axis is None or node.origin is None or node.radius is None:
        return None
    if node.radius <= 0.0:
        return None
    axis = unit(node.axis)
    if axis is None:
        return None
    axis = canonical_axis(axis)
    anchor = _line_point(node.origin, axis)
    step = max(tolerance_mm, 1e-9)
    return (
        round(axis[0] / step),
        round(axis[1] / step),
        round(axis[2] / step),
        round(anchor[0] / step),
        round(anchor[1] / step),
        round(anchor[2] / step),
        round(node.radius / step),
    )


def _edge_circle_key(edge: Any) -> tuple[float, ...] | None:
    circle = getattr(edge, "circle", None)
    if not circle:
        return None
    center = circle["center"]
    axis = circle["axis"]
    start = circle["start"]
    end = circle["end"]
    return (
        rounded(center["x"]),
        rounded(center["y"]),
        rounded(center["z"]),
        rounded(circle["radius"]),
        rounded(axis["x"]),
        rounded(axis["y"]),
        rounded(axis["z"]),
        rounded(start["x"]),
        rounded(start["y"]),
        rounded(start["z"]),
        rounded(end["x"]),
        rounded(end["y"]),
        rounded(end["z"]),
    )


def _coverage(
    edge_indices: tuple[int, ...],
    topology: Any,
    axis: Vec3,
    line_point: Vec3,
    axial_level: float,
    tolerance_mm: float,
) -> float:
    edges = {int(edge.index): edge for edge in topology.edges}
    keys: set[tuple[float, ...]] = set()
    total = 0.0
    for edge_index in edge_indices:
        edge = edges.get(edge_index)
        if edge is None or edge.circle is None:
            continue
        circle = edge.circle
        center = (
            float(circle["center"]["x"]),
            float(circle["center"]["y"]),
            float(circle["center"]["z"]),
        )
        level = dot(sub(center, line_point), axis)
        if abs(level - axial_level) > tolerance_mm:
            continue
        key = _edge_circle_key(edge)
        if key is None or key in keys:
            continue
        keys.add(key)
        total += float(circle["angle"])
    return total


def _edge_axis_range(
    edge_indices: tuple[int, ...],
    topology: Any,
    axis: Vec3,
    line_point: Vec3,
) -> tuple[float, float] | None:
    edges = {int(edge.index): edge for edge in topology.edges}
    values: list[float] = []
    for edge_index in edge_indices:
        edge = edges.get(edge_index)
        if edge is None:
            continue
        for row in edge.points:
            point = (float(row[0]), float(row[1]), float(row[2]))
            values.append(dot(sub(point, line_point), axis))
    if not values:
        return None
    return min(values), max(values)


def _body_axis_range(graph: FaceGraph, axis: Vec3) -> tuple[float, float]:
    low, high = graph.bbox_min, graph.bbox_max
    corners = [
        (x, y, z)
        for x in (low[0], high[0])
        for y in (low[1], high[1])
        for z in (low[2], high[2])
    ]
    values = [dot(corner, axis) for corner in corners]
    return min(values), max(values)


def _group_cylinders(
    graph: FaceGraph,
    options: FeatureOptions,
    tolerance_mm: float,
) -> list[_HoleGroup]:
    groups: dict[tuple[float, ...], list[FaceNode]] = defaultdict(list)
    for face in graph.faces:
        if internal_cylinder(face) is False:
            continue
        key = _group_key(face, tolerance_mm)
        if key is None:
            continue
        groups[key].append(face)

    result: list[_HoleGroup] = []
    for key, faces in sorted(groups.items()):
        first = faces[0]
        if first.axis is None or first.origin is None or first.radius is None:
            continue
        axis = unit(first.axis)
        if axis is None:
            continue
        axis = canonical_axis(axis)
        result.append(
            _HoleGroup(
                key=key,
                axis=axis,
                line_point=_line_point(first.origin, axis),
                radius=float(first.radius),
                faces=tuple(sorted(faces, key=lambda face: face.index)),
            )
        )
    return result


def _cylinder_bbox(
    line_point: Vec3,
    axis: Vec3,
    radius: float,
    axial_min: float,
    axial_max: float,
) -> tuple[Vec3, Vec3]:
    middle = add(line_point, mul(axis, (axial_min + axial_max) * 0.5))
    half_length = (axial_max - axial_min) * 0.5
    extents = tuple(
        abs(axis[index]) * half_length
        + radius * math.sqrt(max(0.0, 1.0 - axis[index] * axis[index]))
        for index in range(3)
    )
    low = tuple(middle[index] - extents[index] for index in range(3))
    high = tuple(middle[index] + extents[index] for index in range(3))
    return low, high  # type: ignore[return-value]


def recognize_holes(
    graph: FaceGraph,
    topology: Any,
    body_id: str,
    options: FeatureOptions,
    *,
    top_z: float | None = None,
    bottom_z: float | None = None,
) -> list[MachiningFeature]:
    tolerance = max(options.through_tolerance_mm, 1e-6)
    graph_tolerance = options.endpoint_tolerance(
        max(
            graph.bbox_max[0] - graph.bbox_min[0],
            graph.bbox_max[1] - graph.bbox_min[1],
            graph.bbox_max[2] - graph.bbox_min[2],
        )
    )
    features: list[MachiningFeature] = []
    for group in _group_cylinders(graph, options, graph_tolerance):
        if group.radius * 2.0 < options.min_hole_diameter_mm:
            continue
        vertical = is_axis_vertical(group.axis, options.axis_tolerance())
        if not vertical and (
            options.require_vertical_holes or not options.include_non_vertical_holes
        ):
            continue
        edge_indices = tuple(
            sorted({edge_index for face in group.faces for edge_index in face.edges})
        )
        axial_range = _edge_axis_range(edge_indices, topology, group.axis, group.line_point)
        if axial_range is None:
            continue
        axial_min, axial_max = axial_range
        height = axial_max - axial_min
        if height <= tolerance:
            continue
        if options.max_hole_depth_mm is not None and height > options.max_hole_depth_mm + tolerance:
            continue

        body_min, body_max = _body_axis_range(graph, group.axis)
        through = axial_min <= body_min + tolerance and axial_max >= body_max - tolerance
        if axial_max >= body_max - tolerance:
            entry_axial = axial_max
        elif axial_min <= body_min + tolerance:
            entry_axial = axial_min
        else:
            entry_axial = axial_max
        entry_point = add(group.line_point, mul(group.axis, entry_axial))

        coverage_low = _coverage(
            edge_indices,
            topology,
            group.axis,
            group.line_point,
            axial_min,
            tolerance,
        )
        coverage_high = _coverage(
            edge_indices,
            topology,
            group.axis,
            group.line_point,
            axial_max,
            tolerance,
        )
        min_coverage = min(coverage_low, coverage_high)
        both_closed = coverage_low >= math.tau - 0.05 and coverage_high >= math.tau - 0.05
        one_closed = min_coverage >= math.tau - 0.05

        internal_values = [internal_cylinder(face) for face in group.faces]
        known_internal = any(value is True for value in internal_values) and all(
            value is True for value in internal_values if value is not None
        )
        unknown_internal = any(value is None for value in internal_values)
        confidence = 0.92 if both_closed else 0.78 if one_closed else 0.62
        if known_internal:
            confidence += 0.02
        if unknown_internal:
            confidence -= 0.08
        if through:
            confidence += 0.02
        if len(group.faces) > 1 and known_internal:
            confidence += 0.01
        if not vertical:
            confidence -= 0.04
        confidence = max(0.0, min(0.99, confidence))

        warnings: list[str] = []
        if not both_closed:
            warnings.append("open circular boundary; hole may be partial or split")
        if unknown_internal:
            warnings.append("cylinder side could not be confirmed as internal")
        if len(group.faces) > 1:
            warnings.append(f"merged {len(group.faces)} coaxial cylinder faces")
        if not vertical:
            warnings.append("non-vertical hole; requires indexed 4th axis or side setup")

        low, high = _cylinder_bbox(
            group.line_point,
            group.axis,
            group.radius,
            axial_min,
            axial_max,
        )
        setup = "3axis" if vertical else "indexed_4axis"
        features.append(
            MachiningFeature(
                id=make_feature_id(
                    FeatureKind.HOLE,
                    body_id,
                    tuple(face.index for face in group.faces),
                    discriminator=(
                        f"{rounded(group.radius)}:"
                        f"{rounded(axial_min)}:{rounded(axial_max)}:"
                        f"{rounded(group.axis[0])}:{rounded(group.axis[1])}:{rounded(group.axis[2])}"
                    ),
                ),
                kind=FeatureKind.HOLE,
                body_id=body_id,
                face_indices=tuple(face.index for face in group.faces),
                edge_indices=edge_indices,
                bbox_min=low,
                bbox_max=high,
                depth_mm=height,
                opening_radius_mm=group.radius,
                axis=group.axis,
                through=through,
                area_mm2=math.pi * group.radius * group.radius,
                confidence=confidence,
                evidence=(
                    f"faces={','.join(str(face.index) for face in group.faces)}",
                    f"radius={group.radius:.4f}",
                    f"axis=({group.axis[0]:.3f},{group.axis[1]:.3f},{group.axis[2]:.3f})",
                    f"axis_span=({axial_min:.4f},{axial_max:.4f})",
                    f"coverage_low={coverage_low:.3f}",
                    f"coverage_high={coverage_high:.3f}",
                    f"through={through}",
                    f"setup={setup}",
                ),
                warnings=tuple(warnings),
                role="hole",
                entry_z_mm=entry_point[2] if vertical else None,
                setup=setup,
            )
        )

    # Mark coaxial holes with a different radius (counterbore / stepped hole).
    annotated: list[MachiningFeature] = []
    for feature in features:
        warnings = list(feature.warnings)
        for other in features:
            if other.id == feature.id:
                continue
            if feature.opening_radius_mm is None or other.opening_radius_mm is None:
                continue
            if not _coaxial(feature, other, tolerance):
                continue
            if abs(feature.opening_radius_mm - other.opening_radius_mm) > tolerance:
                warnings.append(f"coaxial radius step with {other.id}")
                break
        annotated.append(replace(feature, warnings=tuple(warnings)))
    return annotated


def _feature_line_point(feature: MachiningFeature) -> Vec3 | None:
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
    return _line_point(center, axis)


def _coaxial(first: MachiningFeature, second: MachiningFeature, tolerance_mm: float) -> bool:
    if first.axis is None or second.axis is None:
        return False
    first_axis = unit(first.axis)
    second_axis = unit(second.axis)
    if first_axis is None or second_axis is None:
        return False
    if axis_angle_deg(first_axis, second_axis) > 1.0:
        return False
    first_point = _feature_line_point(first)
    second_point = _feature_line_point(second)
    if first_point is None or second_point is None:
        return False
    radius = max(first.opening_radius_mm or 0.0, second.opening_radius_mm or 0.0)
    return point_line_distance(second_point, first_point, first_axis) <= max(radius * 0.25, tolerance_mm)
