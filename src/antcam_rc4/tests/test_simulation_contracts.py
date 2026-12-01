"""Tests for tool profiles and the backend-independent simulation contract."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from antcam_rc4.simulation import (
    BackendCapabilities,
    CollisionIssue,
    EngagementSample,
    MotionKind,
    Move,
    RemovalDelta,
    RestState,
    RevolvedToolProfile,
    SimulationResult,
    SimulationRunner,
    StockBounds,
    available_backends,
    create_backend,
    profile_from_tool,
    register_backend,
)


def test_stock_bounds_geometry() -> None:
    bounds = StockBounds(0.0, 0.0, 20.0, 10.0, 5.0, 0.0)
    assert bounds.width_x == 20.0
    assert bounds.width_y == 10.0
    assert bounds.height_z == 5.0
    assert bounds.center_xy == (10.0, 5.0)
    assert bounds.contains_xy(10.0, 5.0)
    assert not bounds.contains_xy(-1.0, 5.0)


def test_move_length_and_cutting_classification() -> None:
    cut = Move(MotionKind.CUT, (0.0, 0.0, 0.0), (3.0, 4.0, 0.0))
    rapid = Move(MotionKind.RAPID, (0.0, 0.0, 0.0), (3.0, 4.0, 0.0))
    assert cut.length_mm == pytest.approx(5.0)
    assert cut.is_cutting
    assert not rapid.is_cutting


def test_flat_and_ball_profiles() -> None:
    flat = RevolvedToolProfile("flat", 6.0)
    r = np.array([0.0, 2.9, 3.0, 3.1])
    z = flat.bottom_z(3.0, r, np.zeros_like(r))
    assert z[0] == pytest.approx(3.0)
    assert z[1] == pytest.approx(3.0)
    assert z[2] == pytest.approx(3.0)
    assert np.isinf(z[3])

    ball = RevolvedToolProfile("ball", 6.0)
    r = np.array([0.0, 1.5, 3.0])
    z = ball.bottom_z(3.0, r, np.zeros_like(r))
    assert z[0] == pytest.approx(3.0)
    assert z[1] == pytest.approx(3.0 + 3.0 - np.sqrt(9.0 - 2.25))
    assert z[2] == pytest.approx(6.0)


def test_bull_vbit_and_drill_profiles() -> None:
    bull = RevolvedToolProfile("bull", 10.0, corner_radius_mm=2.0)
    r = np.array([0.0, 3.0, 5.0])
    z = bull.bottom_z(3.0, r, np.zeros_like(r))
    assert z[0] == pytest.approx(3.0)
    assert z[1] == pytest.approx(3.0)
    assert z[2] == pytest.approx(5.0)

    vbit = RevolvedToolProfile("vbit", 6.0, v_angle_deg=90.0)
    r = np.array([0.0, 1.0])
    z = vbit.bottom_z(3.0, r, np.zeros_like(r))
    assert z[0] == pytest.approx(3.0)
    assert z[1] == pytest.approx(4.0)

    drill = RevolvedToolProfile("drill", 6.0, drill_point_angle_deg=90.0)
    r = np.array([0.0, 1.0, 3.0])
    z = drill.bottom_z(3.0, r, np.zeros_like(r))
    assert z[0] == pytest.approx(3.0)
    assert z[1] == pytest.approx(4.0)
    assert z[2] == pytest.approx(6.0)


def test_profile_from_tool_asset_like_object() -> None:
    tool = SimpleNamespace(
        kind="bull",
        diameter_mm=6.0,
        corner_radius_mm=1.0,
        v_angle_deg=None,
        tip_diameter_mm=0.0,
        center_cutting=True,
        plunge_capable=True,
    )
    profile = profile_from_tool(tool)
    assert profile.kind == "bull"
    assert profile.radius_mm == 3.0
    assert profile.center_cutting
    assert profile.plunge_capable


class _FakeBackend:
    """Minimal backend proving the runner does not depend on heightfields."""

    def __init__(self, bounds: StockBounds) -> None:
        self._bounds = bounds
        self.applied: list[Move] = []
        self.material = 1.0

    @property
    def bounds(self) -> StockBounds:
        return self._bounds

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            name="fake",
            supports_vertical_walls=True,
            supports_inclined_surfaces=True,
            supports_undercut=True,
            supports_rest_map=True,
            supports_engagement=True,
        )

    def apply_move(self, move: Move, tool) -> RemovalDelta:
        self.applied.append(move)
        self.material *= 0.5
        return RemovalDelta(removed_volume_mm3=0.5, changed=True)

    def rest_state(self, target_z_mm: float) -> RestState:
        return RestState(target_z_mm, 0.25)

    def engagement_at(self, point, tool) -> EngagementSample:
        return EngagementSample(point, 0.5, 1.0, 2.0, 10.0)

    def collision_checks(self, move, tool, move_index: int = 0) -> tuple[CollisionIssue, ...]:
        return ()

    def fingerprint(self) -> str:
        return "fake-fingerprint"

    def snapshot(self):
        return {"material": self.material}


def test_runner_is_backend_agnostic() -> None:
    bounds = StockBounds(0.0, 0.0, 10.0, 10.0, 5.0, 0.0)
    backend = _FakeBackend(bounds)
    tool = RevolvedToolProfile("flat", 3.0)
    moves = [Move(MotionKind.CUT, (0.0, 0.0, 2.0), (5.0, 0.0, 2.0))]
    result = SimulationRunner().run(backend, moves, tool)
    assert isinstance(result, SimulationResult)
    assert result.backend_name == "fake"
    assert result.removal.removed_volume_mm3 == pytest.approx(0.5)
    assert result.engagement.sample_count == 1
    assert result.fingerprint == "fake-fingerprint"
    assert result.snapshot == {"material": 0.5}
    assert len(backend.applied) == 1


def test_backend_registry_accepts_new_implementation() -> None:
    if "fake-test" not in available_backends():
        register_backend("fake-test", lambda bounds, config: _FakeBackend(bounds))
    backend = create_backend("fake-test", StockBounds(0.0, 0.0, 1.0, 1.0, 1.0, 0.0))
    assert backend.capabilities.name == "fake"
    assert "heightfield" in available_backends()
