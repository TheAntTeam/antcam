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
    max_slope: float = 25.0
    """Above this gradient a face is a wall, not a slope: a ball would only rub it, the flat mill cuts it.
    The band up to here is finished by the ball on purpose: it is where a wall pass leaves its step, and the
    ball's body reaches it from the last scan line."""
    sample_mm: float | None = None
    """Sampling along a scan line; one grid cell when not given."""
    overrun_mm: float | None = None
    """How far a scan line runs past the region. Without it the ends are left uncut: the ball covers a
    radius ahead of its centre, never behind it. Defaults to the tool radius."""
    constant_scallop: bool = False
    """Scale the step by the local cosine of the slope: a constant *horizontal* step keeps a constant
    cusp only on a flat face, on a slope the step along the surface is larger by 1/cos(theta)."""
    cross_pass: bool = True
    """Raster twice, along X and along Y. A single direction leaves directional scallops, and the second
    pass at the same stepover halves the cusp where the slope runs across it."""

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


def _finite_or(
    value: float, centre: np.ndarray, row: int, line: int, along_x: bool, first: int, last: int
) -> float | None:
    """Height at a cell, falling back to the nearest cell of the run that has one.

    An over-run cell lies outside the region: its tool-centre height is undefined there, and using it would
    command a plunge to nothing. ``None`` means "no surface anywhere near": the cell is skipped, not cut.
    """
    value = float(value)
    if np.isfinite(value):
        return value
    for cell in range(first, last + 1):
        r, c = (row, cell) if along_x else (cell, line)
        candidate = float(centre[r, c])
        if np.isfinite(candidate):
            return candidate
    return None


def _allowed_overrun(profile: np.ndarray, index: int, direction: int, limit: int, tolerance: float) -> int:
    """How many cells a line may run past ``index`` without leaving the surface it is finishing.

    Over-running is only safe while the part continues at the same height: at a wall the ball's body would
    cut into the wall a radius above the floor (that is what left the beaded ridge along every wall base).
    """
    count = 0
    edge = float(profile[index])
    cell = index + direction
    while 0 <= cell < profile.size and count < limit:
        value = float(profile[cell])
        if not np.isfinite(value) or abs(value - edge) > tolerance:
            break
        count += 1
        cell += direction
    return count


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


def _raster_pass(
    moves: list[Move],
    position,
    *,
    tool_radius_mm: float,
    xs: np.ndarray,
    ys: np.ndarray,
    centre: np.ndarray,
    mask: np.ndarray,
    heights: np.ndarray,
    gradient: np.ndarray,
    material_heights: np.ndarray | None,
    step_cells: int,
    sample_cells: int,
    along_x: bool,
    settings: SurfaceFinishingSettings,
    clearance_z: float,
):
    """One raster direction (along X or along Y), zig-zag; returns the position it ends at."""
    # Along X the lines are the grid rows, along Y they are the columns.
    lines = ys.size if along_x else xs.size
    overrun = settings.overrun_mm if settings.overrun_mm is not None else tool_radius_mm
    overrun_cells = max(0, int(round(overrun / float(xs[1] - xs[0]))) if xs.size > 1 else 0)
    line = 0
    index = 0
    while line < lines:
        strip = mask[line, :] if along_x else mask[:, line]
        runs = _runs(strip)
        if not runs:
            # Step forward even on an empty line, or the cursor never advances (it did, forever).
            line += step_cells
            index += 1
            continue
        zigzag = 1 if index % 2 == 0 else -1
        for start, stop in runs:
            # Over-run: the ball reaches a radius ahead of its centre, so the line must start before the
            # region and end after it. Its *height* however exists only inside the region: outside, the
            # tool centre is undefined and a -inf would plunge to the floor. The ends therefore copy the
            # height of the nearest cell that does have a surface.
            inner_first, inner_last = start, stop - 1
            profile = heights[line, :] if along_x else heights[:, line]
            tolerance = 0.5 * tool_radius_mm
            lead = _allowed_overrun(profile, inner_first, -1, overrun_cells, tolerance)
            trail = _allowed_overrun(profile, inner_last, +1, overrun_cells, tolerance)
            start = max(0, inner_first - lead)
            stop = min(strip.size, inner_last + 1 + trail)
            cells = list(range(start, stop, sample_cells))
            if cells[-1] != stop - 1:
                cells.append(stop - 1)
            if zigzag < 0:
                cells.reverse()
            first = cells[0]
            row, column = (line, first) if along_x else (first, line)
            x, y = float(xs[column]), float(ys[row])
            z_first = _finite_or(
                centre[row, min(max(column, inner_first), inner_last)]
                if along_x
                else centre[min(max(row, inner_first), inner_last), column],
                centre,
                row,
                line,
                along_x,
                inner_first,
                inner_last,
            )
            if z_first is None:
                continue
            z = z_first
            # Approach: up, across, then down to one safe gap above *the material that is still there*
            # (the roughing staircase), and feed the rest.
            approach = z + settings.safe_gap_mm
            if material_heights is not None:
                approach = max(approach, float(material_heights[row, column]) + settings.safe_gap_mm)
            position = _rapid(moves, position, (position[0], position[1], clearance_z), settings)
            position = _rapid(moves, position, (x, y, clearance_z), settings)
            position = _rapid(moves, position, (x, y, approach), settings)
            position = _cut(moves, position, (x, y, z), settings)
            for cell in cells:
                row, column = (line, cell) if along_x else (cell, line)
                z_cell = _finite_or(
                    centre[row, min(max(column, inner_first), inner_last)]
                    if along_x
                    else centre[min(max(row, inner_first), inner_last), column],
                    centre,
                    row,
                    line,
                    along_x,
                    inner_first,
                    inner_last,
                )
                if z_cell is None:
                    continue
                target = (float(xs[column]), float(ys[row]), z_cell)
                position = _cut(moves, position, target, settings)
            position = _rapid(moves, position, (position[0], position[1], clearance_z), settings)
        # Advance to the next scan line: a constant cusp on a slope needs a shorter horizontal step,
        # because the distance *along the surface* is 1 / cos(theta) of it.
        step = step_cells
        if settings.constant_scallop:
            strip_slope = gradient[line, :] if along_x else gradient[:, line]
            mean_slope = float(np.nanmean(strip_slope)) if np.isfinite(strip_slope).any() else 0.0
            cos_theta = 1.0 / math.sqrt(1.0 + mean_slope * mean_slope)
            step = max(1, int(round(step_cells * cos_theta)))
        line += step
        index += 1
    return position


def finish_surface(
    grid: HeightGrid,
    *,
    tool_radius_mm: float,
    settings: SurfaceFinishingSettings,
    clearance_z: float,
    material_heights: np.ndarray | None = None,
    exact_tips: np.ndarray | None = None,
    region_mask: np.ndarray | None = None,
) -> tuple[Move, ...]:
    """Raster path over the slanted part of ``grid`` with a ball of ``tool_radius_mm``.

    ``material_heights`` is what the stock still has over the same grid: the descent stops above it, so a
    rapid never lands inside the staircase the roughing pass left. The last millimetres are a feed.
    ``cross_pass`` runs the raster a second time along the other axis: one direction leaves scallops
    aligned with it, and the crossing pass halves the cusp where the slope runs across.

    ``exact_tips`` is the tool-tip height computed on the *continuous* surface (`drop_cutter`). Sampling the
    maximum on the grid of heights sits the ball too low between samples: on a slanted face it cuts the face
    by 1-2 mm. When it is given, it replaces the sampled maximum.

    ``region_mask`` is the area the pass is *confined* to — in this product the projection of the slanted
    faces. Without it the region is "wherever the gradient is in a window", and a window is not a region: on
    the flange the walls read as a gradient of 26 and slipped in, so the ball finished flat plate and walls
    it had no business on.
    """
    heights = np.asarray(grid.heights, dtype=np.float64)
    if heights.size == 0:
        return ()
    stepover = settings.stepover_mm or scallop_stepover_mm(tool_radius_mm, settings.scallop_mm)
    gradient = slope(heights, grid.resolution_mm)
    # A surface to finish: it exists (a hole does not), it is not flat and it is not a wall.
    if region_mask is not None:
        if np.shape(region_mask) != heights.shape:
            raise ValueError("region_mask must have the shape of the grid")
        mask = np.asarray(region_mask, dtype=bool) & np.isfinite(heights)
    else:
        mask = (
            np.isfinite(heights)
            & np.isfinite(gradient)
            & (gradient >= settings.min_slope)
            & (gradient <= settings.max_slope)
        )
    if not mask.any():
        return ()
    if material_heights is not None and np.shape(material_heights) != heights.shape:
        raise ValueError("material_heights must have the shape of the grid")
    if exact_tips is not None:
        if np.shape(exact_tips) != heights.shape:
            raise ValueError("exact_tips must have the shape of the grid")
        centre = np.where(mask, np.asarray(exact_tips, dtype=np.float64), NO_PART)
    else:
        centre = drop_cutter(np.where(mask, heights, NO_PART), tool_radius_mm, grid.resolution_mm)
    step_cells = max(1, int(round(stepover / grid.resolution_mm)))
    sample_cells = max(1, int(round((settings.sample_mm or grid.resolution_mm) / grid.resolution_mm)))

    moves: list[Move] = []
    position = (float(grid.x[0]), float(grid.y[0]), clearance_z)
    directions = (True, False) if settings.cross_pass else (True,)
    for along_x in directions:
        position = _raster_pass(
            moves,
            position,
            tool_radius_mm=tool_radius_mm,
            xs=grid.x,
            ys=grid.y,
            centre=centre,
            mask=mask,
            heights=heights,
            gradient=gradient,
            material_heights=material_heights,
            step_cells=step_cells,
            sample_cells=sample_cells,
            along_x=along_x,
            settings=settings,
            clearance_z=clearance_z,
        )
    if moves and position[2] < clearance_z:
        position = _rapid(moves, position, (position[0], position[1], clearance_z), settings)
    return tuple(moves)
