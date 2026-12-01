"""Pocket and slot recognition with explicit open-side analysis.

A floor is a horizontal planar face. Its boundary loop is reconstructed from
exact contour segments. Each boundary edge is classified as supported by an
internal wall, blocked by an external wall, or open. Contiguous unsupported runs
are openings. A slot is a region with one opposing planar wall pair and an
elongated floor; a pocket is everything else.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from antcam_rc4.features.classify import (
    classify_face,
    is_wall,
    surface_orientation,
    wall_supports_floor,
)
from antcam_rc4.features.contours import reconstruct_face_loops
from antcam_rc4.features.geometry import (
    Vec3,
    bbox,
    centroid,
    cross,
    distance,
    dot,
    polyline_length,
    rounded,
    sub,
    unit,
)
from antcam_rc4.features.graph import FaceGraph, FaceNode
from antcam_rc4.features.ids import make_feature_id
from antcam_rc4.features.models import (
    ContourSegment,
    FaceLoop,
    FeatureKind,
    FeatureOptions,
    MachiningFeature,
)


@dataclass(frozen=True, slots=True)
class _Opening:
    edge_indices: tuple[int, ...]
    width_mm: float
    length_mm: float
    direction: Vec3 | None
    midpoint: Vec3


@dataclass(frozen=True, slots=True)
class _SlotPair:
    wall_a: FaceNode
    wall_b: FaceNode
    normal: Vec3
    axis: Vec3
    width_mm: float


def _face_z_range(face: FaceNode, topology: Any) -> tuple[float, float] | None:
    edges = {int(edge.index): edge for edge in topology.edges}
    values: list[float] = []
    for edge_index in face.edges:
        edge = edges.get(edge_index)
        if edge is None:
            continue
        values.extend(float(row[2]) for row in edge.points)
    if not values:
        return None
    return min(values), max(values)


def _edge_status(
    graph: FaceGraph,
    floor: FaceNode,
    edge_index: int,
    options: FeatureOptions,
) -> tuple[str, FaceNode | None]:
    """Classify one floor boundary edge by the face on its other side."""
    status = "open"
    wall: FaceNode | None = None
    for other_index in graph.faces_of_edge(edge_index):
        if other_index == floor.index:
            continue
        other = graph.nodes[other_index]
        if not is_wall(other, options):
            continue
        if wall_supports_floor(other, floor, options):
            return "supported", other
        status = "external"
        wall = other
    return status, wall


def _supporting_walls(
    statuses: dict[int, tuple[str, FaceNode | None]],
) -> tuple[FaceNode, ...]:
    walls: dict[int, FaceNode] = {}
    for status, wall in statuses.values():
        if status == "supported" and wall is not None:
            walls[wall.index] = wall
    return tuple(walls[index] for index in sorted(walls))


def _rotated_open_runs(
    loop: FaceLoop,
    statuses: dict[int, tuple[str, FaceNode | None]],
    options: FeatureOptions,
) -> list[list[ContourSegment]]:
    items = [(segment, statuses[segment.edge_index][0]) for segment in loop.segments]
    if not items:
        return []
    if all(status != "supported" for _, status in items):
        return [[segment for segment, _ in items]]
    start = next(index for index, (_, status) in enumerate(items) if status == "supported")
    items = items[start:] + items[:start]
    runs: list[list[ContourSegment]] = []
    current: list[ContourSegment] = []
    for segment, status in items:
        if status != "supported":
            current.append(segment)
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    return runs


def _opening_from_run(
    run: list[ContourSegment],
    floor: FaceNode,
    options: FeatureOptions,
) -> _Opening | None:
    if not run:
        return None
    points: list[Vec3] = []
    for segment in run:
        points.extend(segment.points)
    if len(points) < 2:
        return None
    length = sum(polyline_length(segment.points) for segment in run)
    width = distance(points[0], points[-1])
    if width < options.open_boundary_min_length_mm:
        return None
    middle = centroid((points[0], points[-1]))
    direction = unit((middle[0] - floor.centroid[0], middle[1] - floor.centroid[1], 0.0))
    return _Opening(
        edge_indices=tuple(segment.edge_index for segment in run),
        width_mm=width,
        length_mm=length,
        direction=direction,
        midpoint=middle,
    )


def _openings_for_loop(
    loop: FaceLoop,
    statuses: dict[int, tuple[str, FaceNode | None]],
    floor: FaceNode,
    options: FeatureOptions,
) -> tuple[list[_Opening], tuple[int, ...], tuple[int, ...]]:
    openings: list[_Opening] = []
    open_edges: list[int] = []
    external_edges: list[int] = []
    for segment in loop.segments:
        status = statuses.get(segment.edge_index, ("open", None))[0]
        if status == "open":
            open_edges.append(segment.edge_index)
        elif status == "external":
            external_edges.append(segment.edge_index)
    for run in _rotated_open_runs(loop, statuses, options):
        opening = _opening_from_run(run, floor, options)
        if opening is not None:
            openings.append(opening)
    return openings, tuple(open_edges), tuple(external_edges)


def _slot_pair(
    walls: tuple[FaceNode, ...],
    options: FeatureOptions,
) -> _SlotPair | None:
    if len(walls) > 3:
        return None
    planar = [wall for wall in walls if wall.is_planar and surface_orientation(wall, options) == "vertical"]
    if len(planar) < 2:
        return None
    best: tuple[float, FaceNode, FaceNode, Vec3] | None = None
    for index, first in enumerate(planar):
        first_normal = unit(first.plane_normal or first.normal or (0.0, 0.0, 0.0))
        if first_normal is None:
            continue
        for second in planar[index + 1 :]:
            second_normal = unit(second.plane_normal or second.normal or (0.0, 0.0, 0.0))
            if second_normal is None:
                continue
            alignment = dot(first_normal, second_normal)
            if alignment > -0.95:
                continue
            if best is None or alignment < best[0]:
                best = (alignment, first, second, first_normal)
    if best is None:
        return None
    _, first, second, normal = best
    width = abs(dot(sub(second.centroid, first.centroid), normal))
    if width <= 1e-6:
        return None
    axis = unit(cross((0.0, 0.0, 1.0), normal))
    if axis is None:
        return None
    return _SlotPair(first, second, normal, axis, width)


def _extent_along(points: list[Vec3], axis: Vec3) -> float:
    values = [dot(point, axis) for point in points]
    if not values:
        return 0.0
    return max(values) - min(values)


def _slot_dimensions(
    loop: FaceLoop,
    pair: _SlotPair,
) -> tuple[float, float, float]:
    points = list(loop.points)
    length = _extent_along(points, pair.axis)
    width = pair.width_mm
    aspect = length / width if width > 1e-9 else 0.0
    return length, width, aspect


def _is_counterbore_floor(
    floor: FaceNode,
    floor_z: float,
    supporting: tuple[FaceNode, ...],
    holes: tuple[MachiningFeature, ...],
    tolerance: float,
) -> bool:
    """A circular floor walled only by cylinders is a stepped hole, not a pocket."""
    if not supporting or not all(wall.is_cylindrical for wall in supporting):
        return False
    for hole in holes:
        if hole.opening_radius_mm is None:
            continue
        center = (
            (hole.bbox_min[0] + hole.bbox_max[0]) * 0.5,
            (hole.bbox_min[1] + hole.bbox_max[1]) * 0.5,
            0.0,
        )
        if ((floor.centroid[0] - center[0]) ** 2 + (floor.centroid[1] - center[1]) ** 2) ** 0.5 > max(
            hole.opening_radius_mm, math.sqrt(floor.area) * 0.25
        ):
            continue
        if not (hole.bbox_min[2] - tolerance <= floor_z <= hole.bbox_max[2] + tolerance):
            continue
        if floor.area <= math.pi * (hole.opening_radius_mm * 1.6) ** 2:
            return True
    return False


def recognize_pockets(
    graph: FaceGraph,
    topology: Any,
    body_id: str,
    options: FeatureOptions,
    *,
    top_z: float | None = None,
    bottom_z: float | None = None,
    holes: tuple[MachiningFeature, ...] = (),
) -> list[MachiningFeature]:
    top = graph.top_z if top_z is None else top_z
    bottom = graph.bottom_z if bottom_z is None else bottom_z
    tolerance = max(options.through_tolerance_mm, 1e-6)
    body_size = max(
        graph.bbox_max[0] - graph.bbox_min[0],
        graph.bbox_max[1] - graph.bbox_min[1],
        graph.bbox_max[2] - graph.bbox_min[2],
    )
    endpoint_tolerance = options.endpoint_tolerance(body_size)
    features: list[MachiningFeature] = []
    for floor in graph.faces:
        if not floor.is_planar or floor.area < options.min_face_area_mm2:
            continue
        classification = classify_face(floor, graph, options, top_z=top, bottom_z=bottom)
        if classification.role != "floor":
            continue
        floor_z = floor.centroid[2]
        if floor_z >= top - tolerance or floor_z <= bottom + tolerance:
            continue
        loops = reconstruct_face_loops(floor, topology, tolerance_mm=endpoint_tolerance)
        if not loops:
            continue
        statuses: dict[int, tuple[str, FaceNode | None]] = {}
        for loop in loops:
            for segment in loop.segments:
                if segment.edge_index not in statuses:
                    statuses[segment.edge_index] = _edge_status(graph, floor, segment.edge_index, options)
        supporting = _supporting_walls(statuses)
        if not supporting:
            continue
        if _is_counterbore_floor(floor, floor_z, supporting, holes, tolerance):
            continue

        openings: list[_Opening] = []
        open_edges: list[int] = []
        external_edges: list[int] = []
        total_length = 0.0
        supported_length = 0.0
        for loop in loops:
            loop_openings, loop_open, loop_external = _openings_for_loop(loop, statuses, floor, options)
            openings.extend(loop_openings)
            open_edges.extend(loop_open)
            external_edges.extend(loop_external)
            for segment in loop.segments:
                length = polyline_length(segment.points)
                total_length += length
                if statuses.get(segment.edge_index, ("open", None))[0] == "supported":
                    supported_length += length
        closure = supported_length / total_length if total_length > 1e-9 else 0.0
        is_open = bool(openings)
        if not is_open and (open_edges or external_edges):
            is_open = True
            for edge_index in (*open_edges, *external_edges):
                if not any(edge_index in opening.edge_indices for opening in openings):
                    openings.append(
                        _Opening((edge_index,), 0.0, 0.0, None, floor.centroid)
                    )
        open_sides = len(openings)
        opening_width = max((opening.width_mm for opening in openings), default=None)
        opening_direction = next(
            (opening.direction for opening in openings if opening.direction is not None),
            None,
        )

        wall_z_ranges = [_face_z_range(wall, topology) for wall in supporting]
        wall_z_ranges = [value for value in wall_z_ranges if value is not None]
        if not wall_z_ranges:
            continue
        wall_z_max = max(value[1] for value in wall_z_ranges)
        depth = wall_z_max - floor_z
        if depth <= tolerance:
            continue
        if options.max_hole_depth_mm is not None and depth > options.max_hole_depth_mm + tolerance:
            continue

        footprint_loop = max(loops, key=lambda item: item.area_mm2)
        pair = _slot_pair(supporting, options)
        kind = FeatureKind.POCKET
        slot_length: float | None = None
        slot_width: float | None = None
        slot_axis: Vec3 | None = None
        if pair is not None:
            length, width, aspect = _slot_dimensions(footprint_loop, pair)
            if aspect >= options.slot_min_aspect_ratio and width > tolerance:
                kind = FeatureKind.SLOT
                slot_length = length
                slot_width = width
                slot_axis = pair.axis

        points: list[Vec3] = []
        for loop in loops:
            points.extend(loop.points)
        if not points:
            continue
        low, high = bbox(points)
        opening_radius = math.sqrt(max(floor.area, 0.0) / math.pi)
        confidence = 0.9 - (1.0 - closure) * 0.18
        if kind is FeatureKind.SLOT:
            confidence = min(confidence + 0.02, 0.9)
        if is_open:
            confidence -= 0.03
        confidence = max(0.0, min(0.99, confidence))

        warnings: list[str] = []
        if is_open:
            warnings.append(f"open on {open_sides} boundary run(s)")
        if closure < 0.999:
            warnings.append(f"supported boundary ratio {closure:.3f}")
        if external_edges:
            warnings.append("boundary includes external wall faces")
        if kind is FeatureKind.SLOT:
            warnings.append("slot classification from one opposing wall pair and aspect ratio")

        role = f"{'open' if is_open else 'closed'}_{kind.value}"
        features.append(
            MachiningFeature(
                id=make_feature_id(
                    kind,
                    body_id,
                    (floor.index, *(wall.index for wall in supporting)),
                    discriminator=f"{rounded(depth)}:{rounded(floor.area)}:{role}",
                ),
                kind=kind,
                body_id=body_id,
                face_indices=(floor.index, *(wall.index for wall in supporting)),
                edge_indices=tuple(sorted(statuses)),
                bbox_min=low,
                bbox_max=high,
                depth_mm=depth,
                opening_radius_mm=opening_radius,
                axis=(0.0, 0.0, 1.0),
                through=False,
                area_mm2=float(floor.area),
                confidence=confidence,
                evidence=(
                    f"floor={floor.index}",
                    f"floor_z={floor_z:.4f}",
                    f"walls={','.join(str(wall.index) for wall in supporting)}",
                    f"supported_ratio={closure:.4f}",
                    f"open_sides={open_sides}",
                    f"open_edge_count={len(open_edges)}",
                    f"external_edge_count={len(external_edges)}",
                    f"depth={depth:.4f}",
                    f"slot_width={slot_width}",
                    f"slot_length={slot_length}",
                ),
                warnings=tuple(warnings),
                role=role,
                entry_z_mm=wall_z_max,
                open=is_open,
                open_sides=open_sides,
                opening_width_mm=opening_width,
                opening_direction=opening_direction,
                slot_width_mm=slot_width,
                slot_length_mm=slot_length,
                slot_axis=slot_axis,
                contour_segments=footprint_loop.segments,
            )
        )
    return features
