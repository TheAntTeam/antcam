"""Same contract, same checks for every production simulation backend (ADR-002)."""

from __future__ import annotations

import math
from collections.abc import Callable

import pytest

from antcam_rc4.simulation import (
    CollisionKind,
    MotionKind,
    Move,
    RevolvedToolProfile,
    SimulationBackend,
    StockBounds,
    create_backend,
    simulate,
    snapshot_to_mesh,
)

STOCK = StockBounds(0.0, 0.0, 30.0, 20.0, 10.0, 0.0)
FLAT = RevolvedToolProfile("flat", 4.0, center_cutting=True, plunge_capable=True)
PASS = (Move(MotionKind.CUT, (8.0, 10.0, 7.0), (22.0, 10.0, 7.0), 600.0),)
# Stadium (14 mm pass, r=2) × 3 mm depth.
PASS_VOLUME = (14.0 * 4.0 + math.pi * 2.0**2) * 3.0

Factory = Callable[[tuple[Move, ...], RevolvedToolProfile], SimulationBackend]

#: Label → (name the backend reports, factory). The label of the bricked variant says so, the name it
#: reports is the backend's: the same engine, held in bricks instead of a dense array (step D2).
BACKENDS: dict[str, tuple[str, Factory]] = {
    "heightfield": ("heightfield", lambda moves, tool: create_backend("heightfield", STOCK, {"resolution_mm": 0.1})),
    # ADR-003: the 3-D verification backend. Same checks, so it cannot drift from the others.
    "sdf": ("sdf", lambda moves, tool: create_backend("sdf", STOCK, {"resolution_mm": 0.1})),
    "sdf_narrow_band": (
        "sdf",
        lambda moves, tool: create_backend("sdf", STOCK, {"resolution_mm": 0.1, "narrow_band": True}),
    ),
    "smooth_columns": (
        "smooth_columns",
        lambda moves, tool: create_backend(
            "smooth_columns",
            STOCK,
            {"moves": moves, "tool": tool, "settings": {"base_cell_mm": 5.0, "fine_cell_mm": 0.25}},
        ),
    ),
}


@pytest.fixture(params=sorted(BACKENDS))
def make(request: pytest.FixtureRequest) -> tuple[str, Factory]:
    name, factory = BACKENDS[request.param]
    return name, factory


def test_constant_z_pass_removes_the_exact_volume(make: tuple[str, Factory]) -> None:
    name, factory = make
    backend = factory(PASS, FLAT)
    assert backend.capabilities.name == name
    result = simulate(backend, PASS, FLAT)
    assert result.removal.removed_volume_mm3 == pytest.approx(PASS_VOLUME, rel=0.02)
    assert result.cut_length_mm == pytest.approx(14.0)
    assert result.engagement.sample_count == 1


def test_simulation_is_deterministic(make: tuple[str, Factory]) -> None:
    _, factory = make
    first = simulate(factory(PASS, FLAT), PASS, FLAT)
    second = simulate(factory(PASS, FLAT), PASS, FLAT)
    assert first.fingerprint == second.fingerprint
    assert first.removal.removed_volume_mm3 == second.removal.removed_volume_mm3


def test_rest_state_reports_material_above_target(make: tuple[str, Factory]) -> None:
    _, factory = make
    result = simulate(factory(PASS, FLAT), PASS, FLAT, target_z_mm=7.0)
    stock_above = STOCK.width_x * STOCK.width_y * 3.0
    assert result.rest_state.excess_volume_mm3 == pytest.approx(stock_above - PASS_VOLUME, rel=0.03)
    assert result.rest_state.regions


def test_tip_below_stock_is_a_collision(make: tuple[str, Factory]) -> None:
    _, factory = make
    deep = (Move(MotionKind.CUT, (8.0, 10.0, -1.0), (22.0, 10.0, -1.0), 600.0),)
    result = simulate(factory(deep, FLAT), deep, FLAT)
    assert any(issue.kind is CollisionKind.TIP_BELOW_STOCK for issue in result.collisions)


def test_snapshot_renders(make: tuple[str, Factory]) -> None:
    _, factory = make
    backend = factory(PASS, FLAT)
    simulate(backend, PASS, FLAT)
    mesh = snapshot_to_mesh(backend.snapshot())
    assert mesh.triangle_count > 0
    assert float(mesh.vertices[:, 2].min()) == pytest.approx(STOCK.bottom_z)


RAMP = (Move(MotionKind.CUT, (8.0, 10.0, 10.0), (22.0, 10.0, 7.0), 600.0),)


def test_heightfield_follows_3d_moves() -> None:
    backend = create_backend("heightfield", STOCK, {"resolution_mm": 0.1})
    removed = simulate(backend, RAMP, FLAT).removal.removed_volume_mm3
    # Ramp from the top to 3 mm deep: about half the constant-Z volume.
    assert 0.4 * PASS_VOLUME < removed < 0.65 * PASS_VOLUME
