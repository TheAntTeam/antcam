#!/usr/bin/env python3
"""OpenGL check for direct column removal.

No Matplotlib 3D: columns are converted to RenderMesh triangles and drawn by the
same OpenGL viewer used by the simulation playback.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from shapely.geometry import LineString, Polygon
from shapely.ops import triangulate

from antcam_rc4.simulation.experimental.local_columns import (
    ColumnPiece,
    build_initial_columns,
    classify_columns_for_tool,
)
from antcam_rc4.simulation.experimental.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.render import LineSegment, RenderMesh, RenderScene
from antcam_rc4.ui.simulation_viewer import SimulationViewer

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "reports" / "simulation" / "LOCAL_COLUMNS_GL_TEST.png"
OUT_JSON = ROOT / "docs" / "reports" / "simulation" / "LOCAL_COLUMNS_GL_TEST.json"


def _triangles_for_polygon(
    polygon: Polygon,
    z: float,
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    for triangle in triangulate(polygon):
        overlap = polygon.intersection(triangle)
        if overlap.is_empty:
            continue
        if abs(overlap.area - triangle.area) > max(1e-7, triangle.area * 1e-5):
            continue
        start = len(vertices)
        vertices.extend((x, y, z) for x, y in list(triangle.exterior.coords)[:3])
        triangles.append((start, start + 1, start + 2))
    return vertices, triangles


def _mesh_from_columns(
    columns: tuple[ColumnPiece, ...],
    name: str,
    color: tuple[float, float, float, float],
) -> RenderMesh:
    positions: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    for column in columns:
        top, top_triangles = _triangles_for_polygon(column.polygon, column.z1)
        bottom, bottom_triangles = _triangles_for_polygon(column.polygon, column.z0)
        offset = len(positions)
        positions.extend(top)
        triangles.extend((a + offset, b + offset, c + offset) for a, b, c in top_triangles)
        offset = len(positions)
        positions.extend(bottom)
        triangles.extend((a + offset, c + offset, b + offset) for a, b, c in bottom_triangles)
        base = list(column.polygon.exterior.coords)[:-1]
        for index in range(len(base)):
            nxt = (index + 1) % len(base)
            a = (base[index][0], base[index][1], column.z0)
            b = (base[nxt][0], base[nxt][1], column.z0)
            c = (base[nxt][0], base[nxt][1], column.z1)
            d = (base[index][0], base[index][1], column.z1)
            start = len(positions)
            positions.extend((a, b, c, a, c, d))
            triangles.extend(((start, start + 1, start + 2), (start + 3, start + 4, start + 5)))
    vertices = np.asarray(positions, dtype=np.float32)
    indices = np.asarray(triangles, dtype=np.int32)
    return RenderMesh(name, vertices, indices, color, face_count=len(columns))


def main() -> None:
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    tool = RevolvedToolProfile("flat", 6.0)
    mesh = build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        tool.radius_mm,
        LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )
    columns = build_initial_columns(mesh, path, tool, stock_top_z_mm=10.0, stock_bottom_z_mm=6.0)
    selection = classify_columns_for_tool(columns.columns, path, tool, 6.0)

    untouched_mesh = _mesh_from_columns(selection.untouched, "untouched", (0.52, 0.67, 0.82, 1.0))
    touched_mesh = _mesh_from_columns(selection.clipped, "touched", (0.95, 0.57, 0.20, 1.0))
    # The removed columns disappear; only their floor cap is kept.
    floor_mesh = _mesh_from_columns(
        tuple(
            ColumnPiece(column.polygon, column.z0, column.z0, column.source_cell, column.covered, "floor")
            for column in selection.removed
        ),
        "floor",
        (0.38, 0.43, 0.47, 1.0),
    )
    path_lines = tuple(
        LineSegment((start[0], start[1], 6.0), (end[0], end[1], 6.0), (0.85, 0.12, 0.12, 1.0))
        for start, end in zip(path.coords, list(path.coords)[1:], strict=False)
    )
    scene = RenderScene(
        meshes=(floor_mesh, untouched_mesh, touched_mesh),
        bbox_min=(0.0, 0.0, 0.0),
        bbox_max=(80.0, 60.0, 10.5),
        lines=path_lines,
        metadata=(("removed", len(selection.removed)), ("touched", len(selection.touched))),
    )

    checks = {
        "removed_fully_inside": all(column.polygon.distance(path) <= tool.radius_mm for column in selection.removed),
        "clipped_outside_tool": all(
            column.polygon.intersection(selection.swept).area <= 1e-7 for column in selection.clipped
        ),
        "touched_kept": all(column in selection.kept_columns for column in selection.clipped),
        "volume_conserved": abs(
            selection.remaining_volume_mm3
            + selection.removed_volume_mm3
            - sum(column.volume_mm3 for column in columns.columns)
        )
        <= 1e-6,
    }
    report = {**selection.to_dict(), "checks": checks}
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    app = QApplication.instance() or QApplication(sys.argv)
    viewer = SimulationViewer()
    viewer.resize(1100, 780)
    viewer.show()
    viewer.set_scene(scene, fit=True)

    def grab() -> None:
        viewer.grab().save(str(OUT))
        print(json.dumps(report, indent=2))
        print(f"image: {OUT}")
        app.quit()

    QTimer.singleShot(1200, grab)
    app.exec()


if __name__ == "__main__":
    main()
