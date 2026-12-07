"""Exact ball drop-cutter over a tessellated surface (report step 1).

The tool-centre height for a ball with a vertical axis is

    z_centre(x, y) = max over the surface of  ( qz + sqrt(R^2 - d^2) )        d = horizontal |q - (x,y)|

Sampling that maximum on a grid of heights *underestimates* it wherever the contact falls between two
samples — on a slanted face the ball then sits too low and its body cuts the face. On the flank of the
flange that error is 1-2 mm, and it is exactly the gouge the simulation shows.

This module computes the maximum over the **continuous** triangles, where it is attained at one of three
places with a closed form:

- **face**: the contact is the cell offset by ``R m / sqrt(1 + |m|^2)`` along the plane gradient ``m``,
  and the value is ``plane_z(q) + R / sqrt(1 + |m|^2)`` — which is ``plane_z(cell) + R / n_z``;
- **edge**: the contact runs along the segment, where the same expression is a one-variable function
  with a closed-form maximum;
- **vertex**: the ball rests on the point, ``vz + sqrt(R^2 - d^2)``.

Only upward-facing triangles are considered: they are the surface the tool finishes, and the height field
already describes it the same way.
"""

from __future__ import annotations

import math

import numpy as np

__all__ = ["NO_CONTACT", "ball_tip_heights"]

NO_CONTACT = -np.inf

#: A triangle whose projection is thinner than this cannot carry a contact: it is a wall seen edge-on.
_MIN_NZ = 1e-3


def _edge_candidates(p0: np.ndarray, p1: np.ndarray, xs: np.ndarray, ys: np.ndarray, radius: float) -> np.ndarray:
    """``qz + sqrt(R^2 - d^2)`` maximised over the segment, for a block of cells."""
    ex, ey = float(p1[0] - p0[0]), float(p1[1] - p0[1])
    ez = float(p1[2] - p0[2])
    horizontal = math.hypot(ex, ey)
    # Cells to the segment: s(t) = |proj0 + t e - c|, z(t) = z0 + t ez.
    gx = xs - float(p0[0])
    gy = ys - float(p0[1])
    if horizontal <= 1e-12:
        distance = np.hypot(gx, gy)
        with np.errstate(invalid="ignore"):
            return np.where(
                distance <= radius, float(p0[2]) + np.sqrt(np.maximum(radius**2 - distance**2, 0.0)), NO_CONTACT
            )
    # Closest parameter for the distance term (t_s) and the optimum of the whole expression (t_star).
    t_closest = (gx * ex + gy * ey) / (horizontal * horizontal)
    # g(t) = z0 + t ez + sqrt(R^2 - s(t)^2), s(t) = |p0 + t e - c|
    # g'(t) = ez - (s/dt) * (s / sqrt(R^2 - s^2)) ; the optimum sits where s = ez*R/hypot(ez, horizontal)
    denom = math.hypot(ez, horizontal)
    s_star = 0.0 if denom <= 1e-12 else abs(ez) * radius / denom
    # Distance along the edge from the closest point: s(t)^2 = s_min^2 + horizontal^2 (t - t_closest)^2
    s_min = np.hypot(gx - t_closest * ex, gy - t_closest * ey)
    offset = np.sqrt(np.maximum(s_star**2 - s_min**2, 0.0)) / horizontal
    best = np.full(gx.shape, NO_CONTACT, dtype=np.float64)
    for t in (t_closest - offset, t_closest + offset, np.zeros_like(gx), np.ones_like(gx)):
        clipped = np.clip(t, 0.0, 1.0)
        px = float(p0[0]) + clipped * ex
        py = float(p0[1]) + clipped * ey
        pz = float(p0[2]) + clipped * ez
        distance = np.hypot(xs - px, ys - py)
        with np.errstate(invalid="ignore"):
            value = np.where(distance <= radius, pz + np.sqrt(np.maximum(radius**2 - distance**2, 0.0)), NO_CONTACT)
        np.maximum(best, value, out=best)
    return best


def _face_candidates(
    a: np.ndarray, b: np.ndarray, c: np.ndarray, xs: np.ndarray, ys: np.ndarray, radius: float
) -> np.ndarray:
    """Contact on the triangle's interior: the cell offset along the plane gradient."""
    normal = np.cross(b - a, c - a)
    nz = float(normal[2])
    if nz <= 1e-12:
        return np.full(xs.shape, NO_CONTACT, dtype=np.float64)
    # Plane z = a_z + mx (x - a_x) + my (y - a_y)
    mx = -float(normal[0]) / nz
    my = -float(normal[1]) / nz
    gradient = math.hypot(mx, my)
    reach = radius / math.sqrt(1.0 + gradient * gradient)
    qx = xs + reach * mx
    qy = ys + reach * my
    # Is the contact inside the triangle? Barycentric test in XY.
    denominator = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(denominator) < 1e-12:
        return np.full(xs.shape, NO_CONTACT, dtype=np.float64)
    l1 = ((b[1] - c[1]) * (qx - c[0]) + (c[0] - b[0]) * (qy - c[1])) / denominator
    l2 = ((c[1] - a[1]) * (qx - c[0]) + (a[0] - c[0]) * (qy - c[1])) / denominator
    l3 = 1.0 - l1 - l2
    inside = (l1 >= -1e-9) & (l2 >= -1e-9) & (l3 >= -1e-9)
    qz = float(a[2]) + mx * (qx - float(a[0])) + my * (qy - float(a[1]))
    value = np.where(inside, qz + reach, NO_CONTACT)
    return value


def ball_tip_heights(
    triangles: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    radius_mm: float,
) -> np.ndarray:
    """Exact tool-tip height of a ball over the surface, on the grid ``meshgrid(x, y)``.

    ``-inf`` where the ball cannot touch anything within its radius. The value is the *tip*, i.e. the
    centre minus the radius: the number a `Move` carries everywhere in this codebase.
    """
    if radius_mm <= 0.0:
        raise ValueError("radius_mm must be positive")
    tips = np.full((y.size, x.size), NO_CONTACT, dtype=np.float64)
    if len(triangles) == 0:
        return tips
    for a, b, c in triangles:
        a = np.asarray(a, dtype=np.float64)
        b = np.asarray(b, dtype=np.float64)
        c = np.asarray(c, dtype=np.float64)
        normal = np.cross(b - a, c - a)
        length = float(np.linalg.norm(normal))
        if length <= 1e-12 or float(normal[2]) / length < _MIN_NZ:
            continue
        low_x = min(a[0], b[0], c[0]) - radius_mm
        low_y = min(a[1], b[1], c[1]) - radius_mm
        high_x = max(a[0], b[0], c[0]) + radius_mm
        high_y = max(a[1], b[1], c[1]) + radius_mm
        i0 = max(0, int(np.searchsorted(x, low_x)) - 1)
        i1 = min(x.size, int(np.searchsorted(x, high_x)) + 1)
        j0 = max(0, int(np.searchsorted(y, low_y)) - 1)
        j1 = min(y.size, int(np.searchsorted(y, high_y)) + 1)
        if i0 >= i1 or j0 >= j1:
            continue
        xx, yy = np.meshgrid(x[i0:i1], y[j0:j1])
        best = _face_candidates(a, b, c, xx, yy, radius_mm)
        for p0, p1 in ((a, b), (b, c), (c, a)):
            np.maximum(best, _edge_candidates(p0, p1, xx, yy, radius_mm), out=best)
        for vertex in (a, b, c):
            distance = np.hypot(xx - float(vertex[0]), yy - float(vertex[1]))
            with np.errstate(invalid="ignore"):
                point = np.where(
                    distance <= radius_mm,
                    float(vertex[2]) + np.sqrt(np.maximum(radius_mm**2 - distance**2, 0.0)),
                    NO_CONTACT,
                )
            np.maximum(best, point, out=best)
        region = tips[j0:j1, i0:i1]
        np.maximum(region, best - radius_mm, out=region)
    return tips
