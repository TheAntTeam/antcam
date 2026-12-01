"""Tests for the first 3D local swept-tube reference."""

from __future__ import annotations

import math

import pytest

from antcam_rc4.simulation.swept_tube import SweptTubeSettings, build_swept_tube


def test_swept_tube_is_local_and_removes_inner_cylinder() -> None:
    result = build_swept_tube(
        3.0,
        20.0,
        settings=SweptTubeSettings(
            cross_base_cell_mm=10.0,
            cross_min_cell_mm=1.25,
            fine_margin_mm=1.0,
            outer_margin_mm=3.0,
        ),
    )
    assert result.cells
    assert result.removed
    assert result.partial
    assert result.prisms
    assert result.fine_band.area > 0.0
    assert all(result.corridor.intersection(cell.polygon).area == pytest.approx(cell.area_mm2) for cell in result.cells)
    assert all(result.tool_circle.covers(cell.polygon) for cell in result.removed)
    assert all(not result.tool_circle.covers(cell.polygon) for cell in result.partial)
    assert all(
        polygon.intersection(result.tool_circle).area <= 1e-7
        for polygon in result.remaining_triangles
    )
    assert result.cross_section_area_mm2 == pytest.approx(result.corridor.area, rel=1e-6)
    assert result.removed_area_mm2 + result.remaining_area_mm2 == pytest.approx(result.corridor.area)
    assert result.removed_area_mm2 == pytest.approx(math.pi * 3.0 * 3.0, rel=2e-3)
    assert result.removed_volume_mm3 == pytest.approx(result.removed_area_mm2 * 20.0)


def test_swept_tube_prism_volume_matches_cross_section() -> None:
    result = build_swept_tube(3.0, 20.0)
    prism_volume = sum(prism.volume_mm3 for prism in result.prisms)
    assert prism_volume == pytest.approx(result.remaining_volume_mm3, rel=1e-6)
    assert prism_volume == pytest.approx(result.remaining_area_mm2 * 20.0, rel=1e-6)
