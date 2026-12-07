"""Exact ball drop-cutter (report step 1).

What matters is not a number but an invariant: the ball never penetrates the surface. A sampled maximum on
a grid of heights sits the ball too low between samples, and on a slanted face it cuts 1-2 mm — the gouge
the simulation shows on the arms.
"""

from __future__ import annotations

import numpy as np
import pytest

from antcam_rc4.toolpath.drop_cutter import ball_tip_heights

RADIUS = 1.5875  # Ø3.175 ball


def _grid(step: float = 0.5, span: float = 8.0) -> tuple[np.ndarray, np.ndarray]:
    x = np.arange(-span, span, step)
    y = np.arange(-span, span, step)
    return x, y


def _plane_two_triangles(height: float, slope: float = 0.0) -> np.ndarray:
    """Two triangles covering the XY square, on a plane ``z = height + slope * x``."""
    corners = [
        (-30.0, -30.0, height - 30.0 * slope),
        (30.0, -30.0, height + 30.0 * slope),
        (30.0, 30.0, height + 30.0 * slope),
        (-30.0, 30.0, height - 30.0 * slope),
    ]
    return np.array([[corners[0], corners[1], corners[2]], [corners[0], corners[2], corners[3]]])


def test_a_flat_face_leaves_the_tip_exactly_on_it() -> None:
    x, y = _grid()
    tips = ball_tip_heights(_plane_two_triangles(5.0), x, y, RADIUS)
    assert np.allclose(tips, 5.0)


def test_an_inclined_face_is_never_penetrated() -> None:
    """The centre must stay a radius away from the plane, at every cell."""
    x, y = _grid()
    tips = ball_tip_heights(_plane_two_triangles(5.0, slope=1.0), x, y, RADIUS)
    xx, yy = np.meshgrid(x, y)
    centre_z = tips + RADIUS
    distance = np.abs(xx + 5.0 - centre_z) / np.sqrt(2.0)  # plane z = x + 5
    assert np.isfinite(tips).all()
    assert distance.min() >= RADIUS - 1e-9


def test_on_a_slope_the_tip_sits_above_the_point_below_it() -> None:
    """Which is the whole difference with sampling the grid: 0.66 mm on a 45 degree face."""
    x, y = _grid()
    tips = ball_tip_heights(_plane_two_triangles(5.0, slope=1.0), x, y, RADIUS)
    xx, _yy = np.meshgrid(x, y)
    clearance = tips - (xx + 5.0)
    inner = np.isfinite(tips)
    expected = RADIUS * np.sqrt(2.0) - RADIUS
    assert clearance[inner].min() == pytest.approx(expected, abs=0.05)


def test_a_step_is_cleared_by_the_ball_body() -> None:
    """Over the low side of a 4 mm step the ball rides up until it clears the wall."""
    low = _plane_two_triangles(5.0)
    high = _plane_two_triangles(9.0, slope=0.0) + np.array([0.0, 0.0, 0.0])
    # Shift the high plane to y > 0 so the step runs along y = 0.
    high = high.copy()
    high[:, :, 1] = np.where(high[:, :, 1] >= 0.0, high[:, :, 1], -1e-3 * high[:, :, 1] + 0.0)
    triangles = np.concatenate(
        [
            low,
            np.array(
                [
                    [[-30.0, 0.0, 9.0], [30.0, 0.0, 9.0], [30.0, 30.0, 9.0]],
                    [[-30.0, 0.0, 9.0], [30.0, 30.0, 9.0], [-30.0, 30.0, 9.0]],
                ]
            ),
        ]
    )
    x = np.arange(-4.0, 4.0, 0.5)
    y = np.arange(-4.0, 4.0, 0.5)
    tips = ball_tip_heights(triangles, x, y, RADIUS)
    # Just on the low side of the step the ball is lifted by the wall it touches.
    assert tips[y.size // 2 - 1, x.size // 2] > 5.0 + 0.2
    # Far from the step it is on the plate.
    assert tips[0, x.size // 2] == pytest.approx(5.0, abs=0.05)


def test_a_grid_without_surface_is_empty() -> None:
    x, y = _grid()
    tips = ball_tip_heights(np.empty((0, 3, 3)), x, y, RADIUS)
    assert np.isneginf(tips).all()
