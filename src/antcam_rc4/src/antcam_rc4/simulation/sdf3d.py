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

__all__ = [
    "SdfGrid",
    "box_sdf",
    "carve_moves",
    "carve_stages",
    "segment_array",
    "stamp_array",
    "tool_segment_sdf",
    "tool_sdf",
]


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


def _combine(d_a: np.ndarray, d_b: np.ndarray) -> np.ndarray:
    """Exact distance for ``inside = a and b`` given the two member distances (CSG intersection)."""
    inside = np.maximum(d_a, d_b)
    outside = np.sqrt(np.maximum(d_a, 0.0) ** 2 + np.maximum(d_b, 0.0) ** 2)
    return np.where(inside > 0.0, outside, inside)


def _profile_sdf(radial: np.ndarray, dz: np.ndarray, tool: RevolvedToolProfile) -> np.ndarray:
    """Tool solid as a function of the radial distance to its axis and the height above the tip."""
    radius = float(tool.radius_mm)
    above = -dz  # negative above the tip: the cutter removes upward without bound

    if tool.kind == "flat":
        return _combine(radial - radius, above)

    if tool.kind == "ball":
        ball = _combine(np.sqrt(radial**2 + (dz - radius) ** 2) - radius, above)
        # Above the equator the cutter is the shank: same radius, so the removal volume is unbounded.
        shank = _combine(radial - radius, radius - dz)
        return np.minimum(ball, shank)

    if tool.kind == "bull":
        corner = float(tool.corner_radius_mm)
        flat_radius = max(0.0, radius - corner)
        bottom = _combine(radial - flat_radius, above)
        torus = np.sqrt((radial - flat_radius) ** 2 + (dz - corner) ** 2) - corner
        shank = _combine(radial - radius, corner - dz)
        return np.minimum(np.minimum(bottom, _combine(torus, above)), shank)

    if tool.kind in {"vbit", "drill"}:
        half_angle = (
            float(tool.v_angle_deg or 60.0) * 0.5 if tool.kind == "vbit" else float(tool.drill_point_angle_deg) * 0.5
        )
        k = float(np.tan(np.radians(half_angle)))
        tip_radius = float(tool.tip_diameter_mm) * 0.5 if tool.kind == "vbit" else 0.0
        cone = (radial - tip_radius - k * dz) / float(np.sqrt(1.0 + k * k))
        cone_part = _combine(cone, above)
        if tool.kind == "vbit":
            return cone_part
        # A drill has a cylindrical body above the conical point: cap the cone at the shank radius and
        # continue upward with that same cylinder, so a deep hole has no lid either.
        height = (radius - tip_radius) / k if k > 0.0 else 0.0
        body = _combine(radial - radius, height - dz)
        return np.minimum(_combine(cone_part, dz - height), body)

    raise ValueError(f"unsupported tool kind: {tool.kind!r}")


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
