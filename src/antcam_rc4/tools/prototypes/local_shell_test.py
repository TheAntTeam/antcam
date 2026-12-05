#!/usr/bin/env python3
"""3D shell check around the local 2.5D column volume."""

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
from antcam_rc4.simulation.experimental.local_shell import build_local_shell
from antcam_rc4.simulation.profiles import RevolvedToolProfile

ROOT = Path(__file__).resolve().parents[2]
OUT_PNG = ROOT / "docs" / "reports" / "simulation" / "LOCAL_SHELL_TEST.png"
OUT_JSON = ROOT / "docs" / "reports" / "simulation" / "LOCAL_SHELL_TEST.json"


def main() -> None:
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    tool = RevolvedToolProfile("ball", 6.0)
    mesh = build_local_corridor(
        (0.0, 0.0, 80.0, 60.0),
        path,
        tool.radius_mm,
        LocalCorridorSettings(base_cell_mm=10.0, min_cell_mm=1.25, fine_margin_mm=1.0, outer_margin_mm=3.0),
    )
    columns = build_local_columns(mesh, path, tool, 8.5, stock_top_z_mm=10.0)
    shell = build_local_shell(columns)
    checks = {
        "top_area_matches_mesh": abs(shell.top_area_mm2 - mesh.area_mm2) <= 1e-6,
        "bottom_area_matches_mesh": abs(shell.bottom_area_mm2 - mesh.area_mm2) <= 1e-6,
        "no_free_edges": shell.closed,
        "volume_matches_columns": abs(shell.volume_mm3 - columns.volume_mm3) <= 1e-6,
        "has_side_walls": shell.side_faces > 0,
    }
    report = {"shell": shell.to_dict(), "checks": checks}
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    fig = plt.figure(figsize=(12, 8.5), constrained_layout=True)
    ax = fig.add_subplot(1, 1, 1, projection="3d")
    norm = colors.Normalize(vmin=0.0, vmax=10.0)
    cmap = cm.viridis
    top_faces = [face.vertices for face in shell.faces if face.kind == "top"]
    bottom_faces = [face.vertices for face in shell.faces if face.kind == "bottom"]
    side_faces = [face.vertices for face in shell.faces if face.kind == "side"]
    if side_faces:
        ax.add_collection3d(
            Poly3DCollection(
                side_faces,
                facecolor="#b8c7d4",
                edgecolor="#52606d",
                linewidth=0.15,
                alpha=0.55,
            )
        )
    if bottom_faces:
        ax.add_collection3d(
            Poly3DCollection(
                bottom_faces,
                facecolor="#6b7a8f",
                edgecolor="#52606d",
                linewidth=0.12,
                alpha=0.45,
            )
        )
    for face in top_faces:
        z = sum(point[2] for point in face) / len(face)
        ax.add_collection3d(
            Poly3DCollection(
                [face],
                facecolor=cmap(norm(z)),
                edgecolor="#44515c",
                linewidth=0.18,
                alpha=0.96,
            )
        )
    ax.plot(*path.xy, [8.5] * len(path.coords), color="#b71c1c", linewidth=1.8, label="toolpath Z=8.5")
    ax.set_xlim(0, 80)
    ax.set_ylim(0, 60)
    ax.set_zlim(0, 11)
    ax.set_box_aspect((80, 60, 12))
    ax.view_init(elev=30, azim=-55)
    ax.set_xlabel("X [mm]")
    ax.set_ylabel("Y [mm]")
    ax.set_zlabel("Z [mm]")
    ax.set_title(
        "Closed shell around local 2.5D columns\n"
        f"faces={len(shell.faces)} · closed={shell.closed} · volume={shell.volume_mm3:.0f} mm³",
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
    m = cm.ScalarMappable(norm=norm, cmap=cmap)
    m.set_array([])
    fig.colorbar(m, ax=ax, shrink=0.55, pad=0.02, label="top Z [mm]")
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=150)
    print(json.dumps(report, indent=2))
    print(f"\nimage: {OUT_PNG}")
    print(f"json:  {OUT_JSON}")


if __name__ == "__main__":
    main()
