"""`segment_array`: how a 2.5D primitive set approximates a 3D path.

A primitive row is a horizontal sweep dropped to one depth, so a ramp is approximated by a staircase
whose riser is the depth lost over one chunk. The split is by *length* (1 mm): the risers are the price of
not multiplying the stamp count, and the simulation of a ramp is only as smooth as that chunk allows.
"""

from __future__ import annotations

import numpy as np
import pytest

from antcam_rc4.simulation.contracts import MotionKind, Move
from antcam_rc4.simulation.sdf3d import segment_array


def _ramp(length_mm: float = 17.0, drop_mm: float = 3.0) -> Move:
    return Move(MotionKind.CUT, (0.0, 0.0, 10.0), (length_mm, 0.0, 10.0 - drop_mm), 800.0)


def test_chunks_follow_the_length() -> None:
    rows = segment_array([_ramp()], chunk_mm=1.0)
    assert len(rows) == 17, "17 mm at 1 mm per chunk"
    assert rows[:, 0].min() == pytest.approx(0.0)
    assert rows[:, 2].max() == pytest.approx(17.0)


def test_a_ramp_keeps_one_depth_per_row() -> None:
    """The row is a horizontal sweep: its depth is the deepest point of the *move*."""
    rows = segment_array([_ramp()], chunk_mm=1.0)
    assert np.allclose(rows[:, 4], 7.0), "the end of the descent is the row's depth"


def test_flat_passes_are_split_by_length_only() -> None:
    flat = Move(MotionKind.CUT, (0.0, 0.0, 5.0), (10.0, 0.0, 5.0), 800.0)
    rows = segment_array([flat], chunk_mm=1.0)
    assert len(rows) == 10
    assert np.allclose(rows[:, 4], 5.0)


def test_a_plunge_carves_down_to_its_end() -> None:
    plunge = Move(MotionKind.PLUNGE, (1.0, 2.0, 8.0), (1.0, 2.0, 3.0), 200.0)
    rows = segment_array([plunge], chunk_mm=1.0)
    assert rows[:, 4].min() == pytest.approx(3.0)
