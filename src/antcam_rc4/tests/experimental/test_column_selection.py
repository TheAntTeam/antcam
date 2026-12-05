"""Tests for direct column removal without shell/clipping."""

from __future__ import annotations

import pytest
from shapely.geometry import LineString

from antcam_rc4.simulation.experimental.local_columns import (
    build_initial_columns,
    classify_columns_for_tool,
)
from antcam_rc4.simulation.experimental.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.profiles import RevolvedToolProfile


def _selection():
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    mesh = build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        3.0,
        LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )
    columns = build_initial_columns(
        mesh,
        path,
        RevolvedToolProfile("flat", 6.0),
        stock_top_z_mm=10.0,
        stock_bottom_z_mm=6.0,
    )
    return path, columns, classify_columns_for_tool(columns.columns, path, columns.tool, 6.0)


def test_fully_covered_columns_are_removed_and_partial_kept() -> None:
    _, columns, selection = _selection()
    assert selection.removed
    assert selection.touched
    assert selection.untouched
    assert len(selection.kept_columns) + len(selection.removed) == len(columns.columns)
    assert all(column.polygon.distance(selection.toolpath) <= selection.tool_radius_mm for column in selection.removed)
    swept = selection.toolpath.buffer(selection.tool_radius_mm)
    assert all(column.polygon.intersects(swept) for column in selection.touched)
    assert selection.clipped
    assert all(column.polygon.intersection(selection.swept).area <= 1e-7 for column in selection.clipped)
    assert all(column.height == pytest.approx(4.0) for column in selection.kept_columns)
    assert selection.removed_volume_mm3 > 0.0
    assert selection.remaining_volume_mm3 > 0.0


def test_removed_columns_are_exactly_full_height() -> None:
    _, columns, selection = _selection()
    removed = selection.removed
    assert removed
    assert all(column.z0 == pytest.approx(6.0) for column in removed)
    assert all(column.z1 == pytest.approx(10.0) for column in removed)
    # No clipping is applied to kept columns.
    assert all(column.z1 == pytest.approx(10.0) for column in selection.kept_columns)
