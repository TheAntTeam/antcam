#!/usr/bin/env python3
"""3D check for the local corridor 2.5D column model."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import cm, colors
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
from shapely.geometry import LineString

from antcam_rc4.simulation.experimental.local_columns import build_local_columns
from antcam_rc4.simulation.experimental.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.profiles import RevolvedToolProfile

ROOT = Path(__file__).resolve().parents[2]
OUT_PNG = ROOT / "docs" / "reports" / "simulation" / "LOCAL_COLUMNS_3D_TEST.png"
OUT_JSON = ROOT / "docs" / "reports" / "simulation" / "LOCAL_COLUMNS_3D_TEST.json"


def _column_faces(column):
    base = list(column.polygon.exterior.coords)[:-1]
    top = [(x, y, column.z1) for x, y in base]
    bottom = [(x, y, column.z0) for x, y in base]
    # Top and bottom are fanned; side faces close the prism.
    faces = [top, list(reversed(bottom))]
    for index in range(len(base)):
        nxt = (index + 1) % len(base)
        faces.append([bottom[index], bottom[nxt], top[nxt], top[index]])
    return faces


def main() -> None:
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    tool = RevolvedToolProfile("ball", 6.0)
    mesh = build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        tool.radius_mm,
        LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )
    result = build_local_columns(mesh, path, tool, 8.5, stock_top_z_mm=10.0)

    checks = {
        "area_preserved": abs(sum(c.area_mm2 for c in result.columns) - mesh.area_mm2) <= 1e-6,
        "volume_conserved": abs(result.volume_mm3 + result.removed_volume_mm3 - result.initial_volume_mm3) <= 1e-6,
        "top_within_stock": all(c.z1 <= result.stock_top_z_mm + 1e-9 for c in result.columns),
        "covered_top_at_or_below_stock": all(c.z1 <= result.stock_top_z_mm + 1e-9 for c in result.cut),
        "outside_stock_untouched": all(c.z1 == result.stock_top_z_mm for c in result.columns if not c.covered),
    }
    report = {**result.to_dict(), "checks": checks}
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    fig = plt.figure(figsize=(12, 8.5), constrained_layout=True)
    ax = fig.add_subplot(1, 1, 1, projection="3d")
    norm = colors.Normalize(vmin=result.stock_bottom_z_mm, vmax=result.stock_top_z_mm)
    cmap = cm.viridis
    for column in result.columns:
        faces = _column_faces(column)
        face_color = cmap(norm(column.z1))
        ax.add_collection3d(
            Poly3DCollection(
                faces,
                facecolor=[face_color] * len(faces),
                edgecolor="#44515c",
                linewidth=0.18,
                alpha=0.92,
            )
        )
    ax.plot(*path.xy, [8.5] * len(path.coords), color="#b71c1c", linewidth=2.0, label="toolpath Z=8.5")
    ax.set_xlim(0, 80)
    ax.set_ylim(0, 60)
    ax.set_zlim(0, 11)
    ax.set_box_aspect((80, 60, 12))
    ax.view_init(elev=32, azim=-55)
    ax.set_xlabel("X [mm]")
    ax.set_ylabel("Y [mm]")
    ax.set_zlabel("Z [mm]")
    ax.set_title(
        "Local corridor 2.5D — ball Ø6, tip Z=8.5\n"
        f"columns={len(result.columns)} · removed={len(result.removed)} · "
        f"volume={result.volume_mm3:.0f} mm³",
        fontsize=12,
        weight="bold",
    )
    ax.legend(loc="upper right")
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
    m = cm.ScalarMappable(norm=norm, cmap=cmap)
    m.set_array([])
    fig.colorbar(m, ax=ax, shrink=0.55, pad=0.02, label="local top Z [mm]")
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=150)
    print(json.dumps(report, indent=2))
    print(f"\nimage: {OUT_PNG}")
    print(f"json:  {OUT_JSON}")


if __name__ == "__main__":
    main()
