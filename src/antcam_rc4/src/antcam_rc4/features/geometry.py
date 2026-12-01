"""Small vector and polygon helpers for deterministic feature recognition."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

Vec3 = tuple[float, float, float]
Vec2 = tuple[float, float]

ZERO: Vec3 = (0.0, 0.0, 0.0)


def vec(value: Sequence[float] | None) -> Vec3 | None:
    if value is None:
        return None
    return (float(value[0]), float(value[1]), float(value[2]))


def dict_vec(value: dict[str, float] | None) -> Vec3 | None:
    if value is None:
        return None
    return (float(value["x"]), float(value["y"]), float(value["z"]))


def add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def mul(a: Vec3, scalar: float) -> Vec3:
    return (a[0] * scalar, a[1] * scalar, a[2] * scalar)


def dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def norm(a: Vec3) -> float:
    return math.sqrt(dot(a, a))


def distance(a: Vec3, b: Vec3) -> float:
    return norm(sub(a, b))


def unit(a: Vec3) -> Vec3 | None:
    length = norm(a)
    if length <= 1e-15:
        return None
    return (a[0] / length, a[1] / length, a[2] / length)


def lerp(a: Vec3, b: Vec3, t: float) -> Vec3:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def centroid(points: Iterable[Vec3]) -> Vec3:
    values = list(points)
    if not values:
        return ZERO
    return (
        sum(point[0] for point in values) / len(values),
        sum(point[1] for point in values) / len(values),
        sum(point[2] for point in values) / len(values),
    )


def bbox(points: Iterable[Vec3]) -> tuple[Vec3, Vec3]:
    values = list(points)
    if not values:
        return ZERO, ZERO
    return (
        (
            min(point[0] for point in values),
            min(point[1] for point in values),
            min(point[2] for point in values),
        ),
        (
            max(point[0] for point in values),
            max(point[1] for point in values),
            max(point[2] for point in values),
        ),
    )


def expand_bbox(
    box: tuple[Vec3, Vec3],
    radius: float,
    axis_min: float | None = None,
    axis_max: float | None = None,
) -> tuple[Vec3, Vec3]:
    low, high = box
    z0 = low[2] if axis_min is None else axis_min
    z1 = high[2] if axis_max is None else axis_max
    return (
        (low[0] - radius, low[1] - radius, min(low[2], z0)),
        (high[0] + radius, high[1] + radius, max(high[2], z1)),
    )


def canonical_axis(axis: Vec3) -> Vec3:
    """Make the axis deterministic without losing its line direction.

    Vertical axes point towards +Z. Horizontal axes are flipped so their first
    significant component is positive.
    """
    if abs(axis[2]) >= max(abs(axis[0]), abs(axis[1])) * 0.5:
        return axis if axis[2] >= 0.0 else mul(axis, -1.0)
    for component in axis:
        if abs(component) > 1e-12:
            return axis if component > 0.0 else mul(axis, -1.0)
    return axis


def axis_angle_deg(a: Vec3, b: Vec3) -> float:
    ua = unit(a)
    ub = unit(b)
    if ua is None or ub is None:
        return 90.0
    value = max(-1.0, min(1.0, abs(dot(ua, ub))))
    return math.degrees(math.acos(value))


def is_axis_vertical(axis: Vec3, tolerance_deg: float) -> bool:
    return axis_angle_deg(axis, (0.0, 0.0, 1.0)) <= tolerance_deg


def is_horizontal_normal(normal: Vec3, tolerance_deg: float) -> bool:
    return axis_angle_deg(normal, (0.0, 0.0, 1.0)) <= tolerance_deg


def is_vertical_normal(normal: Vec3, tolerance_deg: float) -> bool:
    return abs(normal[2]) <= math.sin(math.radians(tolerance_deg)) + 1e-12


def radial_component(point: Vec3, origin: Vec3, axis: Vec3) -> Vec3:
    delta = sub(point, origin)
    along = dot(delta, axis)
    return sub(delta, mul(axis, along))


def point_line_distance(point: Vec3, origin: Vec3, axis: Vec3) -> float:
    return norm(radial_component(point, origin, axis))


def project_to_plane(point: Vec3, origin: Vec3, normal: Vec3) -> Vec2:
    u = _plane_basis(normal)
    if u is None:
        return (0.0, 0.0)
    v = cross(normal, u)
    delta = sub(point, origin)
    return (dot(delta, u), dot(delta, v))


def _plane_basis(normal: Vec3) -> Vec3 | None:
    n = unit(normal)
    if n is None:
        return None
    # Pick the world axis least aligned with the normal, then orthogonalize.
    axes = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    candidate = min(axes, key=lambda axis: abs(dot(axis, n)))
    projected = sub(candidate, mul(n, dot(candidate, n)))
    return unit(projected)


def polygon_area_2d(points: Sequence[Vec2]) -> float:
    if len(points) < 3:
        return 0.0
    total = 0.0
    for index, point in enumerate(points):
        nxt = points[(index + 1) % len(points)]
        total += point[0] * nxt[1] - nxt[0] * point[1]
    return abs(total) * 0.5


def polygon_area_3d(points: Sequence[Vec3], normal: Vec3) -> float:
    if len(points) < 3:
        return 0.0
    origin = points[0]
    projected = [project_to_plane(point, origin, normal) for point in points]
    return polygon_area_2d(projected)


def polyline_length(points: Sequence[Vec3]) -> float:
    return sum(distance(a, b) for a, b in zip(points, points[1:], strict=False))


def point_key(point: Vec3, tolerance: float) -> tuple[int, int, int]:
    step = max(tolerance, 1e-9)
    return (
        round(point[0] / step),
        round(point[1] / step),
        round(point[2] / step),
    )


def rounded(value: float, digits: int = 4) -> float:
    return round(float(value), digits)
