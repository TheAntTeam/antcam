"""Ball-nose surface finishing: scallop step, drop-cutter, raster (finishing engine).

The engine is checked on height fields built in the test, not on a part: what matters is the geometry of a
ball resting on a surface, and that is fully described by an array of heights.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from antcam_rc4.geometry.part_height import NO_PART, HeightGrid, slope
from antcam_rc4.simulation import MotionKind
from antcam_rc4.toolpath.surface_finishing import (
    SurfaceFinishingSettings,
    drop_cutter,
    finish_surface,
    scallop_stepover_mm,
)

RADIUS = 1.5875  # Ø3.175 ball


def _grid(heights: np.ndarray, resolution: float = 0.5) -> HeightGrid:
    ny, nx = heights.shape
    x = np.arange(nx, dtype=np.float64) * resolution
    y = np.arange(ny, dtype=np.float64) * resolution
    return HeightGrid(x, y, heights)


def _plane(ny: int = 40, nx: int = 60, resolution: float = 0.5, slant_deg: float = 30.0) -> np.ndarray:
    x = np.arange(nx) * resolution
    rise = np.tan(math.radians(slant_deg))
    return np.tile(5.0 + rise * x, (ny, 1))


def test_the_scallop_formula_inverts_the_cusp_height() -> None:
    step = scallop_stepover_mm(RADIUS, 0.02)
    cusp = RADIUS - math.sqrt(RADIUS**2 - (step / 2.0) ** 2)
    assert cusp == pytest.approx(0.02, rel=1e-6)
    # A tighter cusp needs a finer step, and the step never exceeds the diameter.
    assert scallop_stepover_mm(RADIUS, 0.01) < step
    assert scallop_stepover_mm(RADIUS, RADIUS * 2) == pytest.approx(RADIUS)


def test_the_ball_rests_on_a_flat_face_with_its_tip_on_it() -> None:
    heights = np.full((5, 5), 5.0)
    tip = drop_cutter(heights, RADIUS, 0.5)
    assert np.allclose(tip, 5.0)


def test_a_step_lifts_the_ball_until_it_clears_it() -> None:
    """The tool centre over the low side of a cliff is the one the cliff allows."""
    heights = np.full((9, 9), 5.0)
    heights[:, 4:] = 9.0  # a 4 mm wall down the middle
    tip = drop_cutter(heights, 1.0, 0.5)
    # One cell (0.5 mm) away from the wall the ball rides on the corner.
    assert tip[4, 3] == pytest.approx(9.0 + math.sqrt(1.0 - 0.25) - 1.0, abs=0.05)
    assert tip[4, 0] == pytest.approx(5.0), "far from the wall the tip is on the floor"


def test_a_hole_does_not_lift_the_ball() -> None:
    heights = np.full((7, 7), 5.0)
    heights[3, 3] = NO_PART
    tip = drop_cutter(heights, RADIUS, 0.5)
    # Carried by the four neighbours one cell away, not by the missing surface itself.
    assert tip[3, 3] == pytest.approx(5.0 + math.sqrt(RADIUS**2 - 0.5**2) - RADIUS)


def test_the_raster_covers_the_slanted_region_and_nothing_vertical() -> None:
    heights = _plane()
    grid = _grid(heights)
    settings = SurfaceFinishingSettings(scallop_mm=0.02)
    moves = finish_surface(grid, tool_radius_mm=RADIUS, settings=settings, clearance_z=20.0)
    assert moves, "a slanted plane gets a path"
    cuts = [move for move in moves if move.kind is MotionKind.CUT]
    assert cuts, "the raster cuts"
    # Every cut stays above the plane it is finishing: a ball never goes through the surface.
    for move in cuts:
        column = int(round((move.end[0] - grid.x[0]) / grid.resolution_mm))
        assert move.end[2] >= float(heights[0, min(column, heights.shape[1] - 1)]) - 1e-6
    # Scan lines are the scallop step apart.
    ys = sorted({round(move.end[1], 6) for move in cuts})
    step = scallop_stepover_mm(RADIUS, settings.scallop_mm)
    if len(ys) > 1:
        gaps = np.diff(ys)
        assert gaps.min() >= step - grid.resolution_mm - 1e-6


def test_a_flat_face_is_not_finished_by_the_ball() -> None:
    """Flat and vertical faces belong to the flat mill: the raster must leave them alone."""
    grid = _grid(np.full((20, 20), 5.0))
    moves = finish_surface(grid, tool_radius_mm=RADIUS, settings=SurfaceFinishingSettings(), clearance_z=20.0)
    assert not moves, "no slope, no ball path"


def test_the_slope_marks_walls_as_walls() -> None:
    heights = _plane(slant_deg=30.0)
    gentle = slope(heights, 0.5)
    wall = np.full((10, 10), 5.0)
    wall[:, 5:] = 9.0
    steep = slope(wall, 0.5)
    assert np.allclose(gentle[1:-1, 1:-1], math.tan(math.radians(30.0)), atol=0.02)
    assert np.nanmax(steep) > 3.0, "a 4 mm step over one cell is a wall, not a slope"
