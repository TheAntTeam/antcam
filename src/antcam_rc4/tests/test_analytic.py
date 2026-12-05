"""The analytic 2.5D surface matches the grid heightfield, with no stair-stepping."""

from __future__ import annotations

import numpy as np

from antcam_rc4.simulation import (
    HeightfieldBackend,
    HeightfieldSettings,
    MotionKind,
    Move,
    RevolvedToolProfile,
    StockBounds,
    simulate,
)
from antcam_rc4.simulation.analytic import pack_moves, surface_z

STOCK = StockBounds(0.0, 0.0, 60.0, 40.0, 10.0, 0.0)
FLAT = RevolvedToolProfile("flat", 3.175)


def _moves() -> list[Move]:
    return [
        Move(MotionKind.CUT, (8.0, 20.0, 6.0), (52.0, 20.0, 6.0), 800.0),
        Move(MotionKind.CUT, (8.0, 28.0, 4.0), (52.0, 28.0, 4.0), 800.0),
    ]


def test_pack_moves_shape_and_kind() -> None:
    rows = pack_moves(_moves(), FLAT)
    assert rows.shape == (2, 3, 4)
    assert rows.dtype == np.float32
    assert rows[0, 0].tolist() == [8.0, 20.0, 52.0, 20.0]
    assert rows[0, 1, 2] == 0  # flat kind


def test_analytic_surface_matches_heightfield_within_grid_resolution() -> None:
    moves = _moves()
    backend = HeightfieldBackend(STOCK, HeightfieldSettings(resolution_mm=0.05))
    simulate(backend, tuple(moves), FLAT, collect_engagement=False)
    z_grid = backend.z

    px = backend.x
    py = backend.y
    xx, yy = np.meshgrid(px, py)
    z_analytic = surface_z(xx, yy, moves, FLAT, top_z=STOCK.top_z)

    # Analytic vs grid: agree everywhere except within ~one cell of a cut boundary (the grid
    # stair-steps, the analytic is exact). So the max difference is bounded by the resolution.
    diff = np.abs(z_analytic - z_grid)
    assert diff.max() < 0.1  # two cells at 0.05 mm


def test_analytic_surface_has_sharp_flat_floor() -> None:
    px = np.linspace(0, 60, 1201)
    py = np.full_like(px, 20.0)
    z = surface_z(px, py, _moves(), FLAT, top_z=STOCK.top_z)
    # Floor of the first move (tip 6.0) where the segment sweeps r=1.5875.
    floor = z[(px > 8.0 + 1.6) & (px < 52.0 - 1.6)]
    assert np.allclose(floor, 6.0)
    # Untouched stock.
    assert np.allclose(z[px < 6.0], 10.0)
