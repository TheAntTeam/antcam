#!/usr/bin/env python3
"""Visual preview of the proposed 2.5D heightfield simulation.

This is intentionally a prototype renderer, not the simulation API. It shows:

- a flat-endmill pocket and slot;
- a ball-nose groove;
- a V-bit groove;
- a high-resolution vs low-resolution Z-map;
- a cross-section through the features.

Run from ``src/antcam_rc4``:

    ../.venv/bin/python tools/heightfield_preview.py

Output: ``docs/HEIGHTFIELD_PREVIEW.png``.
"""

from __future__ import annotations

import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Rectangle

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "HEIGHTFIELD_PREVIEW.png"

STOCK = (0.0, 0.0, 100.0, 70.0)
TOP_Z = 14.0
BOTTOM_Z = 0.0


class PreviewHeightfield:
    """Minimal Z-map used only for the visual preview."""

    def __init__(self, resolution: float) -> None:
        self.resolution = resolution
        self.x0, self.y0, self.x1, self.y1 = STOCK
        self.nx = int(math.ceil((self.x1 - self.x0) / resolution))
        self.ny = int(math.ceil((self.y1 - self.y0) / resolution))
        self.x = self.x0 + (np.arange(self.nx) + 0.5) * resolution
        self.y = self.y0 + (np.arange(self.ny) + 0.5) * resolution
        self.z = np.full((self.ny, self.nx), TOP_Z, dtype=np.float32)

    def _window(self, cx: float, cy: float, radius: float) -> tuple[slice, slice, np.ndarray, np.ndarray]:
        ix0 = max(0, int(math.floor((cx - radius - self.x0) / self.resolution)))
        ix1 = min(self.nx, int(math.ceil((cx + radius - self.x0) / self.resolution)))
        iy0 = max(0, int(math.floor((cy - radius - self.y0) / self.resolution)))
        iy1 = min(self.ny, int(math.ceil((cy + radius - self.y0) / self.resolution)))
        xx, yy = np.meshgrid(self.x[ix0:ix1], self.y[iy0:iy1])
        return slice(iy0, iy1), slice(ix0, ix1), xx, yy

    def cut(
        self,
        points: list[tuple[float, float]],
        *,
        kind: str,
        tip_z: float,
        radius: float,
        corner_radius: float = 0.0,
        v_half_angle_deg: float = 30.0,
        tip_radius: float = 0.0,
    ) -> None:
        step = self.resolution * 0.5
        for start, end in zip(points, points[1:], strict=False):
            length = math.hypot(end[0] - start[0], end[1] - start[1])
            count = max(2, int(math.ceil(length / step)))
            for index in range(count + 1):
                t = index / count
                cx = start[0] + (end[0] - start[0]) * t
                cy = start[1] + (end[1] - start[1]) * t
                ys, xs, xx, yy = self._window(cx, cy, radius)
                rr = np.hypot(xx - cx, yy - cy)
                if kind == "flat":
                    zb = np.full_like(rr, tip_z, dtype=np.float32)
                    inside = rr <= radius
                elif kind == "ball":
                    inside = rr <= radius
                    zb = tip_z + radius - np.sqrt(np.maximum(0.0, radius * radius - rr * rr))
                elif kind == "vbit":
                    inside = rr <= radius
                    flat_radius = tip_radius
                    zb = tip_z + np.maximum(0.0, rr - flat_radius) / math.tan(
                        math.radians(v_half_angle_deg)
                    )
                else:
                    raise ValueError(kind)
                target = self.z[ys, xs]
                target[inside] = np.minimum(target[inside], zb[inside])
                np.maximum(target, BOTTOM_Z, out=target)


def raster_pocket(x0: float, x1: float, y0: float, y1: float, stepover: float) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    y = y0
    forward = True
    while y <= y1 + 1e-9:
        row = [(x0, y), (x1, y)]
        if not forward:
            row.reverse()
        points.extend(row)
        y += stepover
        forward = not forward
    return points


def toolpaths() -> dict[str, list[tuple[float, float]]]:
    return {
        "pocket": raster_pocket(13.0, 42.0, 13.0, 32.0, 4.0),
        "slot": raster_pocket(58.0, 62.0, 12.0, 43.0, 4.0),
        "ball": [(10.0, 55.0), (90.0, 55.0)],
        "vbit": [(10.0, 65.0), (90.0, 65.0)],
    }


def simulate(
    resolution: float,
    paths: dict[str, list[tuple[float, float]]] | None = None,
) -> PreviewHeightfield:
    hf = PreviewHeightfield(resolution)
    paths = toolpaths() if paths is None else paths

    # Flat 6 mm endmill: rectangular pocket (depth 6).
    hf.cut(paths["pocket"], kind="flat", tip_z=8.0, radius=3.0)

    # Flat 6 mm endmill: open slot (depth 3).
    hf.cut(paths["slot"], kind="flat", tip_z=11.0, radius=3.0)

    # Ball-nose 8 mm: rounded groove.
    hf.cut(paths["ball"], kind="ball", tip_z=9.0, radius=4.0)

    # 60-degree V-bit: narrow engraved groove.
    hf.cut(
        paths["vbit"],
        kind="vbit",
        tip_z=11.0,
        radius=3.0,
        v_half_angle_deg=30.0,
        tip_radius=0.0,
    )
    return hf


def style_3d(ax, hf: PreviewHeightfield, title: str) -> None:
    xx, yy = np.meshgrid(hf.x, hf.y)
    surf = ax.plot_surface(
        xx,
        yy,
        hf.z,
        cmap="viridis",
        vmin=BOTTOM_Z,
        vmax=TOP_Z,
        linewidth=0,
        antialiased=False,
        shade=True,
        rstride=1,
        cstride=1,
    )
    ax.set_title(title, pad=8)
    ax.set_xlabel("X [mm]")
    ax.set_ylabel("Y [mm]")
    ax.set_zlabel("Z [mm]")
    ax.set_zlim(BOTTOM_Z, TOP_Z + 0.5)
    ax.set_box_aspect((100, 70, 22))
    ax.view_init(elev=43, azim=-112)
    ax.grid(False)
    _add_stock_outline(ax)
    return surf


def _add_stock_outline(ax) -> None:
    """Draw only the stock box edges; no opaque side faces."""
    x0, y0, x1, y1 = STOCK
    for z in (BOTTOM_Z, TOP_Z):
        ax.plot([x0, x1, x1, x0, x0], [y0, y0, y1, y1, y0], [z] * 5, color="0.55", linewidth=0.6)
    for x in (x0, x1):
        for y in (y0, y1):
            ax.plot([x, x], [y, y], [BOTTOM_Z, TOP_Z], color="0.55", linewidth=0.6)


def _add_feature_labels(ax) -> None:
    labels = (
        (26.0, 22.0, "pocket"),
        (60.0, 27.0, "slot"),
        (50.0, 55.0, "ball"),
        (50.0, 65.0, "V-bit"),
    )
    for x, y, text in labels:
        ax.text(x, y, TOP_Z + 0.35, text, fontsize=8, color="#222222", ha="center", weight="bold")


def main() -> None:
    paths = toolpaths()
    high = simulate(0.4, paths)
    low = simulate(1.2, paths)

    fig = plt.figure(figsize=(15, 9), constrained_layout=True)
    grid = fig.add_gridspec(2, 2, height_ratios=(1.25, 1.0))

    ax_high = fig.add_subplot(grid[0, 0], projection="3d")
    surf = style_3d(ax_high, high, "Z-map 0.4 mm — flat pocket, slot, ball, V-bit")
    fig.colorbar(surf, ax=ax_high, shrink=0.55, pad=0.08, label="residual Z [mm]")

    ax_low = fig.add_subplot(grid[0, 1], projection="3d")
    style_3d(ax_low, low, "Same toolpaths at 1.2 mm — visible stair-step walls")

    ax_top = fig.add_subplot(grid[1, 0])
    extent = (STOCK[0], STOCK[2], STOCK[1], STOCK[3])
    image = ax_top.imshow(
        high.z,
        origin="lower",
        extent=extent,
        cmap="viridis",
        vmin=BOTTOM_Z,
        vmax=TOP_Z,
        interpolation="nearest",
    )
    ax_top.add_patch(Rectangle((10, 10), 35, 25, fill=False, edgecolor="white", linewidth=1.2))
    ax_top.add_patch(Rectangle((55, 10), 10, 35, fill=False, edgecolor="white", linewidth=1.2))
    ax_top.text(12, 36, "pocket", color="black", fontsize=9, weight="bold")
    ax_top.text(56, 46, "slot", color="black", fontsize=9, weight="bold")
    ax_top.text(14, 58, "ball groove", color="black", fontsize=9, weight="bold")
    ax_top.text(14, 67.5, "V-bit groove", color="black", fontsize=9, weight="bold")
    ax_top.contour(high.x, high.y, high.z, levels=[9, 10, 11, 12, 13], colors="black", linewidths=0.35, alpha=0.35)
    for name, points in paths.items():
        ax_top.plot(
            [point[0] for point in points],
            [point[1] for point in points],
            color="white",
            linewidth=0.45,
            alpha=0.55,
            label=name,
        )
    ax_top.set_title("Top view: residual height map")
    ax_top.set_xlabel("X [mm]")
    ax_top.set_ylabel("Y [mm]")
    fig.colorbar(image, ax=ax_top, shrink=0.75, label="Z [mm]")

    ax_cut = fig.add_subplot(grid[1, 1])
    ax_cut.plot(high.x, high.z[int(30 / high.resolution)], label="y=30: pocket + slot")
    ax_cut.plot(high.y, high.z[:, int(50 / high.resolution)], label="x=50: ball + V-bit")
    ax_cut.axhline(TOP_Z, color="0.6", linewidth=0.8, linestyle="--", label="stock top")
    ax_cut.axhline(BOTTOM_Z, color="0.3", linewidth=0.8, linestyle=":", label="stock bottom")
    ax_cut.set_title("Cross-sections through the Z-map")
    ax_cut.set_xlabel("position along section [mm]")
    ax_cut.set_ylabel("Z [mm]")
    ax_cut.set_ylim(-0.5, TOP_Z + 0.8)
    ax_cut.grid(True, alpha=0.25)
    ax_cut.legend(fontsize=8, loc="upper right")

    fig.suptitle(
        "AntCAM RC4 — proposed 2.5D heightfield simulation (prototype)",
        fontsize=14,
        weight="bold",
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, dpi=160)
    print(f"wrote {OUT}")
    print(f"high-res cells: {high.nx}x{high.ny} = {high.nx * high.ny}")
    print(f"low-res cells:  {low.nx}x{low.ny} = {low.nx * low.ny}")
    print(f"high-res z range: {high.z.min():.3f} .. {high.z.max():.3f} mm")


if __name__ == "__main__":
    main()
