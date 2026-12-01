"""Tests for the continuous-top local column model (no Z layers)."""

from __future__ import annotations

import pytest
from shapely.geometry import LineString
from shapely.ops import unary_union

from antcam_rc4.simulation.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.local_smooth import build_smooth_columns
from antcam_rc4.simulation.profiles import RevolvedToolProfile


def _mesh(path):
    return build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        3.0,
        LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )


def test_flat_smooth_columns_have_no_z_layers() -> None:
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    result = build_smooth_columns(
        _mesh(path),
        path,
        RevolvedToolProfile("flat", 6.0),
        6.0,
        stock_top_z_mm=10.0,
    )
    assert result.columns
    assert result.touched_sources
    cut = [column for column in result.columns if column.kind == "cut"]
    stock = [column for column in result.columns if column.kind == "stock"]
    assert cut and stock
    assert all(column.top_z_min == pytest.approx(6.0) for column in cut)
    assert all(
        min(abs(point[2] - 6.0), abs(point[2] - 10.0)) <= 1e-6
        for column in cut
        for point in column.top
    )
    assert all(column.top_z_min == pytest.approx(10.0) for column in stock)
    source = {cell.index: cell.polygon for cell in result.mesh.cells}
    for index, original in source.items():
        pieces = [column.polygon for column in result.columns if column.source_cell == index]
        if not pieces:
            continue
        covered = unary_union(pieces)
        assert covered.symmetric_difference(original).area <= max(1e-7, original.area * 1e-6)


def test_ball_smooth_top_varies_within_cells() -> None:
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    result = build_smooth_columns(
        _mesh(path),
        path,
        RevolvedToolProfile("ball", 6.0),
        8.5,
        stock_top_z_mm=10.0,
    )
    cut = [column for column in result.columns if column.kind == "cut"]
    assert cut
    assert any(column.top_z_max - column.top_z_min > 0.1 for column in cut)
    assert all(column.top_z_min >= 8.5 - 1e-9 for column in cut)
    assert all(column.top_z_max <= 10.0 + 1e-9 for column in cut)


def test_vbit_smooth_top_varies_within_cells() -> None:
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    result = build_smooth_columns(
        _mesh(path),
        path,
        RevolvedToolProfile("vbit", 6.0, v_angle_deg=30.0),
        6.0,
        stock_top_z_mm=10.0,
    )
    cut = [column for column in result.columns if column.kind == "cut"]
    assert cut
    assert any(column.top_z_max - column.top_z_min > 0.05 for column in cut)
