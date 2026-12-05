"""Tests for the local 2.5D column model."""

from __future__ import annotations

import pytest
from shapely.geometry import LineString

from antcam_rc4.simulation.experimental.local_columns import build_local_columns
from antcam_rc4.simulation.experimental.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.profiles import RevolvedToolProfile


def _mesh():
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    mesh = build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        3.0,
        LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )
    return path, mesh


def test_flat_local_columns_lower_only_inside_sweep() -> None:
    path, mesh = _mesh()
    tool = RevolvedToolProfile("flat", 6.0)
    result = build_local_columns(mesh, path, tool, 6.0, stock_top_z_mm=10.0)
    assert result.columns
    assert result.cut
    assert all(column.z1 == pytest.approx(6.0) for column in result.cut)
    assert all(column.z1 == pytest.approx(10.0) for column in result.columns if not column.covered)
    assert result.removed_volume_mm3 == pytest.approx(result.swept.area * 4.0, rel=1e-6)
    assert result.volume_mm3 < result.initial_volume_mm3


def test_ball_local_columns_have_profile_and_area_conservation() -> None:
    path, mesh = _mesh()
    tool = RevolvedToolProfile("ball", 6.0)
    result = build_local_columns(mesh, path, tool, 8.5, stock_top_z_mm=10.0)
    assert result.columns
    assert result.cut
    assert any(column.z1 > 8.5 for column in result.cut)
    assert all(column.z1 <= 10.0 for column in result.columns)
    assert all(column.z1 >= 8.5 - 1e-9 for column in result.cut)
    assert sum(column.area_mm2 for column in result.columns) == pytest.approx(mesh.area_mm2)
    assert result.volume_mm3 < result.initial_volume_mm3
    assert result.removed_volume_mm3 > 0.0


def test_tool_through_bottom_removes_columns() -> None:
    path, mesh = _mesh()
    tool = RevolvedToolProfile("flat", 6.0)
    result = build_local_columns(mesh, path, tool, -1.0, stock_top_z_mm=10.0)
    assert result.removed
    assert all(column.covered for column in result.removed)
    assert result.volume_mm3 < result.initial_volume_mm3
