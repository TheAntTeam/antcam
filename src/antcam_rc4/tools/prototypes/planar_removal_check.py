#!/usr/bin/env python3
"""Visual and geometric check for the 2D cell-removal test."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import PatchCollection
from matplotlib.patches import Circle, Patch
from matplotlib.patches import Polygon as MplPolygon
from shapely.geometry import LineString

from antcam_rc4.simulation.experimental.planar import (
    PlanarMeshSettings,
    build_planar_mesh,
    remove_tool_sweep,
)

ROOT = Path(__file__).resolve().parents[2]
OUT_PNG = ROOT / "docs" / "reports" / "simulation" / "PLANAR_TOOL_CHECK.png"
OUT_JSON = ROOT / "docs" / "reports" / "simulation" / "PLANAR_TOOL_CHECK.json"


def _patches(cells_or_pieces):
    result = []
    for item in cells_or_pieces:
        polygon = getattr(item, "polygon", None)
        if polygon is None:
            polygon = item.xy_polygon
        result.append(MplPolygon(list(polygon.exterior.coords), closed=True))
    return result


def _draw_tool(ax, path, radius):
    for distance in np.linspace(0.0, path.length, 18):
        point = path.interpolate(distance)
        ax.add_patch(Circle((point.x, point.y), radius, fill=False, edgecolor="#c62828", linewidth=0.8, alpha=0.6))
    ax.plot(*path.xy, color="#b71c1c", linewidth=1.6)


def main() -> None:
    bounds = (0.0, 0.0, 80.0, 60.0)
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    radius = 3.0
    mesh = build_planar_mesh(
        bounds,
        path,
        radius,
        PlanarMeshSettings(base_cell_mm=10.0, min_cell_mm=1.25, refine_margin_mm=1.0),
    )
    result = remove_tool_sweep(mesh, path, radius)

    removed_ids = {cell.index for cell in result.removed}
    partial_ids = {cell.index for cell in result.partial}
    untouched_ids = {cell.index for cell in result.untouched}
    total_area = 80.0 * 60.0
    checks = {
        "area_conservation": abs(result.remaining_area_mm2 + result.removed_area_mm2 - total_area) <= 1e-6,
        "removed_cells_fully_covered": all(result.swept_area.covers(cell.polygon) for cell in result.removed),
        "partial_cells_not_fully_covered": all(not result.swept_area.covers(cell.polygon) for cell in result.partial),
        "remaining_pieces_outside_swept": all(
            piece.polygon.intersection(result.swept_area).area <= 1e-7 for piece in result.remaining_pieces
        ),
        "untouched_cells_disjoint": all(cell.polygon.disjoint(result.swept_area) for cell in result.untouched),
        "all_cells_classified": len(removed_ids) + len(partial_ids) + len(untouched_ids) == len(mesh.cells),
    }
    report = {
        "checks": checks,
        "mesh_cells": len(mesh.cells),
        "removed_cells": len(result.removed),
        "partial_cells": len(result.partial),
        "untouched_cells": len(result.untouched),
        "remaining_pieces": len(result.remaining_pieces),
        "removed_area_mm2": result.removed_area_mm2,
        "remaining_area_mm2": result.remaining_area_mm2,
        "total_area_mm2": total_area,
    }
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    fig = plt.figure(figsize=(17, 8), constrained_layout=True)
    grid = fig.add_gridspec(1, 3, width_ratios=(1.5, 1.0, 1.5))
    ax_all = fig.add_subplot(grid[0, 0])
    ax_zoom = fig.add_subplot(grid[0, 1])
    ax_after = fig.add_subplot(grid[0, 2])

    # Classification view.
    ax_all.add_collection(
        PatchCollection(_patches(mesh.cells), facecolor="#e8eef5", edgecolor="#52606d", linewidth=0.3)
    )
    ax_all.add_collection(
        PatchCollection(
            _patches(result.removed),
            facecolor="#d62728",
            edgecolor="#8b1a1a",
            linewidth=0.4,
            alpha=0.35,
        )
    )
    ax_all.add_collection(
        PatchCollection(
            _patches(result.partial),
            facecolor="#f4a261",
            edgecolor="#9c4f1f",
            linewidth=0.45,
        )
    )
    _draw_tool(ax_all, path, radius)
    ax_all.set_title("classification\nred=removed, orange=partial")

    # Zoom on the top-right corner: clipped triangles must touch the tool arc.
    ax_zoom.add_collection(
        PatchCollection(_patches(mesh.cells), facecolor="#e8eef5", edgecolor="#52606d", linewidth=0.4)
    )
    ax_zoom.add_collection(
        PatchCollection(
            _patches(result.removed),
            facecolor="#d62728",
            edgecolor="#8b1a1a",
            linewidth=0.5,
            alpha=0.35,
        )
    )
    ax_zoom.add_collection(
        PatchCollection(
            _patches(result.remaining_pieces),
            facecolor="#f4a261",
            edgecolor="#9c4f1f",
            linewidth=0.8,
        )
    )
    _draw_tool(ax_zoom, path, radius)
    ax_zoom.set_xlim(49, 61)
    ax_zoom.set_ylim(34, 45)
    ax_zoom.set_title("zoom: clipped cells")

    # Final material state.
    ax_after.add_collection(
        PatchCollection(_patches(result.untouched), facecolor="#e8eef5", edgecolor="#52606d", linewidth=0.3)
    )
    ax_after.add_collection(
        PatchCollection(
            _patches(result.remaining_pieces),
            facecolor="#f4a261",
            edgecolor="#9c4f1f",
            linewidth=0.45,
        )
    )
    ax_after.add_collection(
        PatchCollection(
            _patches(result.removed),
            facecolor="#f7f7f7",
            edgecolor="#bbbbbb",
            linewidth=0.2,
            hatch="..",
        )
    )
    _draw_tool(ax_after, path, radius)
    ax_after.set_title("after: remaining material")
    ax_after.text(
        1.5,
        56.0,
        "\n".join(f"{'PASS' if value else 'FAIL'}  {name}" for name, value in checks.items()),
        fontsize=8,
        va="top",
        family="monospace",
        bbox={"facecolor": "white", "alpha": 0.9, "edgecolor": "0.7"},
    )

    for ax in (ax_all, ax_zoom, ax_after):
        ax.set_aspect("equal")
        ax.set_xlabel("X [mm]")
        ax.set_ylabel("Y [mm]")
    ax_all.set_xlim(bounds[0] - 1, bounds[2] + 1)
    ax_all.set_ylim(bounds[1] - 1, bounds[3] + 1)
    ax_after.set_xlim(bounds[0] - 1, bounds[2] + 1)
    ax_after.set_ylim(bounds[1] - 1, bounds[3] + 1)

    fig.legend(
        handles=[
            Patch(facecolor="#d62728", alpha=0.35, edgecolor="#8b1a1a", label="removed cell"),
            Patch(facecolor="#f4a261", edgecolor="#9c4f1f", label="partial / remaining triangle"),
            Patch(facecolor="#e8eef5", edgecolor="#52606d", label="untouched cell"),
            Patch(facecolor="#f7f7f7", edgecolor="#bbbbbb", hatch="..", label="removed area"),
            Patch(facecolor="#b71c1c", edgecolor="#b71c1c", label="tool sweep"),
        ],
        loc="lower center",
        ncol=5,
        fontsize=9,
    )
    fig.suptitle(
        "2D removal check — full cells deleted, partial cells clipped to the tool",
        fontsize=14,
        weight="bold",
    )
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=160)
    print(json.dumps(report, indent=2))
    print(f"\nimage: {OUT_PNG}")
    print(f"json:  {OUT_JSON}")


if __name__ == "__main__":
    main()
