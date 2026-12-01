#!/usr/bin/env python3
"""2D reference test: non-conforming mesh + circular tool along a pocket path.

Run from ``src/antcam_rc4``:

    .venv/bin/python tools/planar_tool_test.py

Outputs:
    docs/reports/simulation/PLANAR_TOOL_TEST.png
    docs/reports/simulation/PLANAR_TOOL_TEST.json
"""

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
    tool_touched_cells,
)

ROOT = Path(__file__).resolve().parents[2]
OUT_PNG = ROOT / "docs" / "reports" / "simulation" / "PLANAR_TOOL_TEST.png"
OUT_JSON = ROOT / "docs" / "reports" / "simulation" / "PLANAR_TOOL_TEST.json"


def main() -> None:
    bounds = (0.0, 0.0, 80.0, 60.0)
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    tool_radius = 3.0
    settings = PlanarMeshSettings(
        base_cell_mm=10.0,
        min_cell_mm=1.25,
        refine_margin_mm=1.0,
        max_cells=100_000,
    )
    mesh = build_planar_mesh(bounds, path, tool_radius, settings)
    touch = tool_touched_cells(mesh, path, tool_radius)

    touched_indices = {cell.index for cell in touch.touched}
    fine_cells = [cell for cell in mesh.cells if cell.size <= settings.min_cell_mm + 1e-9]
    coarse_cells = [cell for cell in mesh.cells if cell.size > settings.min_cell_mm + 1e-9]

    report = {
        "bounds": list(bounds),
        "path": list(path.coords),
        "tool_radius_mm": tool_radius,
        "settings": settings.to_dict(),
        "mesh_cells": len(mesh.cells),
        "mesh_area_mm2": mesh.area_mm2,
        "size_histogram": {str(key): value for key, value in mesh.size_histogram.items()},
        "fine_cells": len(fine_cells),
        "coarse_cells": len(coarse_cells),
        "touched_cells": len(touch.touched),
        "touched_cell_indices": sorted(touched_indices),
        "touched_cell_area_mm2": touch.touched_area_mm2,
        "swept_area_mm2": float(touch.swept_area.area),
    }
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    fig, (ax_mesh, ax_hist) = plt.subplots(1, 2, figsize=(15, 7), gridspec_kw={"width_ratios": [2.2, 1.0]})

    touched_patches = [MplPolygon(list(cell.polygon.exterior.coords), closed=True) for cell in touch.touched]
    untouched_patches = [
        MplPolygon(list(cell.polygon.exterior.coords), closed=True)
        for cell in mesh.cells
        if cell.index not in touched_indices
    ]
    ax_mesh.add_collection(
        PatchCollection(
            untouched_patches,
            facecolor="#dbe7f3",
            edgecolor="#52606d",
            linewidth=0.35,
        )
    )
    ax_mesh.add_collection(
        PatchCollection(
            touched_patches,
            facecolor="#f4a261",
            edgecolor="#9c4f1f",
            linewidth=0.55,
        )
    )

    # Tool circles at several path positions.
    for distance in np.linspace(0.0, path.length, 12):
        point = path.interpolate(distance)
        ax_mesh.add_patch(
            Circle(
                (point.x, point.y),
                tool_radius,
                fill=False,
                edgecolor="#d62728",
                linewidth=0.8,
                alpha=0.65,
            )
        )
    ax_mesh.plot(*path.xy, color="#d62728", linewidth=1.8, label="toolpath")
    ax_mesh.set_xlim(bounds[0] - 1, bounds[2] + 1)
    ax_mesh.set_ylim(bounds[1] - 1, bounds[3] + 1)
    ax_mesh.set_aspect("equal")
    ax_mesh.set_xlabel("X [mm]")
    ax_mesh.set_ylabel("Y [mm]")
    ax_mesh.set_title(
        "2D adaptive quadtree + circular tool\n"
        f"cells={len(mesh.cells)}, fine={len(fine_cells)}, touched={len(touch.touched)}"
    )
    ax_mesh.legend(
        handles=[
            Patch(facecolor="#f4a261", edgecolor="#9c4f1f", label="touched cells"),
            Patch(facecolor="#dbe7f3", edgecolor="#52606d", label="untouched cells"),
            Patch(facecolor="#d62728", edgecolor="#d62728", label="toolpath + circle"),
        ],
        loc="upper right",
        fontsize=8,
    )

    sizes = list(mesh.size_histogram.keys())
    counts = list(mesh.size_histogram.values())
    ax_hist.bar([f"{size:g}" for size in sizes], counts, color="#2a9d8f")
    ax_hist.set_title("cell size distribution")
    ax_hist.set_xlabel("cell size [mm]")
    ax_hist.set_ylabel("cell count")
    ax_hist.grid(True, axis="y", alpha=0.25)

    fig.suptitle(
        "AntCAM RC4 — 2D non-conforming mesh + tool sweep reference",
        fontsize=14,
        weight="bold",
    )
    fig.tight_layout()
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=160)
    print(json.dumps(report, indent=2))
    print(f"\nimage: {OUT_PNG}")
    print(f"json:  {OUT_JSON}")


if __name__ == "__main__":
    main()
