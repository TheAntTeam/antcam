"""Tests for the first material backend: regular-grid heightfield."""

from __future__ import annotations

import numpy as np
import pytest

from antcam_rc4.simulation import (
    CollisionKind,
    HeightfieldBackend,
    HeightfieldSettings,
    MotionKind,
    Move,
    RevolvedToolProfile,
    StockBounds,
    create_backend,
    simulate,
)

BOUNDS = StockBounds(0.0, 0.0, 20.0, 10.0, 5.0, 0.0)


def _flat(radius: float = 2.0) -> RevolvedToolProfile:
    return RevolvedToolProfile("flat", radius * 2.0)


def test_grid_initialization_and_clamp() -> None:
    backend = HeightfieldBackend(BOUNDS, HeightfieldSettings(resolution_mm=1.0))
    assert backend.shape == (10, 20)
    assert backend.resolution_mm == pytest.approx(1.0)
    assert np.allclose(backend.z, 5.0)
    assert backend.volume_mm3() == pytest.approx(20.0 * 10.0 * 5.0)
    assert backend.fingerprint() == backend.fingerprint()

    clamped = HeightfieldBackend(
        StockBounds(0.0, 0.0, 100.0, 100.0, 5.0, 0.0),
        HeightfieldSettings(resolution_mm=0.1, max_cells=1000),
    )
    assert clamped.shape[0] * clamped.shape[1] <= 1000
    assert clamped.resolution_mm > 0.1
    assert clamped.warnings


def test_flat_cut_removes_material_only_inside_radius() -> None:
    backend = HeightfieldBackend(BOUNDS, HeightfieldSettings(resolution_mm=0.5))
    tool = _flat(2.0)
    move = Move(MotionKind.CUT, (5.0, 5.0, 3.0), (15.0, 5.0, 3.0))
    delta = backend.apply_move(move, tool)
    assert delta.changed
    assert delta.removed_volume_mm3 > 0.0
    assert backend.height_at(10.0, 5.0) == pytest.approx(3.0, abs=0.05)
    assert backend.height_at(10.0, 8.0) == pytest.approx(5.0, abs=0.05)
    assert backend.volume_mm3() < 20.0 * 10.0 * 5.0


def test_ball_cut_has_rounded_profile() -> None:
    backend = HeightfieldBackend(BOUNDS, HeightfieldSettings(resolution_mm=0.5))
    tool = RevolvedToolProfile("ball", 6.0)
    backend.apply_move(Move(MotionKind.CUT, (5.0, 5.0, 3.0), (15.0, 5.0, 3.0)), tool)
    center = backend.height_at(10.0, 5.0)
    edge = backend.height_at(10.0, 6.5)
    assert center == pytest.approx(3.0, abs=0.1)
    assert edge > center
    assert edge <= 5.0


def test_rapid_does_not_remove_material() -> None:
    backend = HeightfieldBackend(BOUNDS, HeightfieldSettings(resolution_mm=1.0))
    before = backend.volume_mm3()
    delta = backend.apply_move(
        Move(MotionKind.RAPID, (5.0, 5.0, 5.0), (15.0, 5.0, 5.0)),
        _flat(),
    )
    assert not delta.changed
    assert backend.volume_mm3() == pytest.approx(before)


def test_rest_map_and_engagement() -> None:
    backend = HeightfieldBackend(BOUNDS, HeightfieldSettings(resolution_mm=0.5))
    tool = _flat(2.0)
    backend.apply_move(Move(MotionKind.CUT, (5.0, 5.0, 3.0), (15.0, 5.0, 3.0)), tool)
    rest = backend.rest_state(3.0)
    assert rest.excess_volume_mm3 > 0.0
    assert rest.regions
    assert any(region.max_excess_mm > 0.0 for region in rest.regions)

    inside = backend.engagement_at((10.0, 5.0, 2.0), tool)
    outside = backend.engagement_at((10.0, 20.0, 4.0), tool)
    assert inside.radial_fraction > 0.0
    assert inside.axial_engagement_mm > 0.0
    assert outside.radial_fraction == 0.0


def test_collision_checks() -> None:
    backend = HeightfieldBackend(BOUNDS, HeightfieldSettings(resolution_mm=1.0))
    tool = _flat()
    rapid = backend.collision_checks(
        Move(MotionKind.RAPID, (5.0, 5.0, 3.0), (15.0, 5.0, 3.0)),
        tool,
    )
    assert any(issue.kind is CollisionKind.RAPID_THROUGH_MATERIAL for issue in rapid)

    # A Z-map cannot resolve below its own cell: an intrusion smaller than one cell is the grid, not the
    # process, and reporting it would make every retract from a cut surface a collision.
    graze = backend.collision_checks(
        Move(MotionKind.RAPID, (5.0, 5.0, 4.5), (15.0, 5.0, 4.5)),
        tool,
    )
    assert not any(issue.kind is CollisionKind.RAPID_THROUGH_MATERIAL for issue in graze)

    plunge = backend.collision_checks(
        Move(MotionKind.PLUNGE, (5.0, 5.0, 5.0), (5.0, 5.0, 3.0)),
        tool,
    )
    assert any(issue.kind is CollisionKind.PLUNGE_WITHOUT_CAPABILITY for issue in plunge)

    below = backend.collision_checks(
        Move(MotionKind.CUT, (5.0, 5.0, -1.0), (15.0, 5.0, -1.0)),
        tool,
    )
    assert any(issue.kind is CollisionKind.TIP_BELOW_STOCK for issue in below)


def test_snapshot_is_independent_and_registry_exposes_backend() -> None:
    backend = HeightfieldBackend(BOUNDS, HeightfieldSettings(resolution_mm=1.0))
    snapshot = backend.snapshot()
    backend.apply_move(Move(MotionKind.CUT, (5.0, 5.0, 3.0), (15.0, 5.0, 3.0)), _flat())
    assert snapshot.z[5, 10] == pytest.approx(5.0)
    assert backend.z[5, 10] < 5.0

    registry_backend = create_backend("heightfield", BOUNDS, {"resolution_mm": 1.0})
    assert isinstance(registry_backend, HeightfieldBackend)

    result = simulate(
        HeightfieldBackend(BOUNDS, HeightfieldSettings(resolution_mm=1.0)),
        [Move(MotionKind.CUT, (5.0, 5.0, 3.0), (15.0, 5.0, 3.0))],
        _flat(),
        target_z_mm=3.0,
    )
    assert result.backend_name == "heightfield"
    assert result.removal.changed
    assert result.rest_state.excess_volume_mm3 > 0.0
