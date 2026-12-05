"""3D signed-distance-field material engine (CSG subtraction, no per-cell objects).

The workpiece is a regular grid of signed distances (negative = inside material). The stock is a
box; each tool position subtracts the tool's swept volume via ``sdf = max(sdf, -tool_sdf)``. The
grid is rendered by extracting a triangle mesh (marching cubes, ``ui/sdf_viewer.py``) or by GPU
sphere tracing.

This is the "engine" representation the graphics-verifier papers describe (SDF / image-space CSG):
smooth curved surfaces, real volume, and trivially parallel on the GPU.
"""

from __future__ import annotations

import numpy as np

from antcam_rc4.simulation.contracts import Move, StockBounds
from antcam_rc4.simulation.profiles import RevolvedToolProfile

__all__ = ["SdfGrid", "box_sdf", "carve_moves", "carve_stages", "stamp_array", "tool_sdf"]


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
    """Exact signed distance to a flat-end vertical cylinder (negative inside the removed volume)."""
    radius = float(tool.radius_mm)
    d2d = np.hypot(x - cx, y - cy) - radius
    dz_top = z - top_z
    dz_bot = tip_z - z
    d = np.maximum(d2d, np.maximum(dz_top, dz_bot))
    outside = np.sqrt(np.maximum(d2d, 0.0) ** 2 + np.maximum(np.maximum(dz_top, dz_bot), 0.0) ** 2)
    return np.where(d > 0.0, outside, d)


def _stamp(grid: SdfGrid, tool: RevolvedToolProfile, cx: float, cy: float, tip_z: float) -> None:
    """Subtract one tool stamp, touching only the voxels inside the tool's bounding box."""
    res = grid.resolution_mm
    radius = float(tool.radius_mm)
    top_z = grid.bounds.top_z
    ix0 = max(0, int((cx - radius - grid.min_corner[0]) / res))
    ix1 = min(grid.nx, int((cx + radius - grid.min_corner[0]) / res) + 1)
    iy0 = max(0, int((cy - radius - grid.min_corner[1]) / res))
    iy1 = min(grid.ny, int((cy + radius - grid.min_corner[1]) / res) + 1)
    iz0 = max(0, int((tip_z - grid.min_corner[2]) / res))
    iz1 = min(grid.nz, int((top_z - grid.min_corner[2]) / res) + 1)
    if ix0 >= ix1 or iy0 >= iy1 or iz0 >= iz1:
        return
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
    starts = np.array([(m.start[0], m.start[1], m.start[2]) for m in cutting], dtype=np.float64)
    ends = np.array([(m.end[0], m.end[1], m.end[2]) for m in cutting], dtype=np.float64)
    counts = np.maximum(1, np.ceil(np.hypot(ends[:, 0] - starts[:, 0], ends[:, 1] - starts[:, 1]) / step_mm)).astype(
        np.int64
    )
    pieces: list[np.ndarray] = []
    for index in range(len(starts)):
        count = int(counts[index])
        t = np.linspace(0.0, 1.0, count + 1)[:, None]
        pieces.append(starts[index] + (ends[index] - starts[index]) * t)
    return np.concatenate(pieces, axis=0).astype(np.float32)


def carve_moves(
    grid: SdfGrid,
    moves: tuple[Move, ...] | list[Move],
    tool: RevolvedToolProfile,
    *,
    step_mm: float = 1.0,
) -> None:
    """Subtract every move's swept volume by stamping the tool at regular intervals."""
    if tool.kind != "flat":
        raise ValueError(f"3D SDF engine supports flat tools only for now, got {tool.kind!r}")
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
    if tool.kind != "flat":
        raise ValueError(f"3D SDF engine supports flat tools only for now, got {tool.kind!r}")
    stamps = _stamps(moves, step_mm)
    grid = SdfGrid(bounds, resolution_mm)
    snapshots: list[np.ndarray] = []
    every = max(1, len(stamps) // stages)
    for index, (cx, cy, tip_z) in enumerate(stamps):
        _stamp(grid, tool, cx, cy, tip_z)
        if (index + 1) % every == 0 or index == len(stamps) - 1:
            snapshots.append(grid.values.copy())
    return snapshots
