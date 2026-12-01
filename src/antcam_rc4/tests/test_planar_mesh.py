"""Tests for the isolated 2D non-conforming mesh / tool sweep reference."""

from __future__ import annotations

import pytest
from shapely.geometry import LineString

from antcam_rc4.simulation.planar import (
    PlanarMeshSettings,
    build_planar_mesh,
    remove_tool_sweep,
    tool_touched_cells,
)


def _path() -> LineString:
    return LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])


def test_planar_mesh_is_nonconforming_and_refines_near_path() -> None:
    mesh = build_planar_mesh(
        (0.0, 0.0, 80.0, 60.0),
        _path(),
        3.0,
        PlanarMeshSettings(base_cell_mm=10.0, min_cell_mm=1.25, refine_margin_mm=1.0),
    )
    sizes = mesh.size_histogram
    assert sizes[10.0] > 0
    assert sizes[5.0] > 0
    assert sizes[1.25] > 0
    assert len(mesh.cells) > 100
    assert mesh.area_mm2 == pytest.approx(80.0 * 60.0)

    # Every finest cell must be in the refinement band.
    fine = [cell for cell in mesh.cells if cell.size <= 1.25 + 1e-9]
    assert fine
    assert any(cell.polygon.intersects(mesh.refine_band) for cell in fine)
    # Fine cells that do not themselves intersect the band are its immediate
    # quadtree children; they must still be close to it.
    assert all(cell.polygon.distance(mesh.refine_band) <= 2.5 + 1e-6 for cell in fine)
    # Far cells remain coarse.
    coarse = [cell for cell in mesh.cells if cell.size >= 10.0 - 1e-9]
    assert coarse
    assert any(not cell.polygon.intersects(mesh.refine_band) for cell in coarse)


def test_tool_sweep_marks_intersecting_cells() -> None:
    path = _path()
    mesh = build_planar_mesh(
        (0.0, 0.0, 80.0, 60.0),
        path,
        3.0,
        PlanarMeshSettings(base_cell_mm=10.0, min_cell_mm=1.25),
    )
    touch = tool_touched_cells(mesh, path, 3.0)
    assert touch.touched
    assert all(cell.polygon.intersects(touch.swept_area) for cell in touch.touched)
    assert touch.touched_area_mm2 >= float(touch.swept_area.area)
    assert sorted(cell.index for cell in touch.touched) == [cell.index for cell in touch.touched]

    # Every cell intersecting the swept disk is in the reported set.
    expected = {
        cell.index
        for cell in mesh.cells
        if cell.polygon.intersects(touch.swept_area)
    }
    assert expected == {cell.index for cell in touch.touched}


def test_tool_radius_changes_touched_set() -> None:
    path = _path()
    mesh = build_planar_mesh(
        (0.0, 0.0, 80.0, 60.0),
        path,
        3.0,
        PlanarMeshSettings(base_cell_mm=10.0, min_cell_mm=1.25),
    )
    small = tool_touched_cells(mesh, path, 2.0)
    large = tool_touched_cells(mesh, path, 4.0)
    assert len(large.touched) >= len(small.touched)
    assert large.swept_area.area > small.swept_area.area


def test_removal_fully_inside_vs_partial_cells() -> None:
    path = _path()
    radius = 3.0
    mesh = build_planar_mesh(
        (0.0, 0.0, 80.0, 60.0),
        path,
        radius,
        PlanarMeshSettings(base_cell_mm=10.0, min_cell_mm=1.25),
    )
    result = remove_tool_sweep(mesh, path, radius)
    assert result.removed
    assert result.partial
    assert result.remaining_pieces
    assert all(result.swept_area.covers(cell.polygon) for cell in result.removed)
    assert all(cell.polygon.intersects(result.swept_area) for cell in result.partial)
    assert all(not result.swept_area.covers(cell.polygon) for cell in result.partial)
    assert all(cell.polygon.disjoint(result.swept_area) for cell in result.untouched)
    assert all(
        piece.polygon.intersection(result.swept_area).area <= 1e-7
        for piece in result.remaining_pieces
    )
    assert all(len(piece.polygon.exterior.coords) == 4 for piece in result.remaining_pieces)
    assert result.remaining_area_mm2 + result.removed_area_mm2 == pytest.approx(80.0 * 60.0)
