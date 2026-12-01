"""Tests for the local corridor mesh: mesh only near the toolpath."""

from __future__ import annotations

import pytest
from shapely.geometry import LineString, box

from antcam_rc4.simulation.local_corridor import (
    LocalCorridorSettings,
    build_local_corridor,
    remove_tool_from_corridor,
)


def _path() -> LineString:
    return LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])


def _mesh(settings: LocalCorridorSettings | None = None):
    return build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        _path(),
        3.0,
        settings or LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )


def test_local_mesh_is_restricted_to_corridor() -> None:
    mesh = _mesh()
    assert mesh.cells
    assert mesh.area_mm2 == pytest.approx(mesh.corridor.area, rel=1e-6)
    assert all(
        mesh.corridor.intersection(cell.polygon).area == pytest.approx(cell.area_mm2)
        for cell in mesh.cells
    )
    assert mesh.area_mm2 < 80.0 * 60.0
    assert mesh.fine_cells > 0
    assert any(cell.fine for cell in mesh.cells)
    assert any(not cell.fine for cell in mesh.cells)
    assert all(box(*cell.source_cell).intersects(mesh.fine_band) for cell in mesh.cells if cell.fine)


def test_local_removal_keeps_outside_corridor_untouched() -> None:
    mesh = _mesh()
    result = remove_tool_from_corridor(mesh, tool_radius_mm=3.0)
    assert result.removed
    assert result.partial
    assert result.remaining_pieces
    assert all(result.swept.covers(cell.polygon) for cell in result.removed)
    assert all(not result.swept.covers(cell.polygon) for cell in result.partial)
    assert all(cell.polygon.disjoint(result.swept) for cell in result.untouched)
    assert all(
        piece.polygon.intersection(result.swept).area <= 1e-7 for piece in result.remaining_pieces
    )
    assert result.removed_area_mm2 + result.remaining_area_mm2 == pytest.approx(mesh.area_mm2)
    assert result.removed_area_mm2 == pytest.approx(result.swept.area, rel=1e-6)
    # Outside the corridor there is no mesh, but it remains untouched stock.
    outside_area = 80.0 * 60.0 - mesh.area_mm2
    assert outside_area > 0.0


def test_local_mesh_is_smaller_than_full_stock_mesh() -> None:
    mesh = _mesh()
    # A full-stock mesh at 2.5 mm would be much larger; the local mesh is only
    # the corridor, even if its cells are fine near the path.
    assert mesh.area_mm2 < 0.5 * 80.0 * 60.0
    assert len(mesh.cells) < 1500
