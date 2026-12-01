"""Planar contour reconstruction from face boundary edges."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from antcam_rc4.features.classify import classify_face, is_horizontal_plane
from antcam_rc4.features.geometry import (
    Vec3,
    add,
    bbox,
    cross,
    distance,
    mul,
    point_key,
    polygon_area_3d,
    project_to_plane,
    rounded,
    sub,
    unit,
)
from antcam_rc4.features.graph import FaceGraph, FaceNode
from antcam_rc4.features.ids import make_feature_id
from antcam_rc4.features.models import (
    ContourSegment,
    ContourSegmentKind,
    FaceLoop,
    FeatureKind,
    FeatureOptions,
    MachiningFeature,
)


@dataclass(frozen=True, slots=True)
class _EdgePolyline:
    index: int
    points: tuple[Vec3, ...]
    start: Vec3
    end: Vec3
    closed: bool


def _edge_records(face: FaceNode, topology: Any, tolerance_mm: float) -> list[_EdgePolyline]:
    edges = {int(edge.index): edge for edge in topology.edges}
    records: list[_EdgePolyline] = []
    seen: set[tuple[Any, ...]] = set()
    for edge_index in face.edges:
        edge = edges.get(edge_index)
        if edge is None:
            continue
        raw = edge.points
        points = tuple((float(row[0]), float(row[1]), float(row[2])) for row in raw)
        if len(points) < 2:
            continue
        start, end = points[0], points[-1]
        closed = distance(start, end) <= tolerance_mm
        if edge.circle is not None:
            circle = edge.circle
            key = (
                "circle",
                rounded(circle["center"]["x"]),
                rounded(circle["center"]["y"]),
                rounded(circle["center"]["z"]),
                rounded(circle["radius"]),
                rounded(circle["axis"]["x"]),
                rounded(circle["axis"]["y"]),
                rounded(circle["axis"]["z"]),
                rounded(circle["start"]["x"]),
                rounded(circle["start"]["y"]),
                rounded(circle["start"]["z"]),
                rounded(circle["end"]["x"]),
                rounded(circle["end"]["y"]),
                rounded(circle["end"]["z"]),
            )
        else:
            key = (
                "line",
                point_key(start, tolerance_mm),
                point_key(end, tolerance_mm),
                rounded(distance(start, end), 6),
            )
        if key in seen:
            continue
        seen.add(key)
        records.append(_EdgePolyline(edge_index, points, start, end, closed))
    return records


def _walk_loop(
    start_record: _EdgePolyline,
    records: dict[int, _EdgePolyline],
    adjacency: dict[tuple[int, int, int], list[tuple[int, bool, tuple[int, int, int]]]],
    used: set[int],
    tolerance_mm: float,
) -> tuple[list[tuple[int, bool]], bool]:
    sequence: list[tuple[int, bool]] = [(start_record.index, False)]
    used.add(start_record.index)
    start_node = point_key(start_record.start, tolerance_mm)
    current = point_key(start_record.end, tolerance_mm)
    guard = len(records) + 2
    while current != start_node and guard > 0:
        guard -= 1
        candidates = [item for item in adjacency.get(current, ()) if item[0] not in used]
        if not candidates:
            break
        edge_index, reversed_edge, other = candidates[0]
        sequence.append((edge_index, reversed_edge))
        used.add(edge_index)
        current = other
    return sequence, current == start_node


def _arc_points(
    center: Vec3,
    axis: Vec3,
    radius: float,
    start: Vec3,
    angle: float,
    tolerance_mm: float,
) -> tuple[Vec3, ...]:
    u = unit(sub(start, center))
    if u is None:
        return (start,)
    v = cross(axis, u)
    steps = max(2, min(256, int(abs(angle) / (math.pi / 36.0)) + 1))
    points: list[Vec3] = []
    for index in range(steps + 1):
        theta = angle * index / steps
        point = add(
            center,
            add(mul(u, radius * math.cos(theta)), mul(v, radius * math.sin(theta))),
        )
        points.append(point)
    points[0] = start
    if distance(points[-1], start) <= tolerance_mm:
        points[-1] = start
    return tuple(points)


def _segment_for_edge(
    edge_index: int,
    reversed_edge: bool,
    records: dict[int, _EdgePolyline],
    edges: dict[int, Any],
    tolerance_mm: float,
) -> ContourSegment:
    record = records[edge_index]
    edge = edges.get(edge_index)
    raw_points = record.points[::-1] if reversed_edge else record.points
    circle = getattr(edge, "circle", None) if edge is not None else None
    if circle:
        center = (float(circle["center"]["x"]), float(circle["center"]["y"]), float(circle["center"]["z"]))
        axis = (float(circle["axis"]["x"]), float(circle["axis"]["y"]), float(circle["axis"]["z"]))
        start = (float(circle["start"]["x"]), float(circle["start"]["y"]), float(circle["start"]["z"]))
        end = (float(circle["end"]["x"]), float(circle["end"]["y"]), float(circle["end"]["z"]))
        angle = float(circle["angle"])
        if reversed_edge:
            start, end = end, start
            axis = mul(axis, -1.0)
        points = _arc_points(center, axis, float(circle["radius"]), start, angle, tolerance_mm)
        return ContourSegment(
            edge_index=edge_index,
            kind=ContourSegmentKind.ARC,
            start=start,
            end=end,
            points=points,
            center=center,
            axis=axis,
            radius=float(circle["radius"]),
            angle=angle,
            forward=not reversed_edge,
            exact=True,
        )

    curve_kind = getattr(edge, "curve_kind", "unknown") if edge is not None else "unknown"
    if curve_kind == "line" or len(raw_points) == 2:
        return ContourSegment(
            edge_index=edge_index,
            kind=ContourSegmentKind.LINE,
            start=raw_points[0],
            end=raw_points[-1],
            points=(raw_points[0], raw_points[-1]),
            forward=not reversed_edge,
            exact=curve_kind == "line",
        )

    return ContourSegment(
        edge_index=edge_index,
        kind=ContourSegmentKind.POLYLINE,
        start=raw_points[0],
        end=raw_points[-1],
        points=raw_points,
        forward=not reversed_edge,
        exact=False,
    )


def _loop_segments(
    sequence: list[tuple[int, bool]],
    records: dict[int, _EdgePolyline],
    edges: dict[int, Any],
    tolerance_mm: float,
) -> tuple[tuple[ContourSegment, ...], tuple[Vec3, ...]]:
    segments: list[ContourSegment] = []
    points: list[Vec3] = []
    for edge_index, reversed_edge in sequence:
        segment = _segment_for_edge(edge_index, reversed_edge, records, edges, tolerance_mm)
        segments.append(segment)
        if not points:
            points.extend(segment.points)
        else:
            points.extend(segment.points[1:])
    return tuple(segments), tuple(points)


def _exact_loop_area(
    segments: tuple[ContourSegment, ...],
    normal: Vec3 | None,
) -> float | None:
    if normal is None or not segments:
        return None
    if any(segment.kind is ContourSegmentKind.POLYLINE or not segment.exact for segment in segments):
        return None
    plane_normal = unit(normal)
    if plane_normal is None:
        return None
    total = 0.0
    for segment in segments:
        if segment.kind is ContourSegmentKind.LINE:
            start = project_to_plane(segment.start, (0.0, 0.0, 0.0), plane_normal)
            end = project_to_plane(segment.end, (0.0, 0.0, 0.0), plane_normal)
            total += start[0] * end[1] - end[0] * start[1]
            continue
        if (
            segment.kind is not ContourSegmentKind.ARC
            or segment.center is None
            or segment.axis is None
            or segment.radius is None
            or segment.angle is None
        ):
            return None
        center = project_to_plane(segment.center, (0.0, 0.0, 0.0), plane_normal)
        start = project_to_plane(segment.start, (0.0, 0.0, 0.0), plane_normal)
        radius = math.hypot(start[0] - center[0], start[1] - center[1])
        if radius <= 1e-12:
            return None
        phi0 = math.atan2(start[1] - center[1], start[0] - center[0])
        sign = 1.0 if sum(a * b for a, b in zip(segment.axis, plane_normal, strict=True)) >= 0.0 else -1.0
        theta = abs(segment.angle) * sign
        phi1 = phi0 + theta
        total += (
            radius * center[0] * (math.sin(phi1) - math.sin(phi0))
            + radius * center[1] * (math.cos(phi0) - math.cos(phi1))
            + radius * radius * theta
        )
    return abs(total) * 0.5


def reconstruct_face_loops(
    face: FaceNode,
    topology: Any,
    *,
    tolerance_mm: float = 1e-5,
) -> tuple[FaceLoop, ...]:
    """Reconstruct boundary loops of one planar face from its edge polylines.

    The B-rep gives a face's edges but not their order. Edge endpoints are
    quantized, adjacency is rebuilt, and deterministic cycles are walked. Duplicate
    seam edges are removed by geometric key.
    """
    records_list = _edge_records(face, topology, tolerance_mm)
    records = {record.index: record for record in records_list}
    edges = {int(edge.index): edge for edge in topology.edges}
    adjacency: dict[tuple[int, int, int], list[tuple[int, bool, tuple[int, int, int]]]] = {}
    for record in records_list:
        start_key = point_key(record.start, tolerance_mm)
        end_key = point_key(record.end, tolerance_mm)
        if record.closed:
            continue
        adjacency.setdefault(start_key, []).append((record.index, False, end_key))
        adjacency.setdefault(end_key, []).append((record.index, True, start_key))
    for key in adjacency:
        adjacency[key].sort(key=lambda item: item[0])

    used: set[int] = set()
    loops: list[FaceLoop] = []
    seen_loops: set[tuple[int, ...]] = set()
    normal = face.plane_normal or face.normal
    for record in sorted(records_list, key=lambda item: item.index):
        if record.index in used:
            continue
        if record.closed:
            sequence = [(record.index, False)]
            closed = True
            used.add(record.index)
        else:
            sequence, closed = _walk_loop(record, records, adjacency, used, tolerance_mm)
        edge_key = tuple(sorted(edge_index for edge_index, _ in sequence))
        if edge_key in seen_loops:
            continue
        seen_loops.add(edge_key)
        segments, points = _loop_segments(sequence, records, edges, tolerance_mm)
        if len(points) < 2:
            continue
        exact_area = _exact_loop_area(segments, normal) if closed else None
        area = (
            exact_area
            if exact_area is not None
            else polygon_area_3d(points, normal)
            if normal is not None and closed
            else 0.0
        )
        warnings: list[str] = [] if closed else ["open boundary loop"]
        if any(not segment.exact for segment in segments):
            warnings.append("freeform edge; polyline fallback is not exact")
        loops.append(
            FaceLoop(
                face_index=face.index,
                edge_indices=edge_key,
                points=points,
                area_mm2=area,
                closed=closed,
                normal=normal,
                segments=segments,
                warnings=tuple(warnings),
            )
        )
    return tuple(sorted(loops, key=lambda loop: (-loop.area_mm2, loop.edge_indices)))


def recognize_contours(
    graph: FaceGraph,
    topology: Any,
    body_id: str,
    options: FeatureOptions,
    *,
    top_z: float | None = None,
    bottom_z: float | None = None,
) -> list[MachiningFeature]:
    features: list[MachiningFeature] = []
    tolerance = options.endpoint_tolerance(
        max(
            graph.bbox_max[0] - graph.bbox_min[0],
            graph.bbox_max[1] - graph.bbox_min[1],
            graph.bbox_max[2] - graph.bbox_min[2],
        )
    )
    for face in graph.faces:
        if not face.is_planar or not is_horizontal_plane(face, options):
            continue
        classification = classify_face(face, graph, options, top_z=top_z, bottom_z=bottom_z)
        if classification.role not in {"top", "bottom", "floor", "ceiling"}:
            continue
        loops = reconstruct_face_loops(face, topology, tolerance_mm=tolerance)
        if not loops:
            continue
        loop = loops[0]
        if loop.area_mm2 < options.min_contour_area_mm2:
            continue
        low, high = bbox(loop.points)
        confidence = 0.92 if loop.closed else 0.55
        warnings: list[str] = list(loop.warnings)
        if classification.role == "ceiling":
            warnings.append("overhang contour; not machinable from +Z without support")
        feature = MachiningFeature(
            id=make_feature_id(
                FeatureKind.CONTOUR,
                body_id,
                (face.index,),
                discriminator=f"{loop.edge_indices}:{rounded(loop.area_mm2)}",
            ),
            kind=FeatureKind.CONTOUR,
            body_id=body_id,
            face_indices=(face.index,),
            edge_indices=loop.edge_indices,
            bbox_min=low,
            bbox_max=high,
            depth_mm=None,
            opening_radius_mm=None,
            axis=loop.normal,
            through=None,
            area_mm2=loop.area_mm2,
            confidence=confidence,
            evidence=(
                f"face={face.index}",
                f"role={classification.role}",
                f"loop_edges={len(loop.edge_indices)}",
                f"loop_closed={loop.closed}",
                f"loop_area={loop.area_mm2:.3f}",
                f"segments={len(loop.segments)}",
                f"exact_segments={sum(segment.exact for segment in loop.segments)}",
            ),
            warnings=tuple(warnings),
            role=classification.role,
            contour_segments=loop.segments,
        )
        features.append(feature)
    return features
