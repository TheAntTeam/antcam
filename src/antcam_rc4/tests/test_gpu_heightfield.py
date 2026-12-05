"""CPU-side checks for the analytic GPU view (no GL context needed)."""

from __future__ import annotations

import numpy as np

from antcam_rc4.simulation import MotionKind, Move, RevolvedToolProfile
from antcam_rc4.simulation.analytic import pack_moves, surface_z


def test_pack_moves_layout() -> None:
    moves = [Move(MotionKind.CUT, (1.0, 2.0, 3.0), (4.0, 5.0, 3.0), 600.0)]
    tool = RevolvedToolProfile("flat", 2.0)
    rows = pack_moves(moves, tool)
    assert rows.shape == (1, 3, 4)
    assert rows.dtype == np.float32
    assert rows[0, 0].tolist() == [1.0, 2.0, 4.0, 5.0]
    assert rows[0, 1].tolist() == [3.0, 1.0, 0.0, 0.0]


def test_surface_z_is_smooth_flat_floor() -> None:
    moves = [Move(MotionKind.CUT, (10.0, 20.0, 6.0), (50.0, 20.0, 6.0), 800.0)]
    tool = RevolvedToolProfile("flat", 3.175)
    x = np.linspace(0, 60, 6001)
    y = np.full_like(x, 20.0)
    z = surface_z(x, y, moves, tool, top_z=10.0)
    assert np.allclose(z[(x > 12.0) & (x < 48.0)], 6.0)  # floor
    assert np.allclose(z[x < 8.0], 10.0)  # untouched
