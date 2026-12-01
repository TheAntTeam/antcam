#!/usr/bin/env python3
"""2D before/after: delete fully cut cells, clip partial cells."""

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
OUT_PNG = ROOT / "docs" / "reports" / "simulation" / "PLANAR_TOOL_REMOVAL.png"
OUT_JSON = ROOT / "docs" / "reports" / "simulation" / "PLANAR_TOOL_REMOVAL.json"


def _patches(cells):
    return [MplPolygon(list(cell.polygon.exterior.coords), closed=True) for cell in cells]


def _draw_tool(ax, path, radius):
    for distance in np.linspace(0.0, path.length, 18):
        point = path.interpolate(distance)
        ax.add_patch(Circle((point.x, point.y), radius, fill=False, edgecolor="#c62828", linewidth=0.8, alpha=0.65))
    ax.plot(*path.xy, color="#b71c1c", linewidth=1.8)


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
    partial_ids = {cell.index for cell in result.partial}

    fig, (ax_before, ax_after) = plt.subplots(1, 2, figsize=(16, 7.5), sharex=True, sharey=True)

    ax_before.add_collection(
        PatchCollection(_patches(mesh.cells), facecolor="#e8eef5", edgecolor="#52606d", linewidth=0.35)
    )
    ax_before.add_collection(
        PatchCollection(
            _patches(result.partial),
            facecolor="#f4a261",
            edgecolor="#9c4f1f",
            linewidth=0.6,
        )
    )
    _draw_tool(ax_before, path, radius)
    ax_before.set_title("before: mesh + tool sweep")

    untouched = [cell for cell in mesh.cells if cell.index not in partial_ids and cell not in result.removed]
    ax_after.add_collection(
        PatchCollection(_patches(untouched), facecolor="#e8eef5", edgecolor="#52606d", linewidth=0.35)
    )
    ax_after.add_collection(
        PatchCollection(
            [MplPolygon(list(piece.polygon.exterior.coords), closed=True) for piece in result.remaining_pieces],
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
            linewidth=0.25,
            hatch="..",
        )
    )
    _draw_tool(ax_after, path, radius)
    ax_after.set_title("after: removed / clipped cells")

    for ax in (ax_before, ax_after):
        ax.set_xlim(bounds[0] - 1, bounds[2] + 1)
        ax.set_ylim(bounds[1] - 1, bounds[3] + 1)
        ax.set_aspect("equal")
        ax.set_xlabel("X [mm]")
        ax.set_ylabel("Y [mm]")

    ax_after.text(
        1.0,
        57.0,
        f"removed whole cells: {len(result.removed)}\n"
        f"partial cells: {len(result.partial)}\n"
        f"remaining triangles: {len(result.remaining_pieces)}\n"
        f"remaining area: {result.remaining_area_mm2:.1f} mm²",
        fontsize=9,
        va="top",
        bbox={"facecolor": "white", "alpha": 0.85, "edgecolor": "0.8"},
    )

    fig.legend(
        handles=[
            Patch(facecolor="#f4a261", edgecolor="#9c4f1f", label="partial cell / remaining triangles"),
            Patch(facecolor="#e8eef5", edgecolor="#52606d", label="untouched cell"),
            Patch(facecolor="#f7f7f7", edgecolor="#aaaaaa", hatch="..", label="removed cell"),
            Patch(facecolor="#b71c1c", edgecolor="#b71c1c", label="tool sweep"),
        ],
        loc="lower center",
        ncol=4,
        fontsize=9,
    )
    fig.suptitle(
        "2D cell removal: full cells deleted, partial cells clipped to the tool boundary",
        fontsize=14,
        weight="bold",
    )
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=170)

    report = {
        "mesh": mesh.to_dict(),
        "removal": result.to_dict(),
    }
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["removal"], indent=2))
    print(f"\nimage: {OUT_PNG}")
    print(f"json:  {OUT_JSON}")


if __name__ == "__main__":
    main()
