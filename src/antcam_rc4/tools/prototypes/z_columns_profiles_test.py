#!/usr/bin/env python3
"""OpenGL check for Z-refined columns with V-bit and ball-nose tools."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from shapely.geometry import LineString, Polygon
from shapely.ops import triangulate

from antcam_rc4.simulation.experimental.local_columns import ColumnPiece
from antcam_rc4.simulation.experimental.local_columns_z import _effective_radius, build_z_refined_columns
from antcam_rc4.simulation.experimental.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.render import LineSegment, RenderMesh, RenderScene
from antcam_rc4.ui.simulation_viewer import SimulationViewer

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "reports" / "simulation"


def _triangles(polygon: Polygon, z: float):
    vertices = []
    triangles = []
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


def _mesh(
    columns: tuple[ColumnPiece, ...],
    name: str,
    color: tuple[float, float, float, float],
) -> RenderMesh:
    positions = []
    triangles = []
    for column in columns:
        top, top_triangles = _triangles(column.polygon, column.z1)
        bottom, bottom_triangles = _triangles(column.polygon, column.z0)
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
    return RenderMesh(
        name,
        np.asarray(positions, dtype=np.float32),
        np.asarray(triangles, dtype=np.int32),
        color,
        len(columns),
    )


def _star() -> LineString:
    points = []
    import math

    for index in range(11):
        angle = math.pi * index / 5.0 - math.pi / 2.0
        radius = 14.0 if index % 2 == 0 else 5.0
        points.append((40.0 + radius * math.cos(angle), 30.0 + radius * math.sin(angle)))
    return LineString(points)


def _profile(name: str) -> tuple[LineString, RevolvedToolProfile, float]:
    if name == "vbit":
        return _star(), RevolvedToolProfile("vbit", 6.0, v_angle_deg=30.0), 6.0
    if name == "ball":
        return LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)]), RevolvedToolProfile("ball", 6.0), 8.5
    raise ValueError(name)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=["vbit", "ball"], required=True)
    args = parser.parse_args()
    path, tool, tip_z = _profile(args.profile)
    mesh = build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        tool.radius_mm,
        LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )
    result = build_z_refined_columns(
        mesh,
        path,
        tool,
        tip_z,
        stock_top_z_mm=10.0,
        stock_bottom_z_mm=0.0,
        layer_height_mm=0.5,
    )
    checks = {
        "z_plane_at_path": result.z_levels[0] == tip_z,
        "refined_above": len(result.z_levels) > 2,
        "volume_conserved": abs(result.remaining_volume_mm3 + result.removed_volume_mm3 - result.initial_volume_mm3)
        <= 1e-6,
        "removed_above_path": all(column.z0 >= tip_z - 1e-9 for column in result.removed),
        "clipped_outside_tool": all(
            column.polygon.intersection(path.buffer(_effective_radius(tool, tip_z, column.z1))).area <= 1e-4
            for column in result.columns
            if column.kind == "clipped"
        ),
    }
    report = {**result.to_dict(), "profile": args.profile, "checks": checks}
    out_png = OUT / f"LOCAL_COLUMNS_{args.profile.upper()}_Z_TEST.png"
    out_json = OUT / f"LOCAL_COLUMNS_{args.profile.upper()}_Z_TEST.json"
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")

    base = tuple(column for column in result.columns if column.kind == "base")
    stock = tuple(column for column in result.columns if column.kind == "stock")
    clipped = tuple(column for column in result.columns if column.kind == "clipped")
    scene = RenderScene(
        meshes=(
            _mesh(base, "base", (0.38, 0.43, 0.47, 1.0)),
            _mesh(stock, "stock", (0.52, 0.67, 0.82, 1.0)),
            _mesh(clipped, "clipped", (0.95, 0.57, 0.20, 1.0)),
        ),
        bbox_min=(0.0, 0.0, 0.0),
        bbox_max=(80.0, 60.0, 10.5),
        lines=tuple(
            LineSegment((a[0], a[1], tip_z), (b[0], b[1], tip_z), (0.85, 0.12, 0.12, 1.0))
            for a, b in zip(path.coords, list(path.coords)[1:], strict=False)
        ),
    )
    app = QApplication.instance() or QApplication(sys.argv)
    viewer = SimulationViewer()
    viewer.resize(1100, 780)
    viewer.show()
    viewer.set_scene(scene, fit=True)

    def grab() -> None:
        viewer.grab().save(str(out_png))
        print(json.dumps(report, indent=2))
        print(f"image: {out_png}")
        app.quit()

    QTimer.singleShot(1200, grab)
    app.exec()


if __name__ == "__main__":
    main()
