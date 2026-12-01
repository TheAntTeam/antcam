"""Tests for the local Z refinement at the toolpath plane."""

from __future__ import annotations

import pytest
from shapely.geometry import LineString

from antcam_rc4.simulation.local_columns_z import build_z_refined_columns
from antcam_rc4.simulation.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.profiles import RevolvedToolProfile


def _result():
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    mesh = build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        3.0,
        LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )
    return build_z_refined_columns(
        mesh,
        path,
        RevolvedToolProfile("flat", 6.0),
        6.0,
        stock_top_z_mm=10.0,
        stock_bottom_z_mm=0.0,
        layer_height_mm=1.0,
    )


def test_z_plane_at_path_and_refined_layers_above() -> None:
    result = _result()
    assert result.z_levels == (6.0, 7.0, 8.0, 9.0, 10.0)
    assert result.removed
    assert result.columns
    assert result.touched_sources
    # Base columns end exactly at the path plane.
    assert any(column.kind == "base" and column.z1 == pytest.approx(6.0) for column in result.columns)
    # Removed layers are above the path plane.
    assert all(column.z0 >= 6.0 for column in result.removed)
    # Clipped upper layers are outside the swept footprint.
    assert all(
        column.polygon.intersection(result.swept).area <= 1e-7
        for column in result.columns
        if column.kind == "clipped"
    )


def test_z_refinement_conserves_volume() -> None:
    result = _result()
    assert result.remaining_volume_mm3 + result.removed_volume_mm3 == pytest.approx(
        result.initial_volume_mm3, rel=1e-6
    )
    assert result.removed_volume_mm3 > 0.0
    assert result.remaining_volume_mm3 > 0.0
    # Flat tool at Z6: removed volume is the swept footprint for 4 mm of height.
    assert result.removed_volume_mm3 == pytest.approx(result.swept.area * 4.0, rel=1e-4)
