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

__all__ = [
    "HeightGrid",
    "erode_region",
    "coverage_mask",
    "height_grid",
    "part_heights",
    "slanted_triangles",
    "slope",
    "under_overhang",
]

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


def erode_region(mask: np.ndarray, cells: int) -> np.ndarray:
    """Shrink a region by ``cells`` in every direction (disk, not square).

    A ball of radius R covers R around its axis: the last *path* cell of a region still cuts R outside it.
    Keeping the path R inside — eroding the region by R — is what makes a pass "confined" instead of
    "confined plus a radius". The band left over belongs to the trim.
    """
    if cells < 1:
        return mask.copy()
    grown = mask.copy()
    size = 2 * cells + 1
    offsets = []
    for step_v in range(-cells, cells + 1):
        for step_u in range(-cells, cells + 1):
            if step_u * step_u + step_v * step_v <= cells * cells:
                offsets.append((step_u, step_v))
    del size
    # A cell survives only if the whole disk around it belongs to the region.
    kept = mask.copy()
    for step_u, step_v in offsets:
        shifted = np.zeros_like(mask)
        source_rows = slice(max(0, -step_v), mask.shape[0] - max(0, step_v))
        target_rows = slice(max(0, step_v), mask.shape[0] - max(0, -step_v))
        source_cols = slice(max(0, -step_u), mask.shape[1] - max(0, step_u))
        target_cols = slice(max(0, step_u), mask.shape[1] - max(0, -step_u))
        shifted[target_rows, target_cols] = mask[source_rows, source_cols]
        kept &= shifted
    del grown
    return kept


def _triangle_angle_deg(normal: np.ndarray) -> float:
    """Angle of a face from the horizontal, in degrees (0 flat, 90 vertical)."""
    length = float(np.linalg.norm(normal))
    if length <= 1e-12:
        return 90.0
    return math.degrees(math.atan2(math.hypot(float(normal[0]), float(normal[1])), abs(float(normal[2]))))


def slanted_triangles(
    body: PartBody | PartModel,
    *,
    min_deg: float = 20.0,
    max_deg: float = 60.0,
) -> np.ndarray:
    """The triangles whose face is *slanted*: the ones a ball has to finish and the only ones.

    The classification comes from the mesh normals, not from the gradient of a height field: on a 0.5 mm grid
    a vertical wall reads as a gradient of 26 and slips under any threshold that is supposed to exclude it.
    """
    bodies = body.bodies if isinstance(body, PartModel) else (body,)
    picked: list[np.ndarray] = []
    for item in bodies:
        positions = np.asarray(item.positions, dtype=np.float64)
        triangles = np.asarray(item.triangles, dtype=np.int64)
        if triangles.size == 0:
            continue
        corner = positions[triangles]
        for index in range(corner.shape[0]):
            a, b, c = corner[index, 0], corner[index, 1], corner[index, 2]
            normal = np.cross(b - a, c - a)
            angle = _triangle_angle_deg(normal)
            if min_deg <= angle <= max_deg and float(normal[2]) > 0.0:
                picked.append(corner[index])
    return np.asarray(picked).reshape(-1, 3, 3) if picked else np.empty((0, 3, 3))


def coverage_mask(triangles: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Cells whose centre falls inside the XY projection of any triangle."""
    mask = np.zeros((y.size, x.size), dtype=bool)
    if len(triangles) == 0:
        return mask
    for triangle in triangles:
        a, b, c = triangle[0], triangle[1], triangle[2]
        low_x, high_x = min(a[0], b[0], c[0]), max(a[0], b[0], c[0])
        low_y, high_y = min(a[1], b[1], c[1]), max(a[1], b[1], c[1])
        i0 = max(0, int(np.searchsorted(x, low_x)) - 1)
        i1 = min(x.size, int(np.searchsorted(x, high_x)) + 1)
        j0 = max(0, int(np.searchsorted(y, low_y)) - 1)
        j1 = min(y.size, int(np.searchsorted(y, high_y)) + 1)
        if i0 >= i1 or j0 >= j1:
            continue
        xx, yy = np.meshgrid(x[i0:i1], y[j0:j1])
        denominator = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(denominator) < 1e-12:
            # Edge-on triangle: it has no projection to speak of; its area is a line.
            continue
        l1 = ((b[1] - c[1]) * (xx - c[0]) + (c[0] - b[0]) * (yy - c[1])) / denominator
        l2 = ((c[1] - a[1]) * (xx - c[0]) + (a[0] - c[0]) * (yy - c[1])) / denominator
        l3 = 1.0 - l1 - l2
        inside = (l1 >= -1e-9) & (l2 >= -1e-9) & (l3 >= -1e-9)
        mask[j0:j1, i0:i1] |= inside
    return mask


def under_overhang(
    tips: np.ndarray,
    heights: np.ndarray,
    radius_mm: float,
    resolution_mm: float,
    *,
    cusp_mm: float = 0.02,
) -> np.ndarray:
    """Cells where the ball's **body** would cut a face above it.

    The ball covers a dome, not a cylinder: with its tip at ``tips`` the surface of the sphere is
    ``tips + R - sqrt(R^2 - d^2)`` at a horizontal distance ``d`` from the axis. A neighbour higher than that
    is material the body would cut — and that is the gouge at the top of a slanted face, where the ball sits
    low and its upper half reaches into the wall beside it. Using the *exact* tip (rather than the surface
    height) is what keeps a slope from blocking itself: the tip already accounts for the slope it follows.
    """
    if radius_mm <= 0.0 or resolution_mm <= 0.0:
        raise ValueError("radius_mm and resolution_mm must be positive")
    field = np.where(np.isfinite(heights), heights, -np.inf)
    blocked = np.zeros(heights.shape, dtype=bool)
    reach = int(math.floor(radius_mm / resolution_mm))
    for step_v in range(-reach, reach + 1):
        for step_u in range(-reach, reach + 1):
            distance = math.hypot(step_u, step_v) * resolution_mm
            if distance <= 0.0 or distance > radius_mm:
                continue
            dome = tips + radius_mm - math.sqrt(max(radius_mm * radius_mm - distance * distance, 0.0))
            moved = np.full_like(field, -np.inf)
            source_rows = slice(max(0, -step_v), field.shape[0] - max(0, step_v))
            target_rows = slice(max(0, step_v), field.shape[0] - max(0, -step_v))
            source_cols = slice(max(0, -step_u), field.shape[1] - max(0, step_u))
            target_cols = slice(max(0, step_u), field.shape[1] - max(0, -step_u))
            moved[target_rows, target_cols] = field[source_rows, source_cols]
            blocked |= moved > dome + cusp_mm
    return blocked
