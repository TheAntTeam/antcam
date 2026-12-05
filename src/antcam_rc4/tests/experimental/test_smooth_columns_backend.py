"""Tests for the experimental smooth-columns prototype (Shapely-based)."""

from __future__ import annotations

import pytest

from antcam_rc4.simulation.contracts import MotionKind, Move, StockBounds
from antcam_rc4.simulation.experimental.local_smooth import SmoothMeshSnapshot
from antcam_rc4.simulation.experimental.smooth_columns import (
    SmoothColumnsBackend,
    SmoothColumnsSettings,
)
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.render import make_scene, snapshot_to_mesh
from antcam_rc4.simulation.timeline import SimulationTimeline


def _backend(kind: str = "flat") -> tuple[SmoothColumnsBackend, RevolvedToolProfile, list[Move]]:
    stock = StockBounds(0.0, 0.0, 30.0, 30.0, 10.0, 0.0)
    tool = RevolvedToolProfile(kind, 4.0)
    moves = [
        Move(MotionKind.CUT, (8.0, 10.0, 6.0), (22.0, 10.0, 6.0)),
        Move(MotionKind.CUT, (22.0, 14.0, 6.0), (8.0, 14.0, 6.0)),
    ]
    backend = SmoothColumnsBackend.from_moves(
        stock,
        moves,
        tool,
        SmoothColumnsSettings(base_cell_mm=5.0, fine_cell_mm=0.5, fine_margin_mm=0.5),
    )
    return backend, tool, moves


def test_smooth_backend_covers_full_stock_and_removes_material() -> None:
    backend, tool, moves = _backend()
    initial = backend.volume_mm3()
    assert initial == pytest.approx(30.0 * 30.0 * 10.0, rel=1e-6)
    assert backend.mesh.cells
    assert backend.snapshot().element_count == len(backend.columns)
    for move in moves:
        delta = backend.apply_move(move, tool)
        assert delta.changed
    assert backend.removed_volume_mm3 > 0.0
    assert backend.volume_mm3() < initial


def test_smooth_snapshot_render_and_timeline() -> None:
    backend, tool, moves = _backend("ball")
    snapshot = backend.snapshot()
    assert isinstance(snapshot, SmoothMeshSnapshot)
    mesh = snapshot_to_mesh(snapshot)
    assert mesh.triangle_count > 0
    scene = make_scene(snapshot, tool, (10.0, 10.0, 9.0), path_segments=(((8.0, 10.0, 9.0), (22.0, 10.0, 9.0)),))
    assert len(scene.meshes) == 3
    timeline = SimulationTimeline.build(backend, moves, tool, step_mm=5.0)
    assert timeline.frames
    assert timeline.frames[-1].volume_mm3 < timeline.frames[0].volume_mm3
    assert timeline.frames[-1].snapshot.element_count > 0


def test_smooth_backend_rest_engagement_and_fingerprint() -> None:
    backend, tool, moves = _backend()
    for move in moves:
        backend.apply_move(move, tool)
    rest = backend.rest_state(6.0)
    assert rest.excess_volume_mm3 > 0.0
    sample = backend.engagement_at((20.0, 20.0, 6.0), tool)
    assert sample.axial_engagement_mm > 0.0
    assert backend.fingerprint() == backend.fingerprint()


def test_vbit_uses_stock_level_cone_envelope() -> None:
    import math

    from shapely.geometry import Point

    stock = StockBounds(0.0, 0.0, 30.0, 30.0, 10.0, 0.0)
    tool = RevolvedToolProfile("vbit", 6.0, v_angle_deg=30.0)
    move = Move(MotionKind.CUT, (8.0, 15.0, 6.5), (22.0, 15.0, 6.5))
    backend = SmoothColumnsBackend.from_moves(
        stock,
        [move],
        tool,
        SmoothColumnsSettings(base_cell_mm=5.0, fine_cell_mm=0.5, fine_margin_mm=0.5),
    )
    backend.apply_move(move, tool)

    expected_radius = (stock.top_z - 6.5) * math.tan(math.radians(15.0))
    at_center = [col for col in backend.columns if col.polygon.covers(Point(15.0, 15.0))]
    assert at_center
    assert min(col.top_z_min for col in at_center) == pytest.approx(6.5, abs=0.05)

    # A column just outside the stock-level cone must stay at stock height.
    outside = Point(15.0, 15.0 + expected_radius + 1.0)
    outside_columns = [col for col in backend.columns if col.polygon.covers(outside)]
    assert outside_columns
    assert all(col.top_z_max == pytest.approx(stock.top_z) for col in outside_columns)
