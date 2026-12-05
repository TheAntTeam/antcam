"""3D SDF material engine: box, tool subtraction, volume loss."""

from __future__ import annotations

import numpy as np

from antcam_rc4.simulation import MotionKind, Move, RevolvedToolProfile, StockBounds
from antcam_rc4.simulation.sdf3d import SdfGrid, carve_moves

STOCK = StockBounds(0.0, 0.0, 60.0, 40.0, 10.0, 0.0)


def _volume(grid: SdfGrid) -> float:
    return float((grid.values < 0.0).sum()) * grid.resolution_mm**3


def test_grid_has_outside_and_inside_voxels() -> None:
    g = SdfGrid(STOCK, 2.0)
    assert g.values.min() < 0.0  # inside material
    assert g.values.max() > 0.0  # outside (margin voxels)
    assert abs(_volume(g) - 60.0 * 40.0 * 10.0) < 60.0 * 40.0 * 10.0 * 0.05


def test_carve_removes_material() -> None:
    g = SdfGrid(STOCK, 1.0)
    before = _volume(g)
    tool = RevolvedToolProfile("flat", 6.0)
    moves = [Move(MotionKind.CUT, (10.0, 20.0, 6.0), (50.0, 20.0, 6.0), 800.0)]
    carve_moves(g, moves, tool, step_mm=1.0)
    after = _volume(g)
    removed = before - after
    expected = (40.0 * 6.0 + np.pi * 9.0) * 4.0
    np.testing.assert_allclose(removed, expected, rtol=0.2)
