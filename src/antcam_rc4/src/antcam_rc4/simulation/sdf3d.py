"""3D signed-distance-field material engine (CSG subtraction, no per-cell objects).

The workpiece is a regular grid of signed distances (negative = inside material). The stock is a
box; each tool position subtracts the tool's swept volume via ``sdf = max(sdf, -tool_sdf)``. The
grid is rendered by extracting a triangle mesh (marching cubes, ``ui/sdf_viewer.py``) or by GPU
sphere tracing.

This is the "engine" representation the graphics-verifier papers describe (SDF / image-space CSG):
smooth curved surfaces, real volume, and trivially parallel on the GPU.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from antcam_rc4.simulation.contracts import Move, StockBounds
from antcam_rc4.simulation.profiles import RevolvedToolProfile

__all__ = [
    "DenseField",
    "GridLike",
    "grid_mapping",
    "ValueGridLike",
    "SdfGrid",
    "carve_cell_box",
    "box_sdf",
    "material_distance_sampler",
    "carve_moves",
    "carve_segments",
    "carve_stages",
    "segment_array",
    "stamp_array",
    "removal_radius_mm",
    "tool_segment_sdf",
    "tool_sdf",
]


def grid_mapping(
    bounds: StockBounds, resolution_mm: float, margin_mm: float | None = None
) -> tuple[float, tuple[float, float, float], int, int, int]:
    """``(margin, min_corner, nx, ny, nz)`` of the grid over ``bounds`` at ``resolution_mm``.

    The mapping both engines use, and the only way to ask "how big would this grid be" without
    allocating it: the backend decides dense vs narrow band from these numbers, and building a dense
    field just to read its shape would be the very cost the decision is about.
    """
    margin = float(margin_mm if margin_mm is not None else 2.0 * resolution_mm)
    min_corner = (bounds.min_x - margin, bounds.min_y - margin, bounds.bottom_z - margin)
    width = bounds.width_x + 2.0 * margin
    height = bounds.width_y + 2.0 * margin
    depth = bounds.height_z + 2.0 * margin
    nx = max(1, int(np.ceil(width / resolution_mm)))
    ny = max(1, int(np.ceil(height / resolution_mm)))
    nz = max(1, int(np.ceil(depth / resolution_mm)))
    return margin, min_corner, nx, ny, nz


class GridLike(Protocol):
    """Geometry a carving kernel needs: the same mapping in the dense and in the narrow-band engine.

    The members are read-only properties so that a frozen view (`backends/sdf.py:_DenseView`) counts
    as a grid: nothing here writes to the grid.
    """

    @property
    def resolution_mm(self) -> float: ...

    @property
    def bounds(self) -> StockBounds: ...

    @property
    def min_corner(self) -> tuple[float, float, float]: ...

    @property
    def nx(self) -> int: ...

    @property
    def ny(self) -> int: ...

    @property
    def nz(self) -> int: ...

    def sample(self, points: np.ndarray) -> np.ndarray:
        """Field value at world points ``(N, 3)``."""
        ...


@dataclass(frozen=True, slots=True)
class DenseField:
    """A materialized field with the grid mapping: the object ``ValueGridLike`` describes.

    Used where a check is inherently grid-wide (rest map, distance transform) and by the coarse top of
    the narrow-band pyramid, which is small enough to keep dense.
    """

    bounds: StockBounds
    resolution_mm: float
    margin_mm: float
    min_corner: tuple[float, float, float]
    nx: int
    ny: int
    nz: int
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    values: np.ndarray

    @classmethod
    def from_grid(cls, grid: ValueGridLike) -> DenseField:
        """The same mapping, with the values already in memory."""
        return cls(
            bounds=grid.bounds,
            resolution_mm=grid.resolution_mm,
            margin_mm=2.0 * grid.resolution_mm,
            min_corner=grid.min_corner,
            nx=grid.nx,
            ny=grid.ny,
            nz=grid.nz,
            x=grid.x,
            y=grid.y,
            z=grid.z,
            values=grid.values,
        )


class ValueGridLike(Protocol):
    """Grid whose cells are readable at once: the checks that are inherently grid-wide need this.

    The narrow-band engine (`simulation/banded.py`) does not keep a dense array; where a check needs
    one, the caller materializes it explicitly (and decides whether the memory is acceptable) —
    ``backends/sdf.py:_DenseView`` is that materialized view.

    Deliberately *not* a ``GridLike``: a dense view is a data holder for the transform, it does not
    carve and does not sample trilinearly.
    """

    @property
    def resolution_mm(self) -> float: ...

    @property
    def bounds(self) -> StockBounds: ...

    @property
    def nx(self) -> int: ...

    @property
    def ny(self) -> int: ...

    @property
    def nz(self) -> int: ...

    @property
    def min_corner(self) -> tuple[float, float, float]: ...

    @property
    def x(self) -> np.ndarray: ...

    @property
    def y(self) -> np.ndarray: ...

    @property
    def z(self) -> np.ndarray: ...

    @property
    def values(self) -> np.ndarray: ...


class SdfGrid:
    """A regular 3D grid of signed distances plus its world-space mapping."""

    def __init__(self, bounds: StockBounds, resolution_mm: float, margin_mm: float | None = None) -> None:
        self.bounds = bounds
        self.resolution_mm = float(resolution_mm)
        self.margin_mm = float(margin_mm if margin_mm is not None else 2.0 * resolution_mm)
        self.min_corner = (
            bounds.min_x - self.margin_mm,
            bounds.min_y - self.margin_mm,
            bounds.bottom_z - self.margin_mm,
        )
        width = bounds.width_x + 2.0 * self.margin_mm
        height = bounds.width_y + 2.0 * self.margin_mm
        depth = bounds.height_z + 2.0 * self.margin_mm
        self.nx = max(1, int(np.ceil(width / resolution_mm)))
        self.ny = max(1, int(np.ceil(height / resolution_mm)))
        self.nz = max(1, int(np.ceil(depth / resolution_mm)))
        xs = self.min_corner[0] + (np.arange(self.nx) + 0.5) * resolution_mm
        ys = self.min_corner[1] + (np.arange(self.ny) + 0.5) * resolution_mm
        zs = self.min_corner[2] + (np.arange(self.nz) + 0.5) * resolution_mm
        self.x, self.y, self.z = xs, ys, zs
        self.values = box_sdf(*np.meshgrid(xs, ys, zs, indexing="ij"), bounds).astype(np.float32)

    def sample(self, points: np.ndarray) -> np.ndarray:
        """Field value at world points ``(N, 3)``, with the same definition as the GPU sampler.

        Trilinear inside the grid; outside, the distance to the grid box takes over (a valid lower
        bound that keeps the field continuous across the boundary). Used by the collision, gouge
        and engagement checks, which need point queries rather than whole voxel slabs.
        """
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        dims = np.array([self.nx, self.ny, self.nz], dtype=np.int64)
        grid = (pts - np.asarray(self.min_corner, dtype=np.float64)) / self.resolution_mm - 0.5
        base = np.floor(grid).astype(np.int64)
        frac = grid - base
        total = np.zeros(pts.shape[0], dtype=np.float64)
        for corner_z in (0, 1):
            weight_z = frac[:, 2] if corner_z else 1.0 - frac[:, 2]
            for corner_y in (0, 1):
                weight_y = weight_z * (frac[:, 1] if corner_y else 1.0 - frac[:, 1])
                for corner_x in (0, 1):
                    weight_x = weight_y * (frac[:, 0] if corner_x else 1.0 - frac[:, 0])
                    index = np.clip(base + (corner_x, corner_y, corner_z), 0, dims - 1)
                    total += weight_x * self.values[index[:, 0], index[:, 1], index[:, 2]]
        centre = np.asarray(self.min_corner, dtype=np.float64) + 0.5 * dims * self.resolution_mm
        half = 0.5 * dims * self.resolution_mm
        box = np.abs(pts - centre) - half
        outside = np.linalg.norm(np.maximum(box, 0.0), axis=1) + np.minimum(np.max(box, axis=1), 0.0)
        return np.where(outside > 0.0, np.maximum(total, outside), total)


def box_sdf(x: np.ndarray, y: np.ndarray, z: np.ndarray, bounds: StockBounds) -> np.ndarray:
    """Exact signed distance to an axis-aligned box, negative inside."""
    cx = (bounds.min_x + bounds.max_x) * 0.5
    cy = (bounds.min_y + bounds.max_y) * 0.5
    cz = (bounds.bottom_z + bounds.top_z) * 0.5
    qx = np.abs(x - cx) - bounds.width_x * 0.5
    qy = np.abs(y - cy) - bounds.width_y * 0.5
    qz = np.abs(z - cz) - bounds.height_z * 0.5
    outside = np.sqrt(np.maximum(qx, 0.0) ** 2 + np.maximum(qy, 0.0) ** 2 + np.maximum(qz, 0.0) ** 2)
    inside = np.minimum(np.maximum(qx, np.maximum(qy, qz)), 0.0)
    return outside + inside


def _combine(d_a: np.ndarray, d_b: np.ndarray) -> np.ndarray:
    """Exact distance for ``inside = a and b`` given the two member distances (CSG intersection)."""
    inside = np.maximum(d_a, d_b)
    outside = np.sqrt(np.maximum(d_a, 0.0) ** 2 + np.maximum(d_b, 0.0) ** 2)
    return np.where(inside > 0.0, outside, inside)


def _profile_sdf(radial: np.ndarray, dz: np.ndarray, tool: RevolvedToolProfile) -> np.ndarray:
    """Signed distance to the volume the cutter removes, at radius ``radial`` and height ``dz``.

    The volume is the **tool body**: the bottom profile, then a cylinder of ``radius_mm`` up the
    shank, and nothing above ``flute_length_mm`` (there the tool is not cutting any more). Capping
    the body at the shank radius is what keeps a 30° V-bit from removing a cone wider than its own
    shank 20 mm above the tip.
    """
    radius = float(tool.radius_mm)
    above = -dz  # negative above the tip: the body starts there

    if tool.kind == "flat":
        body = _combine(radial - radius, above)

    elif tool.kind == "ball":
        ball = _combine(np.sqrt(radial**2 + (dz - radius) ** 2) - radius, above)
        # Above the equator the cutter is the shank: same radius, up to the end of the flutes.
        shank = _combine(radial - radius, radius - dz)
        body = np.minimum(ball, shank)

    elif tool.kind == "bull":
        corner = float(tool.corner_radius_mm)
        flat_radius = max(0.0, radius - corner)
        bottom = _combine(radial - flat_radius, above)
        torus = np.sqrt((radial - flat_radius) ** 2 + (dz - corner) ** 2) - corner
        shank = _combine(radial - radius, corner - dz)
        body = np.minimum(np.minimum(bottom, _combine(torus, above)), shank)

    else:  # vbit / drill: cone with a (possibly flat) tip, then the shank
        half_angle = (
            float(tool.v_angle_deg or 60.0) * 0.5 if tool.kind == "vbit" else float(tool.drill_point_angle_deg) * 0.5
        )
        k = float(np.tan(np.radians(half_angle)))
        tip_radius = float(tool.tip_diameter_mm) * 0.5 if tool.kind == "vbit" else 0.0
        cone = (radial - tip_radius - k * dz) / float(np.sqrt(1.0 + k * k))
        # The cone stops where it reaches the shank diameter: above that the body is the cylinder.
        cone_height = (radius - tip_radius) / k if k > 0.0 else 0.0
        cone_part = _combine(_combine(cone, above), dz - cone_height)
        shank = _combine(radial - radius, cone_height - dz)
        body = np.minimum(cone_part, shank)

    if tool.flute_length_mm is not None:
        body = np.maximum(body, dz - float(tool.flute_length_mm))
    return body


def tool_sdf(
    x: np.ndarray,
    y: np.ndarray,
    z: np.ndarray,
    tool: RevolvedToolProfile,
    cx: float,
    cy: float,
    tip_z: float,
    top_z: float,
) -> np.ndarray:
    """Signed distance to the tool solid at one position (negative inside the removed volume)."""
    return _profile_sdf(np.hypot(x - cx, y - cy), z - tip_z, tool)


def _segment_distance(
    x: np.ndarray,
    y: np.ndarray,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> np.ndarray:
    """Distance in XY from each point to the segment (0, 0)-(1, 1) style projection."""
    abx = x1 - x0
    aby = y1 - y0
    denominator = abx * abx + aby * aby
    if denominator <= 1e-18:
        return np.hypot(x - x0, y - y0)
    t = np.clip(((x - x0) * abx + (y - y0) * aby) / denominator, 0.0, 1.0)
    return np.hypot(x - (x0 + t * abx), y - (y0 + t * aby))


def tool_segment_sdf(
    x: np.ndarray,
    y: np.ndarray,
    z: np.ndarray,
    tool: RevolvedToolProfile,
    segment: tuple[float, float, float, float, float],
    top_z: float,
) -> np.ndarray:
    """Signed distance to the volume swept by the tool along one straight XY segment.

    For a solid of revolution around a vertical axis, translating the tool along a horizontal
    segment gives a swept solid whose distance at ``p`` is the profile evaluated at the radial
    distance from ``p`` to the segment: this is the exact swept volume, so consecutive segments
    join without scallops (unlike discrete stamp positions).
    """
    x0, y0, x1, y1, tip_z = segment
    radial = _segment_distance(x, y, x0, y0, x1, y1)
    return _profile_sdf(radial, z - tip_z, tool)


def material_distance_sampler(grid: ValueGridLike):
    """Point query for the *true* signed distance to the material (voxel-quantized).

    The carved field is a max-CSG lower bound, which is what the renderer wants but not what a
    clearance needs: its magnitude in air is not the distance to the material (a shank standing 8 mm
    above the floor reads 1.7 mm, the distance to the swept volume it is sitting in). A Euclidean
    distance transform of the occupancy mask gives the real distance, symmetric inside and outside,
    accurate to a voxel; sample it trilinearly.

    Cost: two transforms over the grid, ~O(voxels) and two float32 arrays of the grid size. Build it
    once per material state (a verification step), not per move.

    Returns a callable ``(N, 3) -> (N,)`` like ``SdfGrid.sample``.
    """
    from scipy import ndimage

    material = grid.values < 0.0
    outside = ndimage.distance_transform_edt(~material, sampling=grid.resolution_mm)
    inside = ndimage.distance_transform_edt(material, sampling=grid.resolution_mm)
    field = (outside - inside).astype(np.float32)
    origin = np.asarray(grid.min_corner, dtype=np.float64)
    shape = np.array([grid.nx, grid.ny, grid.nz], dtype=np.int64)
    resolution = float(grid.resolution_mm)

    def sample(points: np.ndarray) -> np.ndarray:
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        grid_coords = (pts - origin) / resolution - 0.5
        base = np.floor(grid_coords).astype(np.int64)
        frac = grid_coords - base
        total = np.zeros(pts.shape[0], dtype=np.float64)
        for corner_z in (0, 1):
            weight_z = frac[:, 2] if corner_z else 1.0 - frac[:, 2]
            for corner_y in (0, 1):
                weight_y = weight_z * (frac[:, 1] if corner_y else 1.0 - frac[:, 1])
                for corner_x in (0, 1):
                    weight_x = weight_y * (frac[:, 0] if corner_x else 1.0 - frac[:, 0])
                    index = np.clip(base + (corner_x, corner_y, corner_z), 0, shape - 1)
                    total += weight_x * field[index[:, 0], index[:, 1], index[:, 2]]
        return total

    return sample


def removal_radius_mm(tool: RevolvedToolProfile, tip_z: float, top_z: float) -> float:
    """Largest radius the cutter removes at the stock top (the shank radius, or the cone's).

    The bounding box of a stamp (here and in the GPU compute shader, `_footprint_radius`) must use
    this and not `radius_mm`: the cone of a V-bit or a drill is wider than the shank.
    """
    radius = float(tool.radius_mm)
    if tool.kind not in {"vbit", "drill"}:
        return radius
    half = (tool.v_angle_deg or 60.0) * 0.5 if tool.kind == "vbit" else tool.drill_point_angle_deg * 0.5
    tan_half = float(np.tan(np.radians(half)))
    tip_radius = float(tool.tip_diameter_mm) * 0.5 if tool.kind == "vbit" else 0.0
    return max(radius, tip_radius + tan_half * max(0.0, top_z - tip_z))


def carve_cell_box(
    grid: GridLike,
    tool: RevolvedToolProfile,
    *,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    tip_z: float,
) -> tuple[int, int, int, int, int, int] | None:
    """Cell index box a stamp/sweep can touch, or ``None`` when it falls outside the grid.

    One implementation for both engines (`SdfGrid` and the narrow-band `BandedGrid`) and for both
    primitive kinds: the box is the tool footprint grown by two voxels and the swept span, from four
    voxels below the tip up to the stock top. Sharing it is what keeps the sparse engine from drifting
    away from the dense one (the CPU/GPU pair already learned that lesson, see ``PLAN_SDF_NEXT.md``).
    """
    res = grid.resolution_mm
    radius = removal_radius_mm(tool, float(tip_z), grid.bounds.top_z) + 2.0 * res
    ix0 = max(0, int(np.floor((min(x0, x1) - radius - grid.min_corner[0]) / res)))
    ix1 = min(grid.nx, int(np.ceil((max(x0, x1) + radius - grid.min_corner[0]) / res)) + 1)
    iy0 = max(0, int(np.floor((min(y0, y1) - radius - grid.min_corner[1]) / res)))
    iy1 = min(grid.ny, int(np.ceil((max(y0, y1) + radius - grid.min_corner[1]) / res)) + 1)
    iz0 = max(0, int(np.floor((float(tip_z) - 4.0 * res - grid.min_corner[2]) / res)))
    iz1 = min(grid.nz, int(np.ceil((grid.bounds.top_z - grid.min_corner[2]) / res)) + 1)
    if ix0 >= ix1 or iy0 >= iy1 or iz0 >= iz1:
        return None
    return ix0, ix1, iy0, iy1, iz0, iz1


def _stamp(grid: SdfGrid, tool: RevolvedToolProfile, cx: float, cy: float, tip_z: float) -> None:
    """Subtract one tool stamp, touching only the voxels inside the tool's bounding box.

    The box carries a margin of two voxels and reaches four voxels below the tip, exactly like
    `SdfGrid`'s GPU counterpart (`ui/sdf_gpu_viewer._carve_range`): without it the voxels just outside
    the box keep the untouched stock distance while the ones inside are air, and the trilinear blend
    across that jump reported a *positive* penetration on every cut wall (seen as 14,75 mm on a
    tangent shank).
    """
    top_z = grid.bounds.top_z
    box = carve_cell_box(grid, tool, x0=cx, y0=cy, x1=cx, y1=cy, tip_z=tip_z)
    if box is None:
        return
    ix0, ix1, iy0, iy1, iz0, iz1 = box
    xx, yy, zz = np.meshgrid(grid.x[ix0:ix1], grid.y[iy0:iy1], grid.z[iz0:iz1], indexing="ij")
    removed = tool_sdf(xx, yy, zz, tool, cx, cy, tip_z, top_z)
    target = grid.values[ix0:ix1, iy0:iy1, iz0:iz1]
    grid.values[ix0:ix1, iy0:iy1, iz0:iz1] = np.maximum(target, -removed).astype(np.float32)


def _stamps(moves: tuple[Move, ...] | list[Move], step_mm: float) -> list[tuple[float, float, float]]:
    out: list[tuple[float, float, float]] = []
    for move in moves:
        if not move.is_cutting or move.length_mm <= 1e-12:
            continue
        samples = max(1, int(np.ceil(move.length_mm / step_mm)))
        for index in range(samples + 1):
            t = index / samples
            out.append(
                (
                    move.start[0] + (move.end[0] - move.start[0]) * t,
                    move.start[1] + (move.end[1] - move.start[1]) * t,
                    float(move.start[2]),
                )
            )
    return out


def stamp_array(
    moves: tuple[Move, ...] | list[Move],
    step_mm: float = 1.0,
) -> np.ndarray:
    """Vectorized tool stamp positions along the cut moves, as an (M, 3) float32 array.

    ``step_mm`` is the sampling interval along each move's XY length.
    """
    cutting = [move for move in moves if move.is_cutting and move.length_mm > 1e-12]
    if not cutting:
        return np.zeros((0, 3), dtype=np.float32)
    # The stamp height is the deepest point of the move, so a plunge carves down to its end.
    starts = np.array([(m.start[0], m.start[1], min(m.start[2], m.end[2])) for m in cutting], dtype=np.float64)
    ends = np.array([(m.end[0], m.end[1], min(m.start[2], m.end[2])) for m in cutting], dtype=np.float64)
    counts = np.maximum(1, np.ceil(np.hypot(ends[:, 0] - starts[:, 0], ends[:, 1] - starts[:, 1]) / step_mm)).astype(
        np.int64
    )
    pieces: list[np.ndarray] = []
    for index in range(len(starts)):
        count = int(counts[index])
        t = np.linspace(0.0, 1.0, count + 1)[:, None]
        pieces.append(starts[index] + (ends[index] - starts[index]) * t)
    return np.concatenate(pieces, axis=0).astype(np.float32)


def segment_array(
    moves: tuple[Move, ...] | list[Move],
    chunk_mm: float = 1.0,
) -> np.ndarray:
    """Split the cut moves into short segments: ``(M, 5)`` rows of ``(x0, y0, x1, y1, tip_z)``.

    Each row is the exact swept volume of that portion of the path, so carving consecutive rows
    reproduces the real machined surface with no scallops between samples. The height is the
    deepest point of the move (a plunge carves down to its end).
    """
    rows: list[list[float]] = []
    for move in moves:
        if not move.is_cutting or move.length_mm <= 1e-12:
            continue
        tip_z = float(min(move.start[2], move.end[2]))
        length = float(np.hypot(move.end[0] - move.start[0], move.end[1] - move.start[1]))
        count = max(1, int(np.ceil(length / chunk_mm)))
        for index in range(count):
            t0 = index / count
            t1 = (index + 1) / count
            rows.append(
                [
                    move.start[0] + (move.end[0] - move.start[0]) * t0,
                    move.start[1] + (move.end[1] - move.start[1]) * t0,
                    move.start[0] + (move.end[0] - move.start[0]) * t1,
                    move.start[1] + (move.end[1] - move.start[1]) * t1,
                    tip_z,
                ]
            )
    return np.asarray(rows, dtype=np.float32).reshape(-1, 5)


def carve_segments(
    grid: SdfGrid,
    moves: tuple[Move, ...] | list[Move],
    tool: RevolvedToolProfile,
    *,
    chunk_mm: float = 1.0,
) -> int:
    """Subtract the exact swept volume of each move, chunked as in the GPU engine.

    One primitive per ``chunk_mm`` of path, each the exact translation sweep (no scallops between
    samples), which is what the compute shader does with ``segment_array``. Returns the number of
    primitives, so the caller can budget the work.
    """
    segments = segment_array(moves, chunk_mm)
    if segments.size == 0:
        return 0
    for x0, y0, x1, y1, tip_z in segments:
        box = carve_cell_box(grid, tool, x0=float(x0), y0=float(y0), x1=float(x1), y1=float(y1), tip_z=float(tip_z))
        if box is None:
            continue
        ix0, ix1, iy0, iy1, iz0, iz1 = box
        xx, yy, zz = np.meshgrid(grid.x[ix0:ix1], grid.y[iy0:iy1], grid.z[iz0:iz1], indexing="ij")
        removed = tool_segment_sdf(
            xx, yy, zz, tool, (float(x0), float(y0), float(x1), float(y1), float(tip_z)), grid.bounds.top_z
        )
        target = grid.values[ix0:ix1, iy0:iy1, iz0:iz1]
        grid.values[ix0:ix1, iy0:iy1, iz0:iz1] = np.maximum(target, -removed).astype(np.float32)
    return int(segments.shape[0])


def carve_moves(
    grid: SdfGrid,
    moves: tuple[Move, ...] | list[Move],
    tool: RevolvedToolProfile,
    *,
    step_mm: float = 1.0,
) -> None:
    """Subtract every move's swept volume by stamping the tool at regular intervals."""
    for cx, cy, tip_z in _stamps(moves, step_mm):
        _stamp(grid, tool, cx, cy, tip_z)


def carve_stages(
    bounds: StockBounds,
    resolution_mm: float,
    moves: tuple[Move, ...] | list[Move],
    tool: RevolvedToolProfile,
    *,
    step_mm: float = 1.0,
    stages: int = 40,
) -> list[np.ndarray]:
    """Return SDF snapshots at increasing carve progress, for continuous machining playback."""
    stamps = _stamps(moves, step_mm)
    grid = SdfGrid(bounds, resolution_mm)
    snapshots: list[np.ndarray] = []
    every = max(1, len(stamps) // stages)
    for index, (cx, cy, tip_z) in enumerate(stamps):
        _stamp(grid, tool, cx, cy, tip_z)
        if (index + 1) % every == 0 or index == len(stamps) - 1:
            snapshots.append(grid.values.copy())
    return snapshots
