#!/usr/bin/env python3
"""Visual prototype of the hybrid XY non-conforming prism mesh.

This is a design preview, not the production simulation backend. It shows the
core idea:

- quadtree cells far from features stay large;
- cells touching a feature boundary are refined;
- fully removed cells are deleted;
- boundary cells are replaced by triangular-base prisms.

Run from ``src/antcam_rc4``:

    .venv/bin/python tools/prism_mesh_preview.py

Output: ``docs/reports/simulation/PRISM_MESH_PREVIEW.png``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch, Rectangle
from matplotlib.patches import Polygon as MplPolygon
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
from shapely import box
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.ops import triangulate, unary_union

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "reports" / "simulation" / "PRISM_MESH_PREVIEW.png"

STOCK = box(0.0, 0.0, 100.0, 70.0)
BASE_SIZE = 10.0
MIN_SIZE = 2.5
Z_TOP = 10.0
Z_BOTTOM = 0.0

FEATURES = {
    "pocket": box(10.0, 10.0, 45.0, 35.0),
    "slot": box(55.0, 10.0, 65.0, 45.0),
    "round": Point(80.0, 50.0).buffer(8.0, quad_segs=48),
}
REMOVED = unary_union(tuple(FEATURES.values()))
BOUNDARY = REMOVED.boundary


@dataclass(frozen=True, slots=True)
class Cell:
    x0: float
    y0: float
    size: float
    depth: int

    @property
    def x1(self) -> float:
        return self.x0 + self.size

    @property
    def y1(self) -> float:
        return self.y0 + self.size

    @property
    def polygon(self) -> Polygon:
        return box(self.x0, self.y0, self.x1, self.y1)


@dataclass(frozen=True, slots=True)
class BoundaryLeaf:
    cell: Cell
    triangles: tuple[Polygon, ...]
    material: Polygon | MultiPolygon


def _as_polygons(geometry) -> list[Polygon]:
    if geometry is None or geometry.is_empty:
        return []
    if isinstance(geometry, Polygon):
        return [geometry]
    if isinstance(geometry, MultiPolygon):
        return [part for part in geometry.geoms if not part.is_empty]
    return []


def _triangulate_material(material) -> tuple[Polygon, ...]:
    triangles: list[Polygon] = []
    for polygon in _as_polygons(material):
        if polygon.area <= 1e-9:
            continue
        for triangle in triangulate(polygon):
            overlap = polygon.intersection(triangle)
            if overlap.is_empty:
                continue
            if abs(overlap.area - triangle.area) <= max(1e-6, triangle.area * 1e-4):
                triangles.append(triangle)
    return tuple(triangles)


def _refine(cell: Cell, boundary_buffer) -> list[Cell]:
    if cell.size <= MIN_SIZE + 1e-9:
        return [cell]
    if not cell.polygon.intersects(boundary_buffer):
        return [cell]
    half = cell.size * 0.5
    return [
        child
        for dx, dy in ((0.0, 0.0), (half, 0.0), (0.0, half), (half, half))
        for child in _refine(
            Cell(cell.x0 + dx, cell.y0 + dy, half, cell.depth + 1),
            boundary_buffer,
        )
    ]


def build_mesh() -> tuple[list[Cell], list[BoundaryLeaf], int, int]:
    roots = [
        Cell(x, y, BASE_SIZE, 0)
        for x in (0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0)
        for y in (0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0)
    ]
    boundary_buffer = BOUNDARY.buffer(MIN_SIZE * 1.4)
    leaves: list[Cell] = []
    for root in roots:
        leaves.extend(_refine(root, boundary_buffer))

    full: list[Cell] = []
    boundary: list[BoundaryLeaf] = []
    deleted = 0
    for leaf in leaves:
        cell_poly = leaf.polygon
        material = cell_poly.difference(REMOVED)
        removed = cell_poly.intersection(REMOVED)
        material_area = material.area
        removed_area = removed.area
        if material_area <= 1e-7:
            deleted += 1
        elif removed_area <= 1e-7:
            full.append(leaf)
        else:
            triangles = _triangulate_material(material)
            if triangles:
                boundary.append(BoundaryLeaf(leaf, triangles, material))
            else:
                deleted += 1
    return full, boundary, deleted, len(leaves)


def _draw_top_view(ax) -> None:
    full, boundary, deleted, leaves = build_mesh()
    for feature in FEATURES.values():
        for polygon in _as_polygons(feature):
            ax.add_patch(
                MplPolygon(
                    list(polygon.exterior.coords),
                    closed=True,
                    facecolor="#f8f9fa",
                    edgecolor="#333333",
                    linewidth=1.0,
                    hatch="//",
                    alpha=0.55,
                    zorder=1,
                )
            )
    for cell in full:
        ax.add_patch(
            Rectangle(
                (cell.x0, cell.y0),
                cell.size,
                cell.size,
                facecolor="#dbe7f3",
                edgecolor="#6b7a8f",
                linewidth=0.45,
                zorder=2,
            )
        )
    for leaf in boundary:
        for triangle in leaf.triangles:
            ax.add_patch(
                MplPolygon(
                    list(triangle.exterior.coords),
                    closed=True,
                    facecolor="#f4a261",
                    edgecolor="#9c5a2a",
                    linewidth=0.5,
                    zorder=3,
                )
            )
    ax.plot(*STOCK.exterior.xy, color="#111111", linewidth=2.0, zorder=5)
    ax.set_xlim(-1.0, 101.0)
    ax.set_ylim(-1.0, 71.0)
    ax.set_aspect("equal")
    ax.set_xlabel("X [mm]")
    ax.set_ylabel("Y [mm]")
    ax.set_title("Non-conforming XY mesh: large cells + local refinement + triangular prisms")

    for name, point in (("pocket", (27.5, 22.5)), ("slot", (60.0, 27.5)), ("round", (80.0, 50.0))):
        ax.text(*point, name, ha="center", va="center", fontsize=9, weight="bold", color="#222222")

    uniform_count = int((100.0 / MIN_SIZE) * (70.0 / MIN_SIZE))
    triangle_count = sum(len(leaf.triangles) for leaf in boundary)
    legend = [
        Patch(facecolor="#dbe7f3", edgecolor="#6b7a8f", label=f"full quads: {len(full)}"),
        Patch(
            facecolor="#f4a261",
            edgecolor="#9c5a2a",
            label=f"boundary triangles: {triangle_count}",
        ),
        Patch(
            facecolor="#f8f9fa",
            edgecolor="#333333",
            hatch="//",
            label=f"removed/deleted leaves: {deleted}",
        ),
    ]
    ax.legend(handles=legend, loc="lower right", fontsize=8, framealpha=0.95)
    ax.text(
        2.0,
        67.0,
        f"adaptive leaves: {leaves}   uniform {MIN_SIZE} mm grid: {uniform_count} cells",
        fontsize=8,
        color="#333333",
    )


def _add_prism(ax, triangle: Polygon, z0: float, z1: float, color: str) -> None:
    coords = list(triangle.exterior.coords)[:3]
    top = [(x, y, z1) for x, y in coords]
    bottom = [(x, y, z0) for x, y in coords]
    faces = [top, bottom]
    for index in range(3):
        nxt = (index + 1) % 3
        faces.append([bottom[index], bottom[nxt], top[nxt], top[index]])
    collection = Poly3DCollection(faces, facecolor=color, edgecolor="#5c3d2e", linewidth=0.5, alpha=0.95)
    ax.add_collection3d(collection)


def _draw_cell_inset(ax, boundary: list[BoundaryLeaf]) -> None:
    # Choose a refined cell on the circular boundary.
    candidates = [
        leaf
        for leaf in boundary
        if leaf.cell.size <= MIN_SIZE + 1e-6
        and len(leaf.triangles) == 4
        and Point(leaf.cell.x0 + leaf.cell.size * 0.5, leaf.cell.y0 + leaf.cell.size * 0.5).distance(Point(80.0, 50.0))
        < 12.0
    ]
    if not candidates:
        candidates = [leaf for leaf in boundary if len(leaf.triangles) == 4]
    leaf = candidates[0] if candidates else boundary[0]
    x0, y0 = leaf.cell.x0, leaf.cell.y0
    size = leaf.cell.size
    local_triangles = [Polygon([(x - x0, y - y0) for x, y in triangle.exterior.coords]) for triangle in leaf.triangles]
    palette = ("#f4a261", "#e76f51", "#2a9d8f", "#e9c46a", "#8ab17d", "#457b9d")
    for index, triangle in enumerate(local_triangles):
        _add_prism(ax, triangle, 0.0, 1.6, palette[index % len(palette)])
    # Original cell wireframe.
    box_edges = (
        [(0, 0, 0), (size, 0, 0), (size, size, 0), (0, size, 0), (0, 0, 0)],
        [(0, 0, 1.6), (size, 0, 1.6), (size, size, 1.6), (0, size, 1.6), (0, 0, 1.6)],
    )
    for edge in box_edges:
        ax.plot(
            [p[0] for p in edge],
            [p[1] for p in edge],
            [p[2] for p in edge],
            color="#333333",
            linewidth=0.8,
            linestyle="--",
        )
    for x, y in ((0, 0), (size, 0), (size, size), (0, size)):
        ax.plot([x, x], [y, y], [0, 1.6], color="#333333", linewidth=0.8, linestyle="--")
    ax.set_xlim(-2, size + 2)
    ax.set_ylim(-2, size + 2)
    ax.set_zlim(0, 3.0)
    ax.set_box_aspect((size, size, 3.0))
    ax.view_init(elev=28, azim=-55)
    ax.set_title(f"Boundary cell → {len(local_triangles)} triangular-base prisms")
    ax.set_xlabel("local X")
    ax.set_ylabel("local Y")
    ax.set_zlabel("Z")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_zticks([])


def main() -> None:
    full, boundary, deleted, leaves = build_mesh()
    uniform_count = int((100.0 / MIN_SIZE) * (70.0 / MIN_SIZE))
    adaptive_count = len(full) + sum(len(leaf.triangles) for leaf in boundary)

    fig = plt.figure(figsize=(15, 9), constrained_layout=True)
    grid = fig.add_gridspec(2, 2, width_ratios=(1.35, 1.0), height_ratios=(1.0, 0.9))

    ax_mesh = fig.add_subplot(grid[:, 0])
    _draw_top_view(ax_mesh)

    ax_stats = fig.add_subplot(grid[0, 1])
    labels = ["uniform\n2.5 mm", "adaptive\nfull cells", "adaptive\nboundary tris", "adaptive\ntotal"]
    values = [uniform_count, len(full), sum(len(leaf.triangles) for leaf in boundary), adaptive_count]
    colors = ["#9aa5b1", "#dbe7f3", "#f4a261", "#2a9d8f"]
    bars = ax_stats.bar(labels, values, color=colors)
    ax_stats.set_title("Element count: uniform vs adaptive hybrid")
    ax_stats.set_ylabel("elements")
    ax_stats.grid(True, axis="y", alpha=0.25)
    for bar, value in zip(bars, values, strict=True):
        ax_stats.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 8, str(value), ha="center", fontsize=9)
    ax_stats.text(
        0.02,
        0.95,
        f"deleted leaves: {deleted}\nadaptive leaves: {leaves}\nmaterial elements: {adaptive_count}",
        transform=ax_stats.transAxes,
        va="top",
        fontsize=9,
        bbox={"facecolor": "white", "alpha": 0.8, "edgecolor": "0.8"},
    )

    ax_inset = fig.add_subplot(grid[1, 1], projection="3d")
    _draw_cell_inset(ax_inset, boundary)

    fig.suptitle(
        "AntCAM RC4 — hybrid XY non-conforming prism mesh (prototype)",
        fontsize=14,
        weight="bold",
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, dpi=160)
    print(f"wrote {OUT}")
    print(f"full cells: {len(full)}")
    print(f"boundary cells: {len(boundary)}, triangles: {sum(len(leaf.triangles) for leaf in boundary)}")
    print(f"deleted leaves: {deleted}, adaptive leaves: {leaves}, uniform {MIN_SIZE} mm: {uniform_count}")


if __name__ == "__main__":
    main()
