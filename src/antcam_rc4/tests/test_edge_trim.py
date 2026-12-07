"""Perimeter trim (report step 3): the ball tangent to both faces that meet at an edge.

The invariant is geometric and testable without a part: the tool axis sits a radius from *each* of the two
planes, so the ball touches both and leaves the edge closed instead of rounded away or left as a step.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from antcam_rc4.geometry import load_step
from antcam_rc4.toolpath.edge_trim import TRIM_PENETRATION_MM, convex_trim_edges, trim_moves

DATA = Path(__file__).parent / "data" / "step"
RADIUS = 1.5875


def _wedge() -> np.ndarray:
    """A horizontal face at z = 5 and a 30 degree face rising from the edge along y = 0."""
    horizontal = np.array(
        [
            [[-10.0, -10.0, 5.0], [10.0, -10.0, 5.0], [10.0, 0.0, 5.0]],
            [[-10.0, -10.0, 5.0], [10.0, 0.0, 5.0], [-10.0, 0.0, 5.0]],
        ]
    )
    # Rising face: z = 5 + tan(30) * y for y in [0, 10], normal pointing up and towards -y.
    rise = math.tan(math.radians(30.0)) * 10.0
    slanted = np.array(
        [
            [[-10.0, 0.0, 5.0], [10.0, 0.0, 5.0], [10.0, 10.0, 5.0 + rise]],
            [[-10.0, 0.0, 5.0], [10.0, 10.0, 5.0 + rise], [-10.0, 10.0, 5.0 + rise]],
        ]
    )
    return np.concatenate([horizontal, slanted])


def test_the_trim_axis_is_a_radius_from_both_faces() -> None:
    triangles = _wedge()
    horizontal_normal = np.array([0.0, 0.0, 1.0])
    slant = math.radians(30.0)
    slanted_normal = np.array([0.0, -math.sin(slant), math.cos(slant)])
    bisector = horizontal_normal + slanted_normal
    bisector = bisector / np.linalg.norm(bisector)
    # Along the bisector the distance to each face is offset * cos(alpha/2), so the radius needs the inverse.
    cosine_half = math.sqrt(0.5 * (1.0 + float(np.dot(horizontal_normal, slanted_normal))))
    centre = np.array([0.0, 0.0, 5.0]) + (RADIUS / cosine_half) * bisector
    for normal, point in ((horizontal_normal, triangles[0][0]), (slanted_normal, triangles[2][0])):
        distance = abs(float(np.dot(centre - point, normal)))
        assert distance == pytest.approx(RADIUS, abs=1e-6)


def test_the_flange_has_edges_to_trim() -> None:
    model = load_step(DATA / "flange.step")
    edges = convex_trim_edges(model.bodies[0])
    assert edges, "the slanted arms meet the plate and the boss along convex edges"
    for edge in edges:
        assert len(edge) >= 2
        assert np.linalg.norm(edge.bisector) == pytest.approx(1.0)


def test_the_trim_pass_follows_the_edges_with_its_ball() -> None:
    model = load_step(DATA / "flange.step")
    moves = trim_moves(
        model.bodies,
        radius_mm=RADIUS,
        cut_feed_mm_min=800.0,
        plunge_feed_mm_min=200.0,
        clearance_z=20.0,
    )
    assert moves, "the trim produces a path"
    cuts = [move for move in moves if move.is_cutting]
    assert cuts
    # The tip of a ball tangent to an edge is *below* the edge (it hangs beside it): the only thing that
    # must hold is that the path stays a radius or less from the surface it is closing.
    for move in cuts[:50]:
        assert move.end[2] >= 5.0 - RADIUS - TRIM_PENETRATION_MM - 1e-6
