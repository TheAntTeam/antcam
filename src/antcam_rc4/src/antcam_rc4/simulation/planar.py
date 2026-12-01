"""Isolated 2D adaptive mesh and tool-sweep test.

This module deliberately does not use the 3D prism backend. It is the
reference test for the intended workflow:

- non-conforming quadtree in XY;
- finest cells in a band around the toolpath;
- tool circle swept along the path;
- exact list of mesh cells touched by the tool.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from shapely.geometry import LineString, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import triangulate

Point2 = tuple[float, float]
Bounds2 = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class PlanarMeshSettings:
    base_cell_mm: float = 10.0
    min_cell_mm: float = 1.25
    refine_margin_mm: float = 1.0
    max_cells: int = 100_000
    quad_segs: int = 32

    def __post_init__(self) -> None:
        if self.base_cell_mm <= 0.0 or self.min_cell_mm <= 0.0:
            raise ValueError("cell sizes must be positive")
        if self.min_cell_mm > self.base_cell_mm:
            raise ValueError("min_cell_mm must not exceed base_cell_mm")
        if self.refine_margin_mm < 0.0:
            raise ValueError("refine_margin_mm must be non-negative")
        if self.max_cells < 1:
            raise ValueError("max_cells must be positive")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class PlanarCell:
    index: int
    x0: float
    y0: float
    x1: float
    y1: float
    depth: int

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def size(self) -> float:
        return max(self.width, self.height)

    @property
    def polygon(self) -> Polygon:
        return box(self.x0, self.y0, self.x1, self.y1)

    @property
    def center(self) -> Point2:
        return ((self.x0 + self.x1) * 0.5, (self.y0 + self.y1) * 0.5)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "x0": self.x0,
            "y0": self.y0,
            "x1": self.x1,
            "y1": self.y1,
            "size": self.size,
            "depth": self.depth,
        }


@dataclass(frozen=True, slots=True)
class PlanarMesh:
    bounds: Bounds2
    settings: PlanarMeshSettings
    cells: tuple[PlanarCell, ...]
    refine_band: BaseGeometry | None = None

    @property
    def size_histogram(self) -> dict[float, int]:
        histogram: dict[float, int] = {}
        for cell in self.cells:
            key = round(cell.size, 6)
            histogram[key] = histogram.get(key, 0) + 1
        return dict(sorted(histogram.items()))

    @property
    def area_mm2(self) -> float:
        return sum(cell.width * cell.height for cell in self.cells)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bounds": list(self.bounds),
            "settings": self.settings.to_dict(),
            "cells": len(self.cells),
            "sizes": {str(key): value for key, value in self.size_histogram.items()},
            "area_mm2": self.area_mm2,
        }


@dataclass(frozen=True, slots=True)
class ToolTouchResult:
    path: LineString
    tool_radius_mm: float
    swept_area: BaseGeometry
    touched: tuple[PlanarCell, ...]

    @property
    def touched_area_mm2(self) -> float:
        return sum(cell.width * cell.height for cell in self.touched)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_radius_mm": self.tool_radius_mm,
            "touched_cells": len(self.touched),
            "touched_cell_area_mm2": self.touched_area_mm2,
            "swept_area_mm2": float(self.swept_area.area),
            "cell_indices": [cell.index for cell in self.touched],
        }


@dataclass(frozen=True, slots=True)
class PlanarPiece:
    """A triangle/rectangle left after a partially cut cell is clipped."""

    source_index: int
    polygon: Polygon
    kind: str = "triangle"

    @property
    def area_mm2(self) -> float:
        return float(self.polygon.area)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_cell": self.source_index,
            "kind": self.kind,
            "area_mm2": self.area_mm2,
            "points": list(self.polygon.exterior.coords)[:-1],
        }


@dataclass(frozen=True, slots=True)
class PlanarRemovalResult:
    path: LineString
    tool_radius_mm: float
    swept_area: BaseGeometry
    removed: tuple[PlanarCell, ...]
    partial: tuple[PlanarCell, ...]
    untouched: tuple[PlanarCell, ...]
    remaining_pieces: tuple[PlanarPiece, ...]

    @property
    def removed_area_mm2(self) -> float:
        return (
            sum(cell.width * cell.height for cell in self.removed)
            + sum(cell.width * cell.height for cell in self.partial)
            - sum(piece.area_mm2 for piece in self.remaining_pieces)
        )

    @property
    def remaining_area_mm2(self) -> float:
        return sum(cell.width * cell.height for cell in self.untouched) + sum(
            piece.area_mm2 for piece in self.remaining_pieces
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_radius_mm": self.tool_radius_mm,
            "removed_cells": len(self.removed),
            "partial_cells": len(self.partial),
            "untouched_cells": len(self.untouched),
            "remaining_pieces": len(self.remaining_pieces),
            "removed_cell_indices": [cell.index for cell in self.removed],
            "partial_cell_indices": [cell.index for cell in self.partial],
            "removed_area_mm2": self.removed_area_mm2,
            "remaining_area_mm2": self.remaining_area_mm2,
            "swept_area_mm2": float(self.swept_area.area),
        }


def _triangulate_polygon(polygon: Polygon, source_index: int) -> tuple[PlanarPiece, ...]:
    pieces: list[PlanarPiece] = []
    if polygon.is_empty or polygon.area <= 1e-9:
        return ()
    for triangle in triangulate(polygon):
        overlap = polygon.intersection(triangle)
        if overlap.is_empty:
            continue
        if abs(overlap.area - triangle.area) <= max(1e-7, triangle.area * 1e-5):
            pieces.append(PlanarPiece(source_index, triangle, "triangle"))
    if not pieces:
        pieces.append(PlanarPiece(source_index, polygon, "polygon"))
    return tuple(pieces)


def remove_swept_area(
    mesh: PlanarMesh,
    toolpath: LineString,
    swept: BaseGeometry,
    *,
    tool_radius_mm: float | None = None,
) -> PlanarRemovalResult:
    """Delete fully cut cells and clip partially cut cells against ``swept``."""
    removed: list[PlanarCell] = []
    partial: list[PlanarCell] = []
    untouched: list[PlanarCell] = []
    pieces: list[PlanarPiece] = []
    for cell in mesh.cells:
        polygon = cell.polygon
        if not polygon.intersects(swept):
            untouched.append(cell)
            continue
        if swept.covers(polygon):
            removed.append(cell)
            continue
        material = polygon.difference(swept)
        if material.is_empty or material.area <= 1e-9:
            removed.append(cell)
            continue
        partial.append(cell)
        parts = [material] if material.geom_type == "Polygon" else list(getattr(material, "geoms", ()))
        for part in parts:
            pieces.extend(_triangulate_polygon(part, cell.index))
    return PlanarRemovalResult(
        path=toolpath,
        tool_radius_mm=float(tool_radius_mm or 0.0),
        swept_area=swept,
        removed=tuple(removed),
        partial=tuple(partial),
        untouched=tuple(untouched),
        remaining_pieces=tuple(pieces),
    )


def remove_tool_sweep(
    mesh: PlanarMesh,
    toolpath: LineString,
    tool_radius_mm: float,
) -> PlanarRemovalResult:
    """Delete fully cut cells and clip partially cut cells."""
    if tool_radius_mm <= 0.0:
        raise ValueError("tool_radius_mm must be positive")
    swept = toolpath.buffer(tool_radius_mm, quad_segs=mesh.settings.quad_segs)
    return remove_swept_area(mesh, toolpath, swept, tool_radius_mm=tool_radius_mm)


def _root_cells(bounds: Bounds2, base: float) -> list[tuple[float, float, float, float, int]]:
    x0, y0, x1, y1 = bounds
    cells: list[tuple[float, float, float, float, int]] = []
    x = x0
    while x < x1 - 1e-9:
        right = min(x1, x + base)
        y = y0
        while y < y1 - 1e-9:
            top = min(y1, y + base)
            cells.append((x, y, right, top, 0))
            y = top
        x = right
    return cells


def _subdivide(
    raw_cells: list[tuple[float, float, float, float, int]],
    refine_band: BaseGeometry,
    settings: PlanarMeshSettings,
) -> list[PlanarCell]:
    result: list[PlanarCell] = []
    stack = list(raw_cells)
    while stack:
        x0, y0, x1, y1, depth = stack.pop()
        cell = box(x0, y0, x1, y1)
        size = max(x1 - x0, y1 - y0)
        should_refine = size > settings.min_cell_mm + 1e-9 and cell.intersects(refine_band)
        if not should_refine or len(result) >= settings.max_cells:
            result.append(PlanarCell(len(result), x0, y0, x1, y1, depth))
            continue
        mx = (x0 + x1) * 0.5
        my = (y0 + y1) * 0.5
        stack.extend(
            [
                (x0, y0, mx, my, depth + 1),
                (mx, y0, x1, my, depth + 1),
                (x0, my, mx, y1, depth + 1),
                (mx, my, x1, y1, depth + 1),
            ]
        )
    # Indices are assigned after traversal; sort spatially for stable reports.
    result.sort(key=lambda cell: (cell.y0, cell.x0, cell.size))
    return [PlanarCell(index, cell.x0, cell.y0, cell.x1, cell.y1, cell.depth) for index, cell in enumerate(result)]


def build_planar_mesh(
    bounds: Bounds2,
    toolpath: LineString,
    tool_radius_mm: float,
    settings: PlanarMeshSettings | None = None,
) -> PlanarMesh:
    """Build a non-conforming 2D mesh refined around a toolpath.

    Cells intersecting ``toolpath.buffer(tool_radius + refine_margin)`` are
    refined until ``min_cell_mm``; cells far from the path stay at the base size.
    """
    settings = settings or PlanarMeshSettings()
    if tool_radius_mm <= 0.0:
        raise ValueError("tool_radius_mm must be positive")
    refine_band = toolpath.buffer(
        tool_radius_mm + settings.refine_margin_mm,
        quad_segs=settings.quad_segs,
    )
    cells = _subdivide(_root_cells(bounds, settings.base_cell_mm), refine_band, settings)
    return PlanarMesh(bounds=bounds, settings=settings, cells=tuple(cells), refine_band=refine_band)


def tool_touched_cells(
    mesh: PlanarMesh,
    toolpath: LineString,
    tool_radius_mm: float,
) -> ToolTouchResult:
    """Cells intersected by the tool circle swept along the path."""
    if tool_radius_mm <= 0.0:
        raise ValueError("tool_radius_mm must be positive")
    swept = toolpath.buffer(tool_radius_mm, quad_segs=mesh.settings.quad_segs)
    touched = tuple(cell for cell in mesh.cells if cell.polygon.intersects(swept))
    return ToolTouchResult(
        path=toolpath,
        tool_radius_mm=tool_radius_mm,
        swept_area=swept,
        touched=touched,
    )


__all__ = [
    "Bounds2",
    "PlanarCell",
    "PlanarMesh",
    "PlanarMeshSettings",
    "PlanarPiece",
    "PlanarRemovalResult",
    "Point2",
    "ToolTouchResult",
    "build_planar_mesh",
    "remove_swept_area",
    "remove_tool_sweep",
    "tool_touched_cells",
]
