#!/usr/bin/env python3
"""OpenGL check for continuous-top local columns (no Z layers)."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication
from shapely.geometry import LineString
from shapely.ops import triangulate

from antcam_rc4.simulation.experimental.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.experimental.local_smooth import SmoothColumn, build_smooth_columns
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.render import LineSegment, RenderMesh, RenderScene
from antcam_rc4.ui.simulation_viewer import SimulationViewer

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "reports" / "simulation"


def _star() -> LineString:
    points = []
    for index in range(11):
        angle = math.pi * index / 5.0 - math.pi / 2.0
        radius = 14.0 if index % 2 == 0 else 5.0
        points.append((40.0 + radius * math.cos(angle), 30.0 + radius * math.sin(angle)))
    return LineString(points)


def _profile(name: str):
    if name == "vbit":
        return _star(), RevolvedToolProfile("vbit", 6.0, v_angle_deg=30.0), 6.0
    if name == "ball":
        return LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)]), RevolvedToolProfile("ball", 6.0), 8.5
    raise ValueError(name)


def _top_map(column: SmoothColumn):
    return {(round(x, 7), round(y, 7)): z for x, y, z in column.top}


def _mesh(
    columns: tuple[SmoothColumn, ...],
    name: str,
    color: tuple[float, float, float, float],
    *,
    sides: bool = True,
) -> RenderMesh:
    positions = []
    triangles = []
    for column in columns:
        top_map = _top_map(column)
        base = list(column.polygon.exterior.coords)[:-1]
        for triangle in triangulate(column.polygon):
            overlap = column.polygon.intersection(triangle)
            if overlap.is_empty or abs(overlap.area - triangle.area) > max(1e-7, triangle.area * 1e-5):
                continue
            start = len(positions)
            for x, y in list(triangle.exterior.coords)[:3]:
                positions.append((x, y, top_map.get((round(x, 7), round(y, 7)), column.top_z_min)))
            triangles.append((start, start + 1, start + 2))
            start = len(positions)
            for x, y in list(triangle.exterior.coords)[:3]:
                positions.append((x, y, column.z0))
            triangles.append((start, start + 2, start + 1))
        if not sides:
            continue
        for index in range(len(base)):
            nxt = (index + 1) % len(base)
            a = (base[index][0], base[index][1], column.z0)
            b = (base[nxt][0], base[nxt][1], column.z0)
            c = (
                base[nxt][0],
                base[nxt][1],
                top_map.get((round(base[nxt][0], 7), round(base[nxt][1], 7)), column.top_z_min),
            )
            d = (
                base[index][0],
                base[index][1],
                top_map.get((round(base[index][0], 7), round(base[index][1], 7)), column.top_z_min),
            )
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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=["vbit", "ball"], required=True)
    parser.add_argument("--cell", type=float, default=0.15, help="fine corridor cell size in mm")
    parser.add_argument("--width", type=int, default=2200)
    parser.add_argument("--height", type=int, default=1500)
    args = parser.parse_args()
    path, tool, tip = _profile(args.profile)
    mesh = build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        tool.radius_mm,
        LocalCorridorSettings(
            base_cell_mm=10.0,
            min_cell_mm=args.cell,
            fine_margin_mm=1.5,
            outer_margin_mm=3.0,
        ),
    )
    result = build_smooth_columns(mesh, path, tool, tip, stock_top_z_mm=10.0)
    cut = tuple(column for column in result.columns if column.kind == "cut")
    stock = tuple(column for column in result.columns if column.kind == "stock")
    checks = {
        "volume_conserved": abs(result.remaining_volume_mm3 + result.removed_volume_mm3 - result.initial_volume_mm3)
        <= 1e-6,
        "continuous_top": all(
            column.top_z_max - column.top_z_min > 1e-6 for column in cut if column.top_z_max < 10.0 - 1e-6
        ),
        "top_within_stock": all(column.top_z_max <= 10.0 + 1e-9 for column in cut),
        "no_removed_volume_below_path": all(column.z0 >= 0.0 for column in cut),
    }
    report = {
        **result.to_dict(),
        "profile": args.profile,
        "fine_cell_mm": args.cell,
        "cut_columns": len(cut),
        "stock_columns": len(stock),
        "checks": checks,
    }
    suffix = "" if abs(args.cell - 0.15) < 1e-9 else f"_{args.cell:g}MM"
    out_png = OUT / f"LOCAL_SMOOTH_{args.profile.upper()}_TEST{suffix}.png"
    out_json = OUT / f"LOCAL_SMOOTH_{args.profile.upper()}_TEST{suffix}.json"
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    bounds = mesh.corridor.bounds
    scene = RenderScene(
        meshes=(
            _mesh(stock, "stock", (0.52, 0.67, 0.82, 1.0)),
            _mesh(cut, "cut", (0.95, 0.57, 0.20, 1.0), sides=False),
        ),
        bbox_min=(bounds[0] - 1.0, bounds[1] - 1.0, 0.0),
        bbox_max=(bounds[2] + 1.0, bounds[3] + 1.0, 10.5),
        lines=tuple(
            LineSegment((a[0], a[1], tip), (b[0], b[1], tip), (0.85, 0.12, 0.12, 1.0))
            for a, b in zip(path.coords, list(path.coords)[1:], strict=False)
        ),
    )
    fmt = QSurfaceFormat()
    fmt.setSamples(8)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication.instance() or QApplication(sys.argv)
    viewer = SimulationViewer()
    viewer.resize(args.width, args.height)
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
