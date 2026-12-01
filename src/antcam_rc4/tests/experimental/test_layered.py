"""Tests for Z-layered removal using the 2D reference mesh."""

from __future__ import annotations

import pytest
from shapely.geometry import LineString

from antcam_rc4.simulation.experimental.layered import build_layered_removal
from antcam_rc4.simulation.experimental.planar import PlanarMeshSettings, build_planar_mesh
from antcam_rc4.simulation.profiles import RevolvedToolProfile


def _path() -> LineString:
    return LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])


def test_layered_removal_partial_layers_are_clipped() -> None:
    path = _path()
    tool = RevolvedToolProfile("ball", 6.0)
    mesh = build_planar_mesh(
        (0.0, 0.0, 80.0, 60.0),
        path,
        tool.footprint_radius_mm(),
        PlanarMeshSettings(base_cell_mm=10.0, min_cell_mm=1.25, refine_margin_mm=1.0),
    )
    layered = build_layered_removal(
        mesh,
        path,
        tool,
        8.5,
        z_bottom=0.0,
        z_top=10.0,
        layer_height=0.5,
    )
    assert layered.layers
    assert layered.touched_layers
    assert any(layer.removal.partial for layer in layered.touched_layers)
    assert all(layer.removal.removed or layer.removal.partial for layer in layered.touched_layers)
    # Layers below the tip are untouched.
    below = [layer for layer in layered.layers if layer.z1 <= 8.5 + 1e-9]
    assert below
    assert all(not layer.removal.removed and not layer.removal.partial for layer in below)
    # No remaining piece may sit inside the swept area.
    for layer in layered.touched_layers:
        assert all(
            piece.polygon.intersection(layer.removal.swept_area).area <= 1e-7
            for piece in layer.removal.remaining_pieces
        )
        assert layer.removed_area_mm2 + layer.remaining_area_mm2 == pytest.approx(80.0 * 60.0)


def test_layered_volume_is_conserved() -> None:
    path = _path()
    tool = RevolvedToolProfile("ball", 6.0)
    mesh = build_planar_mesh(
        (0.0, 0.0, 80.0, 60.0),
        path,
        tool.footprint_radius_mm(),
        PlanarMeshSettings(base_cell_mm=10.0, min_cell_mm=1.25),
    )
    layered = build_layered_removal(mesh, path, tool, 8.5, z_bottom=0.0, z_top=10.0, layer_height=0.5)
    total = layered.removed_volume_mm3 + layered.remaining_volume_mm3
    assert total == pytest.approx(80.0 * 60.0 * 10.0, rel=1e-6)
