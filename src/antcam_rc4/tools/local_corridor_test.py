#!/usr/bin/env python3
"""Local corridor 2D check: no stock-wide mesh, only the toolpath envelope."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import PatchCollection
from matplotlib.patches import Circle, Patch, Rectangle
from matplotlib.patches import Polygon as MplPolygon
from shapely.geometry import LineString

from antcam_rc4.simulation.local_corridor import (
    LocalCorridorSettings,
    build_local_corridor,
    remove_tool_from_corridor,
)

ROOT = Path(__file__).resolve().parents[1]
OUT_PNG = ROOT / "docs" / "LOCAL_CORRIDOR_TEST.png"
OUT_JSON = ROOT / "docs" / "LOCAL_CORRIDOR_TEST.json"


def _patches(items):
    return [MplPolygon(list(item.polygon.exterior.coords), closed=True) for item in items]


def _draw_path(ax, path, radius):
    for distance in np.linspace(0.0, path.length, 18):
        point = path.interpolate(distance)
        ax.add_patch(Circle((point.x, point.y), radius, fill=False, edgecolor="#c62828", linewidth=0.7, alpha=0.55))
    ax.plot(*path.xy, color="#b71c1c", linewidth=1.5)


def main() -> None:
    stock = (0.0, 0.0, 80.0, 60.0)
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    tool_radius = 3.0
    settings = LocalCorridorSettings(
        base_cell_mm=10.0,
        min_cell_mm=1.25,
        fine_margin_mm=1.0,
        outer_margin_mm=3.0,
    )
    mesh = build_local_corridor(stock, path, tool_radius, settings)
    removal = remove_tool_from_corridor(mesh, tool_radius_mm=tool_radius)
    outside_area = 80.0 * 60.0 - mesh.area_mm2

    report = {
        "mesh": mesh.to_dict(),
        "removal": removal.to_dict(),
        "outside_corridor_untouched_area_mm2": outside_area,
        "checks": {
            "mesh_area_matches_corridor": abs(mesh.area_mm2 - mesh.corridor.area) <= 1e-6,
            "all_cells_inside_corridor": all(
                abs(mesh.corridor.intersection(cell.polygon).area - cell.area_mm2) <= 1e-7
                for cell in mesh.cells
            ),
            "removed_cells_covered": all(
                mesh.corridor.covers(cell.polygon) and removal.swept.covers(cell.polygon)
                for cell in removal.removed
            ),
            "partial_cells_not_covered": all(
                not removal.swept.covers(cell.polygon) for cell in removal.partial
            ),
            "remaining_pieces_outside_swept": all(
                piece.polygon.intersection(removal.swept).area <= 1e-7
                for piece in removal.remaining_pieces
            ),
            "area_conserved_in_corridor": abs(
                removal.removed_area_mm2 + removal.remaining_area_mm2 - mesh.area_mm2
            ) <= 1e-6,
        },
    }

    fig, (ax_before, ax_after) = plt.subplots(1, 2, figsize=(16, 7.5), sharex=True, sharey=True)
    for ax in (ax_before, ax_after):
        ax.add_patch(
            Rectangle(
                (stock[0], stock[1]),
                stock[2] - stock[0],
                stock[3] - stock[1],
                fill=False,
                edgecolor="#777777",
                linewidth=1.0,
                linestyle="--",
            )
        )
        ax.plot(*mesh.corridor.exterior.xy, color="#0077b6", linewidth=1.2, linestyle="-.")
        ax.set_xlim(stock[0] - 1, stock[2] + 1)
        ax.set_ylim(stock[1] - 1, stock[3] + 1)
        ax.set_aspect("equal")
        ax.set_xlabel("X [mm]")
        ax.set_ylabel("Y [mm]")

    fine = [cell for cell in mesh.cells if cell.fine]
    coarse = [cell for cell in mesh.cells if not cell.fine]
    ax_before.add_collection(
        PatchCollection(_patches(coarse), facecolor="#9ecae1", edgecolor="#52606d", linewidth=0.35)
    )
    ax_before.add_collection(
        PatchCollection(_patches(fine), facecolor="#e8eef5", edgecolor="#52606d", linewidth=0.35)
    )
    _draw_path(ax_before, path, tool_radius)
    ax_before.set_title("before: local corridor only")

    ax_after.add_collection(
        PatchCollection(_patches(removal.untouched), facecolor="#e8eef5", edgecolor="#52606d", linewidth=0.3)
    )
    ax_after.add_collection(
        PatchCollection(_patches(removal.removed), facecolor="#d62728", edgecolor="#8b1a1a", linewidth=0.3, alpha=0.35)
    )
    ax_after.add_collection(
        PatchCollection(_patches(removal.remaining_pieces), facecolor="#f4a261", edgecolor="#9c4f1f", linewidth=0.45)
    )
    _draw_path(ax_after, path, tool_radius)
    ax_after.set_title("after: local removal")
    ax_after.text(
        1.5,
        56.0,
        "\n".join(f"{'PASS' if value else 'FAIL'}  {name}" for name, value in report["checks"].items()),
        fontsize=8,
        va="top",
        family="monospace",
        bbox={"facecolor": "white", "alpha": 0.9, "edgecolor": "0.7"},
    )

    fig.legend(
        handles=[
            Patch(facecolor="#9ecae1", edgecolor="#52606d", label="coarse corridor cells"),
            Patch(facecolor="#e8eef5", edgecolor="#52606d", label="fine corridor cells"),
            Patch(facecolor="#d62728", alpha=0.35, edgecolor="#8b1a1a", label="removed cells"),
            Patch(facecolor="#f4a261", edgecolor="#9c4f1f", label="partial / remaining triangles"),
            Patch(facecolor="#b71c1c", edgecolor="#b71c1c", label="tool sweep"),
        ],
        loc="lower center",
        ncol=5,
        fontsize=9,
    )
    fig.suptitle(
        "Local corridor mesh — only the toolpath envelope is meshed",
        fontsize=14,
        weight="bold",
    )
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=160)
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"\nimage: {OUT_PNG}")
    print(f"json:  {OUT_JSON}")


if __name__ == "__main__":
    main()
