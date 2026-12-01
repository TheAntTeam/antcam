#!/usr/bin/env python3
"""Layer-Z check: same XY mesh, different ball-nose cross-section per layer."""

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

from antcam_rc4.simulation.experimental.layered import build_layered_removal
from antcam_rc4.simulation.experimental.planar import PlanarMeshSettings, build_planar_mesh
from antcam_rc4.simulation.profiles import RevolvedToolProfile

ROOT = Path(__file__).resolve().parents[2]
OUT_PNG = ROOT / "docs" / "reports" / "simulation" / "PLANAR_ZLAYERS_TEST.png"
OUT_JSON = ROOT / "docs" / "reports" / "simulation" / "PLANAR_ZLAYERS_TEST.json"


def _patches(items):
    result = []
    for item in items:
        polygon = getattr(item, "polygon", None)
        if polygon is None:
            polygon = item.xy_polygon
        result.append(MplPolygon(list(polygon.exterior.coords), closed=True))
    return result


def _draw_layer(ax, layer) -> None:
    removal = layer.removal
    ax.add_collection(
        PatchCollection(_patches(removal.untouched), facecolor="#e8eef5", edgecolor="#52606d", linewidth=0.3)
    )
    ax.add_collection(
        PatchCollection(
            _patches(removal.removed),
            facecolor="#d62728",
            edgecolor="#8b1a1a",
            linewidth=0.35,
            alpha=0.35,
        )
    )
    ax.add_collection(
        PatchCollection(
            _patches(removal.remaining_pieces),
            facecolor="#f4a261",
            edgecolor="#9c4f1f",
            linewidth=0.45,
        )
    )
    radius = removal.tool_radius_mm
    for distance in np.linspace(0.0, removal.path.length, 18):
        point = removal.path.interpolate(distance)
        ax.add_patch(Circle((point.x, point.y), radius, fill=False, edgecolor="#c62828", linewidth=0.7, alpha=0.55))
    ax.plot(*removal.path.xy, color="#b71c1c", linewidth=1.4)
    ax.set_xlim(-1, 81)
    ax.set_ylim(-1, 61)
    ax.set_aspect("equal")
    ax.set_xlabel("X [mm]")
    ax.set_ylabel("Y [mm]")
    ax.set_title(
        f"layer {layer.z0:.2f}–{layer.z1:.2f} mm\n"
        f"R_eff={radius:.2f}  removed={len(removal.removed)}  "
        f"partial={len(removal.partial)}  pieces={len(removal.remaining_pieces)}",
        fontsize=10,
    )


def main() -> None:
    path = LineString([(25, 20), (55, 20), (55, 40), (25, 40), (25, 20)])
    tool = RevolvedToolProfile("ball", 6.0)
    mesh = build_planar_mesh(
        (0.0, 0.0, 80.0, 60.0),
        path,
        tool.footprint_radius_mm(),
        PlanarMeshSettings(base_cell_mm=10.0, min_cell_mm=1.25, refine_margin_mm=1.0),
    )
    layered = build_layered_removal(
        mesh,
        path,
        tool,
        8.5,
        z_bottom=0.0,
        z_top=10.0,
        layer_height=0.5,
    )
    touched = layered.touched_layers
    report = layered.to_dict()

    fig, axes = plt.subplots(1, len(touched), figsize=(6.2 * len(touched), 6.5), squeeze=False)
    for ax, layer in zip(axes[0], touched, strict=True):
        _draw_layer(ax, layer)
    fig.legend(
        handles=[
            Patch(facecolor="#d62728", alpha=0.35, edgecolor="#8b1a1a", label="removed cells"),
            Patch(facecolor="#f4a261", edgecolor="#9c4f1f", label="clipped / remaining triangles"),
            Patch(facecolor="#e8eef5", edgecolor="#52606d", label="untouched"),
            Patch(facecolor="#b71c1c", edgecolor="#b71c1c", label="toolpath / effective circle"),
        ],
        loc="lower center",
        ncol=4,
        fontsize=9,
    )
    fig.suptitle(
        "Layer-Z reference — ball Ø6, tip Z=8.5 mm\nfully covered cells removed, partially covered cells clipped",
        fontsize=14,
        weight="bold",
    )
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=150)

    report["checks"] = {
        "no_remaining_inside_swept": all(
            piece.polygon.intersection(layer.removal.swept_area).area <= 1e-7
            for layer in touched
            for piece in layer.removal.remaining_pieces
        ),
        "below_tip_untouched": all(
            not layer.removal.removed and not layer.removal.partial
            for layer in layered.layers
            if layer.z1 <= layered.tip_z_mm + 1e-9
        ),
        "area_conserved": all(
            abs(layer.removed_area_mm2 + layer.remaining_area_mm2 - 80.0 * 60.0) <= 1e-6 for layer in layered.layers
        ),
    }
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["checks"], indent=2))
    print(f"touched layers: {len(touched)}")
    print(f"image: {OUT_PNG}")
    print(f"json:  {OUT_JSON}")


if __name__ == "__main__":
    main()
