#!/usr/bin/env python3
"""3D check: remove only fully covered columns, keep and color touched ones."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
from shapely.geometry import LineString
from shapely.ops import triangulate

from antcam_rc4.simulation.experimental.local_columns import (
    build_initial_columns,
    classify_columns_for_tool,
)
from antcam_rc4.simulation.experimental.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.profiles import RevolvedToolProfile

ROOT = Path(__file__).resolve().parents[2]
OUT_PNG = ROOT / "docs" / "reports" / "simulation" / "LOCAL_COLUMNS_REMOVE_TEST.png"
OUT_JSON = ROOT / "docs" / "reports" / "simulation" / "LOCAL_COLUMNS_REMOVE_TEST.json"


def _horizontal_triangles(polygon, z):
    result = []
    for triangle in triangulate(polygon):
        overlap = polygon.intersection(triangle)
        if overlap.is_empty:
            continue
        if abs(overlap.area - triangle.area) <= max(1e-7, triangle.area * 1e-5):
            result.append([(x, y, z) for x, y in list(triangle.exterior.coords)[:3]])
    return result


def _faces(column):
    base = list(column.polygon.exterior.coords)[:-1]
    faces = _horizontal_triangles(column.polygon, column.z1)
    faces.extend(_horizontal_triangles(column.polygon, column.z0))
    for index in range(len(base)):
        nxt = (index + 1) % len(base)
        a = (base[index][0], base[index][1], column.z0)
        b = (base[nxt][0], base[nxt][1], column.z0)
        c = (base[nxt][0], base[nxt][1], column.z1)
        d = (base[index][0], base[index][1], column.z1)
        faces.append([a, b, c])
        faces.append([a, c, d])
    return faces


def main() -> None:
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    tool = RevolvedToolProfile("flat", 6.0)
    mesh = build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        tool.radius_mm,
        LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )
    columns = build_initial_columns(
        mesh,
        path,
        tool,
        stock_top_z_mm=10.0,
        stock_bottom_z_mm=6.0,
    )
    selection = classify_columns_for_tool(columns.columns, path, tool, 6.0)
    checks = {
        "removed_fully_inside_tool": all(
            column.polygon.distance(path) <= tool.radius_mm for column in selection.removed
        ),
        "touched_kept": all(column in selection.kept_columns for column in selection.clipped),
        "no_clipping_on_kept": all(column.z0 == 6.0 and column.z1 == 10.0 for column in selection.kept_columns),
        "all_columns_classified": len(selection.removed) + len(selection.touched) + len(selection.untouched)
        == len(columns.columns),
    }
    report = {**selection.to_dict(), "checks": checks}
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    fig = plt.figure(figsize=(12, 8.5), constrained_layout=True)
    ax = fig.add_subplot(1, 1, 1, projection="3d")

    # The removed columns were full-height. Their bottom faces are the floor of
    # the resulting pocket; render that floor explicitly so the cavity is not a
    # see-through hole.
    floor_faces = []
    for column in selection.removed:
        for triangle in _horizontal_triangles(column.polygon, column.z0):
            floor_faces.append(triangle)
    if floor_faces:
        ax.add_collection3d(
            Poly3DCollection(
                floor_faces,
                facecolor="#78909c",
                edgecolor="#546e7a",
                linewidth=0.12,
                alpha=1.0,
            )
        )

    for column in selection.untouched:
        ax.add_collection3d(
            Poly3DCollection(
                _faces(column),
                facecolor="#9ecae1",
                edgecolor="#52606d",
                linewidth=0.18,
                alpha=0.95,
            )
        )
    for column in selection.clipped:
        ax.add_collection3d(
            Poly3DCollection(
                _faces(column),
                facecolor="#f4a261",
                edgecolor="#9c4f1f",
                linewidth=0.25,
                alpha=0.95,
            )
        )
    ax.plot(*path.xy, [6.0] * len(path.coords), color="#b71c1c", linewidth=1.8, label="toolpath Z=6")
    ax.set_xlim(0, 80)
    ax.set_ylim(0, 60)
    ax.set_zlim(0, 11)
    ax.set_box_aspect((80, 60, 12))
    ax.view_init(elev=30, azim=-55)
    ax.set_xlabel("X [mm]")
    ax.set_ylabel("Y [mm]")
    ax.set_zlabel("Z [mm]")
    ax.set_title(
        "Direct element removal: full columns only\n"
        f"removed={len(selection.removed)} touched={len(selection.clipped)} "
        f"untouched={len(selection.untouched)}",
        fontsize=12,
        weight="bold",
    )
    ax.text2D(
        0.02,
        0.97,
        "\n".join(f"{'PASS' if value else 'FAIL'}  {name}" for name, value in checks.items()),
        transform=ax.transAxes,
        fontsize=8,
        va="top",
        family="monospace",
        bbox={"facecolor": "white", "alpha": 0.9, "edgecolor": "0.7"},
    )
    fig.legend(
        handles=[
            plt.Line2D([], [], marker="s", color="w", markerfacecolor="#f4a261", markersize=9, label="touched, kept"),
            plt.Line2D([], [], marker="s", color="w", markerfacecolor="#9ecae1", markersize=9, label="untouched, kept"),
            plt.Line2D([], [], color="#b71c1c", linewidth=2, label="removed region / toolpath"),
        ],
        loc="lower center",
        ncol=3,
        fontsize=9,
    )
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=150)
    print(json.dumps(report, indent=2))
    print(f"\nimage: {OUT_PNG}")
    print(f"json:  {OUT_JSON}")


if __name__ == "__main__":
    main()
