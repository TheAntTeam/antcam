"""Local 2D corridor mesh around a toolpath.

No global stock-wide Z layers and no dense mesh far from the cut. The mesh
domain is:

    path.buffer(tool_radius + outer_margin)

with a finer refinement band:

    path.buffer(tool_radius + fine_margin)

Cells outside the corridor are simply not represented; that material is
untouched stock.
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
class LocalCorridorSettings:
    base_cell_mm: float = 10.0
    min_cell_mm: float = 1.25
    fine_margin_mm: float = 1.0
    outer_margin_mm: float = 3.0
    max_cells: int = 100_000
    quad_segs: int = 32

    def __post_init__(self) -> None:
        if self.base_cell_mm <= 0.0 or self.min_cell_mm <= 0.0:
            raise ValueError("cell sizes must be positive")
        if self.min_cell_mm > self.base_cell_mm:
            raise ValueError("min_cell_mm must not exceed base_cell_mm")
        if self.fine_margin_mm < 0.0 or self.outer_margin_mm < self.fine_margin_mm:
            raise ValueError("margins must satisfy 0 <= fine <= outer")
        if self.max_cells < 1:
            raise ValueError("max_cells must be positive")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class LocalCell:
    index: int
    polygon: Polygon
    source_cell: tuple[float, float, float, float]
    depth: int
    kind: str
    fine: bool

    @property
    def area_mm2(self) -> float:
        return float(self.polygon.area)

    @property
    def centroid(self) -> Point2:
        point = self.polygon.centroid
        return (float(point.x), float(point.y))

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "area_mm2": self.area_mm2,
            "source_cell": list(self.source_cell),
            "depth": self.depth,
            "kind": self.kind,
            "fine": self.fine,
        }


@dataclass(frozen=True, slots=True)
class LocalCorridorMesh:
    stock_bounds: Bounds2
    toolpath: LineString
    tool_radius_mm: float
    corridor: BaseGeometry
    fine_band: BaseGeometry
    settings: LocalCorridorSettings
    cells: tuple[LocalCell, ...]

    @property
    def area_mm2(self) -> float:
        return sum(cell.area_mm2 for cell in self.cells)

    @property
    def fine_cells(self) -> int:
        return sum(1 for cell in self.cells if cell.fine)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stock_bounds": list(self.stock_bounds),
            "tool_radius_mm": self.tool_radius_mm,
            "settings": self.settings.to_dict(),
            "corridor_area_mm2": float(self.corridor.area),
            "mesh_area_mm2": self.area_mm2,
            "cells": len(self.cells),
            "fine_cells": self.fine_cells,
        }


@dataclass(frozen=True, slots=True)
class LocalRemainingPiece:
    source_cell: int
    polygon: Polygon
    kind: str = "triangle"

    @property
    def area_mm2(self) -> float:
        return float(self.polygon.area)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_cell": self.source_cell,
            "kind": self.kind,
            "area_mm2": self.area_mm2,
            "points": list(self.polygon.exterior.coords)[:-1],
        }


@dataclass(frozen=True, slots=True)
class LocalRemovalResult:
    toolpath: LineString
    tool_radius_mm: float
    swept: BaseGeometry
    removed: tuple[LocalCell, ...]
    partial: tuple[LocalCell, ...]
    untouched: tuple[LocalCell, ...]
    remaining_pieces: tuple[LocalRemainingPiece, ...]

    @property
    def removed_area_mm2(self) -> float:
        return (
            sum(cell.area_mm2 for cell in self.removed)
            + sum(cell.area_mm2 for cell in self.partial)
            - sum(piece.area_mm2 for piece in self.remaining_pieces)
        )

    @property
    def remaining_area_mm2(self) -> float:
        return sum(cell.area_mm2 for cell in self.untouched) + sum(
            piece.area_mm2 for piece in self.remaining_pieces
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "removed_cells": len(self.removed),
            "partial_cells": len(self.partial),
            "untouched_cells": len(self.untouched),
            "remaining_pieces": len(self.remaining_pieces),
            "removed_area_mm2": self.removed_area_mm2,
            "remaining_area_mm2": self.remaining_area_mm2,
            "swept_area_mm2": float(self.swept.area),
        }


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


def _triangulate_clip(polygon: Polygon, cell: tuple[float, float, float, float, int], fine: bool) -> list[LocalCell]:
    if polygon.is_empty or polygon.area <= 1e-9:
        return []
    result: list[LocalCell] = []
    for triangle in triangulate(polygon):
        overlap = polygon.intersection(triangle)
        if overlap.is_empty:
            continue
        if abs(overlap.area - triangle.area) <= max(1e-7, triangle.area * 1e-5):
            result.append(
                LocalCell(
                    index=-1,
                    polygon=triangle,
                    source_cell=cell[:4],
                    depth=cell[4],
                    kind="triangle",
                    fine=fine,
                )
            )
    if not result:
        result.append(
            LocalCell(index=-1, polygon=polygon, source_cell=cell[:4], depth=cell[4], kind="polygon", fine=fine)
        )
    return result


def build_local_corridor(
    stock_bounds: Bounds2,
    toolpath: LineString,
    tool_radius_mm: float,
    settings: LocalCorridorSettings | None = None,
    *,
    fine_region: BaseGeometry | None = None,
) -> LocalCorridorMesh:
    """Build the local corridor.

    ``fine_region`` overrides the default fine band (path buffer). This lets a
    caller refine only the actual stock-cut envelope instead of the whole tool
    footprint.
    """
    if tool_radius_mm <= 0.0:
        raise ValueError("tool_radius_mm must be positive")
    settings = settings or LocalCorridorSettings()
    corridor = toolpath.buffer(tool_radius_mm + settings.outer_margin_mm, quad_segs=settings.quad_segs)
    fine_band = (
        fine_region
        if fine_region is not None
        else toolpath.buffer(tool_radius_mm + settings.fine_margin_mm, quad_segs=settings.quad_segs)
    )

    stack = _root_cells(stock_bounds, settings.base_cell_mm)
    leaves: list[tuple[float, float, float, float, int]] = []
    while stack:
        x0, y0, x1, y1, depth = stack.pop()
        cell = box(x0, y0, x1, y1)
        if not cell.intersects(corridor):
            continue
        size = max(x1 - x0, y1 - y0)
        if size > settings.min_cell_mm + 1e-9 and cell.intersects(fine_band):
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
        else:
            leaves.append((x0, y0, x1, y1, depth))

    cells: list[LocalCell] = []
    for leaf in leaves:
        raw = box(*leaf[:4])
        clipped = raw.intersection(corridor)
        if clipped.is_empty or clipped.area <= 1e-9:
            continue
        fine = raw.intersects(fine_band)
        if abs(clipped.area - raw.area) <= 1e-7:
            cells.append(
                LocalCell(
                    index=-1,
                    polygon=raw,
                    source_cell=leaf[:4],
                    depth=leaf[4],
                    kind="quad",
                    fine=fine,
                )
            )
        else:
            # Keep the clipped polygon as one corridor cell. Triangulation is
            # deferred to removal/rendering; this avoids a triangle explosion on
            # the corridor boundary.
            cells.append(
                LocalCell(
                    index=-1,
                    polygon=clipped,
                    source_cell=leaf[:4],
                    depth=leaf[4],
                    kind="clipped",
                    fine=fine,
                )
            )
    cells.sort(
        key=lambda cell: (
            cell.source_cell[1],
            cell.source_cell[0],
            cell.polygon.centroid.y,
            cell.polygon.centroid.x,
        )
    )
    indexed = tuple(
        LocalCell(
            index=index,
            polygon=cell.polygon,
            source_cell=cell.source_cell,
            depth=cell.depth,
            kind=cell.kind,
            fine=cell.fine,
        )
        for index, cell in enumerate(cells)
    )
    return LocalCorridorMesh(
        stock_bounds=stock_bounds,
        toolpath=toolpath,
        tool_radius_mm=tool_radius_mm,
        corridor=corridor,
        fine_band=fine_band,
        settings=settings,
        cells=indexed,
    )


def remove_tool_from_corridor(
    mesh: LocalCorridorMesh,
    *,
    tool_radius_mm: float | None = None,
) -> LocalRemovalResult:
    radius = mesh.tool_radius_mm if tool_radius_mm is None else tool_radius_mm
    swept = mesh.toolpath.buffer(radius, quad_segs=mesh.settings.quad_segs)
    removed: list[LocalCell] = []
    partial: list[LocalCell] = []
    untouched: list[LocalCell] = []
    pieces: list[LocalRemainingPiece] = []
    for cell in mesh.cells:
        polygon = cell.polygon
        if polygon.disjoint(swept):
            untouched.append(cell)
        elif swept.covers(polygon):
            removed.append(cell)
        else:
            material = polygon.difference(swept)
            if material.is_empty or material.area <= 1e-9:
                removed.append(cell)
                continue
            partial.append(cell)
            parts = [material] if material.geom_type == "Polygon" else list(getattr(material, "geoms", ()))
            for part in parts:
                for triangle in _triangulate_clip(part, (cell.source_cell + (cell.depth,)), cell.fine):
                    pieces.append(LocalRemainingPiece(cell.index, triangle.polygon, "triangle"))
    return LocalRemovalResult(
        toolpath=mesh.toolpath,
        tool_radius_mm=radius,
        swept=swept,
        removed=tuple(removed),
        partial=tuple(partial),
        untouched=tuple(untouched),
        remaining_pieces=tuple(pieces),
    )


__all__ = [
    "Bounds2",
    "LocalCell",
    "LocalCorridorMesh",
    "LocalCorridorSettings",
    "LocalRemainingPiece",
    "LocalRemovalResult",
    "Point2",
    "build_local_corridor",
    "remove_tool_from_corridor",
]
