#!/usr/bin/env python3
"""Clean 2D image of the adaptive mesh + circular tool sweep."""

from __future__ import annotations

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
OUT = ROOT / "docs" / "reports" / "simulation" / "PLANAR_TOOL_TEST_2D.png"


def main() -> None:
    bounds = (0.0, 0.0, 80.0, 60.0)
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    tool_radius = 3.0
    settings = PlanarMeshSettings(base_cell_mm=10.0, min_cell_mm=1.25, refine_margin_mm=1.0)
    mesh = build_planar_mesh(bounds, path, tool_radius, settings)
    touch = tool_touched_cells(mesh, path, tool_radius)
    touched_ids = {cell.index for cell in touch.touched}

    fig, ax = plt.subplots(figsize=(12, 9))
    untouched = [
        MplPolygon(list(cell.polygon.exterior.coords), closed=True)
        for cell in mesh.cells
        if cell.index not in touched_ids
    ]
    touched = [MplPolygon(list(cell.polygon.exterior.coords), closed=True) for cell in touch.touched]
    ax.add_collection(PatchCollection(untouched, facecolor="#e8eef5", edgecolor="#52606d", linewidth=0.35))
    ax.add_collection(PatchCollection(touched, facecolor="#f4a261", edgecolor="#9c4f1f", linewidth=0.55))

    for distance in np.linspace(0.0, path.length, 18):
        point = path.interpolate(distance)
        ax.add_patch(
            Circle(
                (point.x, point.y),
                tool_radius,
                fill=False,
                edgecolor="#c62828",
                linewidth=1.0,
                alpha=0.75,
            )
        )
    ax.plot(*path.xy, color="#b71c1c", linewidth=2.0, label="toolpath")
    ax.set_xlim(bounds[0] - 1, bounds[2] + 1)
    ax.set_ylim(bounds[1] - 1, bounds[3] + 1)
    ax.set_aspect("equal")
    ax.set_xlabel("X [mm]")
    ax.set_ylabel("Y [mm]")
    ax.set_title(
        "2D non-conforming mesh + circular tool sweep\n"
        f"{len(mesh.cells)} cells · {len(touch.touched)} touched · "
        f"finest {settings.min_cell_mm:g} mm · tool R{tool_radius:g} mm",
        fontsize=13,
        weight="bold",
    )
    ax.legend(
        handles=[
            Patch(facecolor="#f4a261", edgecolor="#9c4f1f", label="cells touched by tool"),
            Patch(facecolor="#e8eef5", edgecolor="#52606d", label="untouched cells"),
            Patch(facecolor="#b71c1c", edgecolor="#b71c1c", label="toolpath + tool circles"),
        ],
        loc="upper right",
        fontsize=9,
    )
    ax.text(
        1.5,
        56.0,
        "base 10 mm → refined 1.25 mm within R3 + 1 mm band",
        fontsize=9,
        color="#333333",
    )
    fig.tight_layout()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, dpi=170)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
