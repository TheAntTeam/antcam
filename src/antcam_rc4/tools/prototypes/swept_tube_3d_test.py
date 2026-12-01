#!/usr/bin/env python3
"""3D local swept-tube reference check: flat tool, straight path along X."""

from __future__ import annotations

import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import PatchCollection
from matplotlib.patches import Circle, Patch
from matplotlib.patches import Polygon as MplPolygon
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

from antcam_rc4.simulation.experimental.swept_tube import SweptTubeSettings, build_swept_tube

ROOT = Path(__file__).resolve().parents[2]
OUT_PNG = ROOT / "docs" / "reports" / "simulation" / "SWEPT_TUBE_3D_TEST.png"
OUT_JSON = ROOT / "docs" / "reports" / "simulation" / "SWEPT_TUBE_3D_TEST.json"


def _prism_faces(vertices):
    p = vertices
    return [
        [p[0], p[1], p[2]],
        [p[3], p[5], p[4]],
        [p[0], p[3], p[4], p[1]],
        [p[1], p[4], p[5], p[2]],
        [p[2], p[5], p[3], p[0]],
    ]


def _draw_cross_section(ax, result) -> None:
    untouched = [MplPolygon(list(cell.polygon.exterior.coords), closed=True) for cell in result.untouched]
    removed = [MplPolygon(list(cell.polygon.exterior.coords), closed=True) for cell in result.removed]
    partial = [MplPolygon(list(cell.polygon.exterior.coords), closed=True) for cell in result.partial]
    ax.add_collection(PatchCollection(untouched, facecolor="#e8eef5", edgecolor="#52606d", linewidth=0.35))
    ax.add_collection(PatchCollection(removed, facecolor="#d62728", edgecolor="#8b1a1a", linewidth=0.35, alpha=0.35))
    ax.add_collection(
        PatchCollection(
            partial,
            facecolor="none",
            edgecolor="#9c4f1f",
            linewidth=1.0,
        )
    )
    tool = Circle((0.0, 0.0), result.tool_radius_mm, fill=False, edgecolor="#b71c1c", linewidth=1.4)
    ax.add_patch(tool)
    limit = result.tool_radius_mm + result.settings.outer_margin_mm
    ax.set_xlim(-limit, limit)
    ax.set_ylim(-limit, limit)
    ax.set_aspect("equal")
    ax.set_title("YZ cross-section: removed / partial / untouched")
    ax.set_xlabel("Y [mm]")
    ax.set_ylabel("Z [mm]")


def main() -> None:
    result = build_swept_tube(
        3.0,
        20.0,
        settings=SweptTubeSettings(
            cross_base_cell_mm=10.0,
            cross_min_cell_mm=1.25,
            fine_margin_mm=1.0,
            outer_margin_mm=3.0,
        ),
    )
    checks = {
        "area_conserved": abs(result.removed_area_mm2 + result.remaining_area_mm2 - result.corridor.area) <= 1e-6,
        "removed_cylinder_area": abs(result.removed_area_mm2 - math.pi * 9.0) <= 0.05,
        "remaining_outside_tool": all(
            polygon.intersection(result.tool_circle).area <= 1e-7 for polygon in result.remaining_triangles
        ),
        "prism_volume_matches": abs(sum(prism.volume_mm3 for prism in result.prisms) - result.remaining_volume_mm3)
        <= 1e-6,
        "local_tube_only": result.cross_section_area_mm2 < 200.0,
    }
    report = {**result.to_dict(), "checks": checks}
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    fig = plt.figure(figsize=(15, 8), constrained_layout=True)
    grid = fig.add_gridspec(1, 2, width_ratios=(1.5, 1.0))
    ax3d = fig.add_subplot(grid[0, 0], projection="3d")
    axsec = fig.add_subplot(grid[0, 1])

    faces = []
    for prism in result.prisms:
        faces.extend(_prism_faces(prism.vertices3d))
    collection = Poly3DCollection(
        faces,
        facecolor="#9ecae1",
        edgecolor="#4a6572",
        linewidth=0.25,
        alpha=0.95,
    )
    ax3d.add_collection3d(collection)
    # Removed tool cylinder: transparent red outline.
    theta = np.linspace(0.0, 2.0 * np.pi, 48)
    xs = np.array([0.0, result.length_mm])
    y = result.tool_radius_mm * np.cos(theta)
    z = result.tool_radius_mm * np.sin(theta)
    for x in xs:
        ax3d.plot([x] * len(theta), y, z, color="#d62728", linewidth=1.0, alpha=0.7)
    for index in range(0, len(theta), 6):
        ax3d.plot(xs, [y[index]] * 2, [z[index]] * 2, color="#d62728", linewidth=0.8, alpha=0.45)
    ax3d.plot([0.0, result.length_mm], [0, 0], [0, 0], color="#b71c1c", linewidth=1.5, label="toolpath")
    ax3d.set_xlim(0.0, result.length_mm)
    ax3d.set_ylim(-6.5, 6.5)
    ax3d.set_zlim(-6.5, 6.5)
    ax3d.set_box_aspect((20.0, 13.0, 13.0))
    ax3d.view_init(elev=20, azim=-55)
    ax3d.set_title("3D local swept tube: remaining prisms + removed tool envelope")
    ax3d.set_xlabel("X [mm]")
    ax3d.set_ylabel("Y [mm]")
    ax3d.set_zlabel("Z [mm]")
    ax3d.legend(loc="upper right")

    _draw_cross_section(axsec, result)
    axsec.text(
        -5.5,
        -7.2,
        "\n".join(f"{'PASS' if value else 'FAIL'}  {name}" for name, value in checks.items()),
        fontsize=8,
        va="bottom",
        family="monospace",
        bbox={"facecolor": "white", "alpha": 0.9, "edgecolor": "0.7"},
    )
    fig.legend(
        handles=[
            Patch(facecolor="#9ecae1", edgecolor="#4a6572", label="remaining triangular prisms"),
            Patch(facecolor="#d62728", alpha=0.35, edgecolor="#8b1a1a", label="removed tool cross-section"),
            Patch(facecolor="none", edgecolor="#9c4f1f", linewidth=1.0, label="partial cell boundary"),
        ],
        loc="lower center",
        ncol=3,
        fontsize=9,
    )
    fig.suptitle(
        "3D local swept-tube prototype — no global Z layers",
        fontsize=14,
        weight="bold",
    )
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=150)
    print(json.dumps(report, indent=2))
    print(f"\nimage: {OUT_PNG}")
    print(f"json:  {OUT_JSON}")


if __name__ == "__main__":
    main()
