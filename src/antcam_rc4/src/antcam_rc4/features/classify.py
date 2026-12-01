"""Face classification: plane orientation and internal/external cylinders."""

from __future__ import annotations

import math
from dataclasses import dataclass

from antcam_rc4.features.geometry import (
    Vec3,
    axis_angle_deg,
    dot,
    is_axis_vertical,
    is_horizontal_normal,
    is_vertical_normal,
    mul,
    norm,
    radial_component,
)
from antcam_rc4.features.graph import FaceGraph, FaceNode
from antcam_rc4.features.models import FeatureOptions


@dataclass(frozen=True, slots=True)
class FaceClassification:
    face: FaceNode
    orientation: str
    role: str
    internal_cylinder: bool | None = None
    radial_dot: float | None = None
    evidence: tuple[str, ...] = ()


def surface_orientation(node: FaceNode, options: FeatureOptions) -> str:
    normal = node.plane_normal or node.normal
    if normal is None:
        return "unknown"
    if is_horizontal_normal(normal, options.plane_tolerance()):
        return "horizontal"
    if is_vertical_normal(normal, options.plane_tolerance()):
        return "vertical"
    return "inclined"


def cylinder_radial_dot(node: FaceNode) -> float | None:
    """Dot of the outward face normal with the radial direction.

    Negative means the face normal points towards the cylinder axis: an internal
    cylinder (hole). Positive means it points away: an external cylinder (boss,
    pin, outer wall). ``None`` when the face is too symmetric to tell.
    """
    if node.radial_dot is not None:
        return node.radial_dot
    if not node.is_cylindrical or node.axis is None or node.origin is None or node.normal is None:
        return None
    radial = radial_component(node.centroid, node.origin, node.axis)
    length = norm(radial)
    if length <= max((node.radius or 0.0) * 0.05, 1e-7):
        return None
    return dot(node.normal, mul(radial, 1.0 / length))


def internal_cylinder(node: FaceNode, threshold: float = 0.2) -> bool | None:
    value = cylinder_radial_dot(node)
    if value is None:
        return None
    if value < -threshold:
        return True
    if value > threshold:
        return False
    return None


def plane_role(
    node: FaceNode,
    *,
    top_z: float,
    bottom_z: float,
    tolerance_mm: float,
    options: FeatureOptions,
) -> str:
    orientation = surface_orientation(node, options)
    if orientation != "horizontal":
        return "wall" if orientation == "vertical" else "inclined"
    normal = node.plane_normal or node.normal
    if normal is None:
        return "floor"
    z = node.centroid[2]
    if normal[2] >= 0.0 and z >= top_z - tolerance_mm:
        return "top"
    if normal[2] <= 0.0 and z <= bottom_z + tolerance_mm:
        return "bottom"
    return "floor" if normal[2] >= 0.0 else "ceiling"


def classify_face(
    node: FaceNode,
    graph: FaceGraph,
    options: FeatureOptions,
    *,
    top_z: float | None = None,
    bottom_z: float | None = None,
) -> FaceClassification:
    top = graph.top_z if top_z is None else top_z
    bottom = graph.bottom_z if bottom_z is None else bottom_z
    tolerance = max(options.through_tolerance_mm, 1e-5)
    role = plane_role(
        node,
        top_z=top,
        bottom_z=bottom,
        tolerance_mm=tolerance,
        options=options,
    )
    radial = cylinder_radial_dot(node) if node.is_cylindrical else None
    internal = internal_cylinder(node) if node.is_cylindrical else None
    evidence = [f"orientation={surface_orientation(node, options)}", f"role={role}"]
    if radial is not None:
        evidence.append(f"cylinder_radial_dot={radial:+.3f}")
    if internal is not None:
        evidence.append(f"internal_cylinder={internal}")
    return FaceClassification(
        face=node,
        orientation=surface_orientation(node, options),
        role=role,
        internal_cylinder=internal,
        radial_dot=radial,
        evidence=tuple(evidence),
    )


def is_vertical_axis(node: FaceNode, options: FeatureOptions) -> bool:
    return node.axis is not None and is_axis_vertical(node.axis, options.axis_tolerance())


def parallel_axes(a: Vec3, b: Vec3, tolerance_deg: float) -> bool:
    return axis_angle_deg(a, b) <= tolerance_deg


def is_wall(node: FaceNode, options: FeatureOptions) -> bool:
    """A vertical planar or cylindrical face that can bound a pocket/slot."""
    if node.is_cylindrical:
        return is_vertical_axis(node, options)
    if not node.is_planar:
        return False
    return surface_orientation(node, options) == "vertical"


def wall_supports_floor(
    wall: FaceNode,
    floor: FaceNode,
    options: FeatureOptions,
) -> bool:
    """Whether an internal wall's outward normal points towards the floor centre."""
    if wall.is_cylindrical:
        internal = internal_cylinder(wall)
        return internal is True
    if not wall.is_planar:
        return False
    normal = wall.plane_normal or wall.normal
    if normal is None:
        return False
    direction = (floor.centroid[0] - wall.centroid[0], floor.centroid[1] - wall.centroid[1], 0.0)
    if norm(direction) <= 1e-9:
        return False
    return dot(normal, direction) > 0.0


def slot_wall_directions(
    walls: tuple[FaceNode, ...],
    options: FeatureOptions,
) -> int:
    """Count distinct planar wall directions, ignoring sign.

    A rectangular pocket has two pairs (4 directions with sign, 2 without); a
    slot has one pair (2 directions with sign, 1 without). We count signed
    directions to separate the two cases.
    """
    keys: set[tuple[float, float, float]] = set()
    for wall in walls:
        normal = wall.plane_normal or wall.normal
        if normal is None or not wall.is_planar:
            continue
        if not is_vertical_normal(normal, options.plane_tolerance()):
            continue
        keys.add(
            (
                round(normal[0], 4),
                round(normal[1], 4),
                round(normal[2], 4),
            )
        )
    return len(keys)


def polygon_aspect_ratio(points: list[tuple[float, float, float]]) -> float:
    if len(points) < 3:
        return 1.0
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    dx = max(xs) - min(xs)
    dy = max(ys) - min(ys)
    small = max(min(dx, dy), 1e-9)
    return max(dx, dy) / small


def normal_angle_to_z(node: FaceNode) -> float:
    normal = node.plane_normal or node.normal
    if normal is None:
        return 90.0
    return axis_angle_deg(normal, (0.0, 0.0, 1.0))


def is_horizontal_plane(node: FaceNode, options: FeatureOptions) -> bool:
    return node.is_planar and surface_orientation(node, options) == "horizontal"


def is_vertical_plane(node: FaceNode, options: FeatureOptions) -> bool:
    return node.is_planar and surface_orientation(node, options) == "vertical"


def cylinder_radius(node: FaceNode) -> float | None:
    if node.radius is None or node.radius <= 0.0 or not math.isfinite(node.radius):
        return None
    return node.radius
