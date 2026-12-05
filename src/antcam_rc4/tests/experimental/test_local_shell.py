"""Tests for the closed shell around local 2.5D columns."""

from __future__ import annotations

import pytest
from shapely.geometry import LineString

from antcam_rc4.simulation.experimental.local_columns import build_local_columns
from antcam_rc4.simulation.experimental.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.experimental.local_shell import build_local_shell
from antcam_rc4.simulation.profiles import RevolvedToolProfile


def _shell():
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    mesh = build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        3.0,
        LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )
    columns = build_local_columns(
        mesh,
        path,
        RevolvedToolProfile("ball", 6.0),
        8.5,
        stock_top_z_mm=10.0,
    )
    return mesh, columns, build_local_shell(columns)


def test_shell_has_top_bottom_and_sides() -> None:
    mesh, columns, shell = _shell()
    assert shell.faces
    assert shell.top_faces == len(columns.columns)
    assert shell.bottom_faces == len(columns.columns)
    assert shell.side_faces > 0
    assert shell.top_area_mm2 == pytest.approx(mesh.area_mm2)
    assert shell.bottom_area_mm2 == pytest.approx(mesh.area_mm2)
    assert shell.wall_area_mm2 > 0.0
    assert shell.volume_mm3 == pytest.approx(columns.volume_mm3)


def test_shell_has_no_free_boundary_edges() -> None:
    _, _, shell = _shell()
    assert shell.closed
    assert all(count % 2 == 0 for count in shell.edge_incidence().values())


def test_shell_reports_internal_shared_faces() -> None:
    _, _, shell = _shell()
    # Each column is closed individually; shared internal faces are kept in this
    # first shell. They can be deduplicated later without changing the volume.
    assert shell.side_faces > 0
    assert shell.side_faces < 4 * len(shell.columns.columns)
