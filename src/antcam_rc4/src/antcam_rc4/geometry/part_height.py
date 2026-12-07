"""Height of a part over a grid: the surface a drop-cutter needs (finishing engine, step 1).

The finishing pass for slanted and curved faces asks one question per column: *where is the part*. The
answer is a Z-buffer of the tessellation, rasterised triangle by triangle — the same surface the kernel
shows, without a second geometric model.

Rasterising by triangle (not by column) is what keeps it cheap: each triangle touches a handful of cells,
so the cost is proportional to the covered area, not to ``cells x triangles``.
"""

from __future__ import annotations

import math

import numpy as np

from antcam_rc4.geometry.step import PartBody, PartModel

__all__ = ["HeightGrid", "height_grid", "part_heights", "slope"]

#: Cells with no triangle above them keep this height: below any stock, so a query can tell "no part".
NO_PART = -np.inf


class HeightGrid:
    """A regular grid of part heights: ``heights[j, i]`` is the surface over ``(x[i], y[j])``."""

    __slots__ = ("_h", "_x", "_y")

    def __init__(self, x: np.ndarray, y: np.ndarray, heights: np.ndarray) -> None:
        if heights.shape != (y.size, x.size):
            raise ValueError("heights must be shaped (len(y), len(x))")
        self._x = np.asarray(x, dtype=np.float64)
        self._y = np.asarray(y, dtype=np.float64)
        self._h = np.asarray(heights, dtype=np.float64)

    @property
    def x(self) -> np.ndarray:
        return self._x

    @property
    def y(self) -> np.ndarray:
        return self._y

    @property
    def heights(self) -> np.ndarray:
        return self._h

    @property
    def shape(self) -> tuple[int, int]:
        return self._h.shape

    @property
    def resolution_mm(self) -> float:
        return float(self._x[1] - self._x[0]) if self._x.size > 1 else 0.0

    def at(self, x: float, y: float) -> float:
        """Height in the cell nearest to ``(x, y)``; ``-inf`` where the part has no material."""
        i = int(np.argmin(np.abs(self._x - x)))
        j = int(np.argmin(np.abs(self._y - y)))
        return float(self._h[j, i])

    def slope(self) -> np.ndarray:
        """Magnitude of the height gradient, in mm/mm (0 on a flat face, large on a wall)."""
        return slope(self._h, self.resolution_mm)


def slope(heights: np.ndarray, resolution_mm: float) -> np.ndarray:
    """Gradient magnitude of a height field; ``nan`` where there is no surface."""
    if resolution_mm <= 0.0:
        raise ValueError("resolution_mm must be positive")
    h = np.asarray(heights, dtype=np.float64)
    material = np.isfinite(h)
    filled = np.where(material, h, np.nan)
    gy, gx = np.gradient(filled, resolution_mm, resolution_mm)
    magnitude = np.hypot(np.nan_to_num(gx), np.nan_to_num(gy))
    magnitude[~material] = np.nan
    return magnitude


def _rasterise(triangles: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Z-buffer of the triangles over the grid centres (max surface wins)."""
    heights = np.full((y.size, x.size), NO_PART, dtype=np.float64)
    if triangles.size == 0:
        return heights
    x0, x1 = float(x[0]), float(x[-1])
    y0, y1 = float(y[0]), float(y[-1])
    dx = float(x[1] - x[0]) if x.size > 1 else 1.0
    dy = float(y[1] - y[0]) if y.size > 1 else 1.0
    for a, b, c in triangles:
        # Only an *upward* facing triangle defines the top surface of the part. A vertical wall projects to a
        # line (its interpolation produced phantom surfaces between top and floor) and the bottom face
        # defines heights where the part has no top at all: inside a hole, or outside the plate.
        normal = np.cross(b - a, c - a)
        length = float(np.linalg.norm(normal))
        if length <= 1e-12 or float(normal[2]) / length < 1e-3:
            continue
        min_x = min(a[0], b[0], c[0])
        max_x = max(a[0], b[0], c[0])
        min_y = min(a[1], b[1], c[1])
        max_y = max(a[1], b[1], c[1])
        if max_x < x0 - dx or min_x > x1 + dx or max_y < y0 - dy or min_y > y1 + dy:
            continue
        i0 = max(0, int(math.floor((min_x - x0) / dx)) - 1)
        i1 = min(x.size - 1, int(math.ceil((max_x - x0) / dx)) + 1)
        j0 = max(0, int(math.floor((min_y - y0) / dy)) - 1)
        j1 = min(y.size - 1, int(math.ceil((max_y - y0) / dy)) + 1)
        if i0 > i1 or j0 > j1:
            continue
        xs = x[i0 : i1 + 1]
        ys = y[j0 : j1 + 1]
        gx, gy = np.meshgrid(xs, ys)
        # Barycentric coordinates in the XY projection.
        denominator = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(denominator) < 1e-12:
            continue
        l1 = ((b[1] - c[1]) * (gx - c[0]) + (c[0] - b[0]) * (gy - c[1])) / denominator
        l2 = ((c[1] - a[1]) * (gx - c[0]) + (a[0] - c[0]) * (gy - c[1])) / denominator
        l3 = 1.0 - l1 - l2
        inside = (l1 >= -1e-9) & (l2 >= -1e-9) & (l3 >= -1e-9)
        if not inside.any():
            continue
        z = l1 * a[2] + l2 * b[2] + l3 * c[2]
        block = heights[j0 : j1 + 1, i0 : i1 + 1]
        np.maximum(block, np.where(inside, z, NO_PART), out=block)
    return heights


def height_grid(
    body: PartBody | PartModel,
    *,
    resolution_mm: float,
    margin_mm: float = 0.0,
) -> HeightGrid:
    """Rasterise the body's surface over a grid of ``resolution_mm`` (with an optional margin)."""
    if resolution_mm <= 0.0:
        raise ValueError("resolution_mm must be positive")
    if margin_mm < 0.0:
        raise ValueError("margin_mm must not be negative")
    bodies = body.bodies if isinstance(body, PartModel) else (body,)
    low = np.array([min(b.bbox_min[0] for b in bodies), min(b.bbox_min[1] for b in bodies)]) - margin_mm
    high = np.array([max(b.bbox_max[0] for b in bodies), max(b.bbox_max[1] for b in bodies)]) + margin_mm
    nx = max(2, int(math.ceil((high[0] - low[0]) / resolution_mm)) + 1)
    ny = max(2, int(math.ceil((high[1] - low[1]) / resolution_mm)) + 1)
    x = low[0] + np.arange(nx, dtype=np.float64) * resolution_mm
    y = low[1] + np.arange(ny, dtype=np.float64) * resolution_mm
    heights = np.full((ny, nx), NO_PART, dtype=np.float64)
    for item in bodies:
        positions = np.asarray(item.positions, dtype=np.float64)
        triangles = np.asarray(item.triangles, dtype=np.int64)
        if triangles.size == 0:
            continue
        np.maximum(heights, _rasterise(positions[triangles], x, y), out=heights)
    return HeightGrid(x, y, heights)


def part_heights(model: PartModel, *, resolution_mm: float, margin_mm: float = 0.0) -> HeightGrid:
    """The whole model's surface: every body rasterised, the highest one wins."""
    return height_grid(model, resolution_mm=resolution_mm, margin_mm=margin_mm)
