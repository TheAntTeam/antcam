"""Finishing of slanted and curved faces with a ball-nose cutter (finishing engine, step 2).

A flat end mill cannot follow a slope: it steps. A ball leaves cusps whose height *is* the tolerance, and
the lateral step that produces a given cusp is the classic scallop formula. This module turns a part height
field into that raster path:

1. **drop-cutter**: the tool-centre height for a ball is the highest position where the ball touches the
   surface without going through it — ``max over the footprint of h + r - sqrt(r^2 - d^2)``;
2. **raster**: zigzag scan lines spaced by the scallop stepover, only where there is a surface that is not
   vertical (a wall is the flat mill's job).

Everything is vectorised over the grid: the loops are over the kernel offsets and the scan lines, never over
the cells in Python.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from antcam_rc4.geometry.part_height import NO_PART, HeightGrid, slope
from antcam_rc4.simulation.contracts import MotionKind, Move

__all__ = [
    "SurfaceFinishingSettings",
    "drop_cutter",
    "finish_surface",
    "scallop_stepover_mm",
]


@dataclass(frozen=True, slots=True)
class SurfaceFinishingSettings:
    """Inputs of one surface finishing pass."""

    scallop_mm: float = 0.02
    stepover_mm: float | None = None
    cut_feed_mm_min: float = 800.0
    plunge_feed_mm_min: float = 200.0
    rapid_feed_mm_min: float = 3000.0
    clearance_mm: float = 2.0
    safe_gap_mm: float = 0.5
    min_slope: float = 0.02
    """Below this gradient the face is flat: it is the flat mill's job, a ball would just polish it."""
    max_slope: float = 8.0
    """Above this gradient a face is a wall, not a slope: a ball would only rub it, the flat mill cuts it."""
    sample_mm: float | None = None
    """Sampling along a scan line; one grid cell when not given."""

    def __post_init__(self) -> None:
        if self.scallop_mm <= 0.0:
            raise ValueError("scallop_mm must be positive")
        if self.stepover_mm is not None and self.stepover_mm <= 0.0:
            raise ValueError("stepover_mm must be positive when given")
        if self.max_slope <= 0.0:
            raise ValueError("max_slope must be positive")
        if self.safe_gap_mm < 0.0:
            raise ValueError("safe_gap_mm must not be negative")


def scallop_stepover_mm(radius_mm: float, scallop_mm: float) -> float:
    """Lateral step that leaves a cusp ``scallop_mm`` high with a ball of ``radius_mm``.

    ``h = r - sqrt(r^2 - (step/2)^2)`` inverted. The step can never exceed the diameter: the square root
    would go imaginary, which is the physical limit "no overlap, no surface".
    """
    if radius_mm <= 0.0:
        raise ValueError("radius_mm must be positive")
    if scallop_mm <= 0.0:
        raise ValueError("scallop_mm must be positive")
    if scallop_mm >= radius_mm:
        return radius_mm
    return 2.0 * math.sqrt(2.0 * radius_mm * scallop_mm - scallop_mm * scallop_mm)


def drop_cutter(heights: np.ndarray, radius_mm: float, resolution_mm: float) -> np.ndarray:
    """Tool **tip** height for a ball of ``radius_mm`` over a part height field.

    The ball touches a surface point at distance ``d`` horizontally when its centre sits at
    ``h + sqrt(r^2 - d^2)``, so the tip — which is what a `Move` carries everywhere in this codebase — is
    that minus the radius. The tool rests on the highest contact, hence the maximum over the footprint.
    ``-inf`` cells (no surface) contribute nothing: a hole does not lift the tool.
    """
    if radius_mm <= 0.0:
        raise ValueError("radius_mm must be positive")
    if resolution_mm <= 0.0:
        raise ValueError("resolution_mm must be positive")
    h = np.asarray(heights, dtype=np.float64)
    # Contact from straight above: the tip sits exactly on the surface.
    tip = np.where(np.isfinite(h), h, NO_PART)
    reach = int(math.floor(radius_mm / resolution_mm))
    for j in range(-reach, reach + 1):
        for i in range(-reach, reach + 1):
            distance = math.hypot(i, j) * resolution_mm
            if distance > radius_mm or distance == 0.0:
                continue
            offset = math.sqrt(radius_mm * radius_mm - distance * distance)
            shifted = np.full_like(h, NO_PART)
            src_j = slice(max(0, -j), h.shape[0] - max(0, j))
            dst_j = slice(max(0, j), h.shape[0] - max(0, -j))
            src_i = slice(max(0, -i), h.shape[1] - max(0, i))
            dst_i = slice(max(0, i), h.shape[1] - max(0, -i))
            shifted[dst_j, dst_i] = h[src_j, src_i]
            candidate = np.where(np.isfinite(shifted), shifted + offset - radius_mm, NO_PART)
            np.maximum(tip, candidate, out=tip)
    return tip


def _runs(mask_row: np.ndarray) -> list[tuple[int, int]]:
    """Contiguous runs of ``True`` as ``(start, stop)`` pairs (stop exclusive)."""
    if not mask_row.any():
        return []
    padded = np.concatenate(([False], mask_row, [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    return [(int(edges[i]), int(edges[i + 1])) for i in range(0, edges.size, 2)]


def _rapid(moves: list[Move], start, end, settings: SurfaceFinishingSettings):
    if math.dist(start, end) <= 1e-9:
        return start
    moves.append(Move(MotionKind.RAPID, start, end, settings.rapid_feed_mm_min))
    return end


def _cut(moves: list[Move], start, end, settings: SurfaceFinishingSettings):
    if math.dist(start, end) <= 1e-9:
        return start
    moves.append(Move(MotionKind.CUT, start, end, settings.cut_feed_mm_min))
    return end


def finish_surface(
    grid: HeightGrid,
    *,
    tool_radius_mm: float,
    settings: SurfaceFinishingSettings,
    clearance_z: float,
    material_heights: np.ndarray | None = None,
) -> tuple[Move, ...]:
    """Raster path over the slanted part of ``grid`` with a ball of ``tool_radius_mm``.

    ``material_heights`` is what the stock still has over the same grid: the descent stops above it, so a
    rapid never lands inside the staircase the roughing pass left. The last millimetres are a feed.
    """
    heights = np.asarray(grid.heights, dtype=np.float64)
    if heights.size == 0:
        return ()
    stepover = settings.stepover_mm or scallop_stepover_mm(tool_radius_mm, settings.scallop_mm)
    gradient = slope(heights, grid.resolution_mm)
    # A surface to finish: it exists (a hole does not) and it is not a wall.
    mask = (
        np.isfinite(heights)
        & np.isfinite(gradient)
        & (gradient >= settings.min_slope)
        & (gradient <= settings.max_slope)
    )
    if not mask.any():
        return ()
    centre = drop_cutter(np.where(mask, heights, NO_PART), tool_radius_mm, grid.resolution_mm)
    xs, ys = grid.x, grid.y
    if material_heights is not None and np.shape(material_heights) != heights.shape:
        raise ValueError("material_heights must have the shape of the grid")
    step_cells = max(1, int(round(stepover / grid.resolution_mm)))
    sample_cells = max(1, int(round((settings.sample_mm or grid.resolution_mm) / grid.resolution_mm)))

    moves: list[Move] = []
    position = (float(xs[0]), float(ys[0]), clearance_z)
    for index, row in enumerate(range(0, ys.size, step_cells)):
        runs = _runs(mask[row])
        if not runs:
            continue
        direction = 1 if index % 2 == 0 else -1
        for start, stop in runs:
            columns = list(range(start, stop, sample_cells))
            if columns[-1] != stop - 1:
                columns.append(stop - 1)
            if direction < 0:
                columns.reverse()
            y = float(ys[row])
            first = columns[0]
            z = float(centre[row, first])
            # Approach: up, across, then down to one safe gap above *the material that is still there*
            # (the roughing staircase), and feed the rest.
            approach = z + settings.safe_gap_mm
            if material_heights is not None:
                approach = max(approach, float(material_heights[row, first]) + settings.safe_gap_mm)
            position = _rapid(moves, position, (position[0], position[1], clearance_z), settings)
            position = _rapid(moves, position, (float(xs[first]), y, clearance_z), settings)
            position = _rapid(moves, position, (float(xs[first]), y, approach), settings)
            position = _cut(moves, position, (float(xs[first]), y, z), settings)
            for column in columns:
                target = (float(xs[column]), y, float(centre[row, column]))
                position = _cut(moves, position, target, settings)
            position = _rapid(moves, position, (position[0], position[1], clearance_z), settings)
    if moves and position[2] < clearance_z:
        position = _rapid(moves, position, (position[0], position[1], clearance_z), settings)
    return tuple(moves)
