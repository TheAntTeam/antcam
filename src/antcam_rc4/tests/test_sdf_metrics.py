"""Engagement and rest material on the SDF field (plan step C3).

Acceptance from the plan: a raster pocket gives engagement ≈ 1 on a fresh pass and < 1 where the
previous pass already removed material; rest ≈ 0 after a complete machining and > 0 with a
deliberately excessive stepover.
"""

from __future__ import annotations

import numpy as np
import pytest

from antcam_rc4.simulation import MotionKind, Move, RevolvedToolProfile, StockBounds
from antcam_rc4.simulation.banded import BandedGrid
from antcam_rc4.simulation.sdf3d import SdfGrid, carve_moves, carve_segments
from antcam_rc4.simulation.sdf_metrics import engagement_at, rest_state, rest_state_bricked

RESOLUTION = 0.5
TOOL = RevolvedToolProfile("flat", 6.0)  # R = 3 mm
BLOCK = StockBounds(0.0, 0.0, 60.0, 60.0, 10.0, 0.0)


def _carved(stock: StockBounds, moves: list[Move], resolution: float = RESOLUTION) -> SdfGrid:
    grid = SdfGrid(stock, resolution)
    carve_moves(grid, moves, TOOL, step_mm=resolution)
    return grid


def _raster(lines: list[float], *, x0: float, x1: float, tip_z: float) -> list[Move]:
    return [Move(MotionKind.CUT, (x0, y, tip_z), (x1, y, tip_z), 800.0) for y in lines]


def test_fresh_slot_engages_the_whole_disc() -> None:
    grid = SdfGrid(BLOCK, RESOLUTION)
    sample = engagement_at(grid, TOOL, (30.0, 30.0, 6.0), step_mm=RESOLUTION)

    assert sample.radial_fraction == pytest.approx(1.0, abs=0.02)
    assert sample.material_area_mm2 == pytest.approx(np.pi * 9.0, rel=0.03)
    # The stock top is 4 mm above the tip; the highest sample below it is one step lower.
    assert sample.axial_engagement_mm == pytest.approx(4.0, abs=RESOLUTION)
    assert sample.mean_material_height_mm == pytest.approx(4.0, abs=RESOLUTION)


def test_engagement_drops_where_the_previous_pass_was() -> None:
    """A 3 mm stepover with a Ø6 cutter leaves half the disc in fresh material."""
    grid = _carved(BLOCK, _raster([30.0], x0=10.0, x1=50.0, tip_z=6.0))

    assert engagement_at(grid, TOOL, (30.0, 30.0, 6.0), step_mm=RESOLUTION).radial_fraction < 0.05
    following = engagement_at(grid, TOOL, (30.0, 33.0, 6.0), step_mm=RESOLUTION)
    assert following.radial_fraction == pytest.approx(0.5, abs=0.08)
    assert following.axial_engagement_mm == pytest.approx(4.0, abs=RESOLUTION)


def test_engagement_outside_the_stock_is_zero() -> None:
    grid = SdfGrid(BLOCK, RESOLUTION)
    assert engagement_at(grid, TOOL, (100.0, 100.0, 6.0)).radial_fraction == 0.0
    assert engagement_at(grid, TOOL, (30.0, 30.0, 12.0)).radial_fraction == 0.0


def test_rest_is_gone_after_a_complete_face_raster() -> None:
    moves = _raster(list(np.arange(-5.0, 65.1, 5.0)), x0=-5.0, x1=65.0, tip_z=4.0)
    rest = rest_state(_carved(BLOCK, moves), target_z_mm=4.0, tolerance_mm=2.0 * RESOLUTION)

    assert rest.excess_volume_mm3 < 0.01 * BLOCK.width_x * BLOCK.width_y * 6.0
    assert rest.regions == ()
    assert rest.warnings == ()


def test_rest_reports_the_ridges_of_an_excessive_stepover() -> None:
    moves = _raster([0.0, 12.0, 24.0, 36.0, 48.0, 60.0], x0=-5.0, x1=65.0, tip_z=4.0)
    rest = rest_state(_carved(BLOCK, moves), target_z_mm=4.0)

    assert rest.excess_volume_mm3 > 500.0
    assert len(rest.regions) >= 3
    assert "rest material remains above target" in rest.warnings
    assert max(region.max_excess_mm for region in rest.regions) == pytest.approx(6.0, abs=1.0)
    # Regions are reported biggest first and their volumes add up to the total excess.
    volumes = [region.volume_mm3 for region in rest.regions]
    assert volumes == sorted(volumes, reverse=True)
    assert sum(volumes) == pytest.approx(rest.excess_volume_mm3)


def test_rest_regions_are_the_islands_left_by_two_slots() -> None:
    stock = StockBounds(0.0, 0.0, 60.0, 20.0, 10.0, 0.0)
    moves = _raster([6.0, 14.0], x0=-5.0, x1=65.0, tip_z=4.0)
    rest = rest_state(_carved(stock, moves), target_z_mm=4.0)

    assert len(rest.regions) == 3
    spans = sorted(region.bbox_max[1] - region.bbox_min[1] for region in rest.regions)
    assert spans[0] == pytest.approx(2.0, abs=2.0 * RESOLUTION)  # the middle island
    for region in rest.regions:
        assert region.bbox_min[2] == pytest.approx(4.0, abs=RESOLUTION)
        assert region.bbox_max[2] == pytest.approx(stock.top_z, abs=RESOLUTION)
        cells = region.metadata[0][1]
        assert region.volume_mm3 == pytest.approx(cells * RESOLUTION**3)


def test_metrics_are_deterministic() -> None:
    moves = _raster([6.0, 14.0], x0=-5.0, x1=65.0, tip_z=4.0)
    stock = StockBounds(0.0, 0.0, 60.0, 20.0, 10.0, 0.0)
    grid = _carved(stock, moves)
    first = rest_state(grid, target_z_mm=4.0)
    second = rest_state(grid, target_z_mm=4.0)
    assert first == second
    assert engagement_at(grid, TOOL, (30.0, 6.0, 4.0)) == engagement_at(grid, TOOL, (30.0, 6.0, 4.0))


def test_rest_state_bricked_matches_the_dense_engine() -> None:
    """The rest map of the brick lattice: same volumes, same regions, same boxes (plan point 2)."""
    bounds = StockBounds(0.0, 0.0, 40.0, 30.0, 10.0, 0.0)
    tool = RevolvedToolProfile("flat", 8.0, flute_length_mm=20.0)
    # A closed trench: the material inside it is a region of its own above the floor.
    ring = (
        Move(MotionKind.CUT, (12.0, 10.0, 4.0), (28.0, 10.0, 4.0), 600.0),
        Move(MotionKind.CUT, (28.0, 10.0, 4.0), (28.0, 20.0, 4.0), 600.0),
        Move(MotionKind.CUT, (28.0, 20.0, 4.0), (12.0, 20.0, 4.0), 600.0),
        Move(MotionKind.CUT, (12.0, 20.0, 4.0), (12.0, 10.0, 4.0), 600.0),
    )
    dense = SdfGrid(bounds, 0.25)
    carve_segments(dense, ring, tool, chunk_mm=1.0)
    bricked = BandedGrid(bounds, 0.25)
    bricked.carve_segments(ring, tool, chunk_mm=1.0)

    for target in (3.0, 6.0):
        reference = rest_state(dense, target_z_mm=target)
        got = rest_state_bricked(bricked, target_z_mm=target)
        assert len(got.regions) == len(reference.regions)
        assert got.excess_volume_mm3 == pytest.approx(reference.excess_volume_mm3)
        for expected, actual in zip(reference.regions, got.regions, strict=True):
            assert actual.volume_mm3 == pytest.approx(expected.volume_mm3)
            assert actual.max_excess_mm == pytest.approx(expected.max_excess_mm)
            assert actual.bbox_min == pytest.approx(expected.bbox_min)
            assert actual.bbox_max == pytest.approx(expected.bbox_max)
