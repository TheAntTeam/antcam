"""Local corridor 2.5D: vertical columns with a local top surface.

The mesh exists only inside the path corridor. Each XY cell is a vertical column
from stock bottom to a local top. The tool lowers the top of columns in its
sweep; fully cut-through columns disappear, partial cells are split in XY.
No global Z layer grid is used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from shapely.geometry import LineString, Point, Polygon

from antcam_rc4.simulation.contracts import ToolProfile
from antcam_rc4.simulation.local_corridor import LocalCell, LocalCorridorMesh


@dataclass(frozen=True, slots=True)
class ColumnPiece:
    polygon: Polygon
    z0: float
    z1: float
    source_cell: int
    covered: bool
    kind: str

    @property
    def area_mm2(self) -> float:
        return float(self.polygon.area)

    @property
    def height(self) -> float:
        return max(0.0, self.z1 - self.z0)

    @property
    def volume_mm3(self) -> float:
        return self.area_mm2 * self.height

    def to_dict(self) -> dict[str, Any]:
        return {
            "area_mm2": self.area_mm2,
            "z0": self.z0,
            "z1": self.z1,
            "source_cell": self.source_cell,
            "covered": self.covered,
            "kind": self.kind,
        }


@dataclass(frozen=True, slots=True)
class LocalColumnsResult:
    mesh: LocalCorridorMesh
    toolpath: LineString
    tool: ToolProfile
    tip_z_mm: float
    stock_top_z_mm: float
    stock_bottom_z_mm: float
    swept: Any
    columns: tuple[ColumnPiece, ...]
    removed: tuple[ColumnPiece, ...]
    cut: tuple[ColumnPiece, ...]

    @property
    def volume_mm3(self) -> float:
        return sum(column.volume_mm3 for column in self.columns)

    @property
    def initial_volume_mm3(self) -> float:
        return self.mesh.area_mm2 * (self.stock_top_z_mm - self.stock_bottom_z_mm)

    @property
    def removed_volume_mm3(self) -> float:
        return self.initial_volume_mm3 - self.volume_mm3

    def to_dict(self) -> dict[str, Any]:
        return {
            "columns": len(self.columns),
            "removed_columns": len(self.removed),
            "cut_columns": len(self.cut),
            "tip_z_mm": self.tip_z_mm,
            "initial_volume_mm3": self.initial_volume_mm3,
            "remaining_volume_mm3": self.volume_mm3,
            "removed_volume_mm3": self.removed_volume_mm3,
        }


def _polygon_parts(geometry) -> list[Polygon]:
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    return [part for part in getattr(geometry, "geoms", ()) if not part.is_empty]


def build_local_columns(
    mesh: LocalCorridorMesh,
    toolpath: LineString,
    tool: ToolProfile,
    tip_z_mm: float,
    *,
    stock_top_z_mm: float,
    stock_bottom_z_mm: float = 0.0,
) -> LocalColumnsResult:
    if stock_top_z_mm <= stock_bottom_z_mm:
        raise ValueError("stock_top_z_mm must be above stock_bottom_z_mm")
    if toolpath.is_empty:
        raise ValueError("toolpath must not be empty")
    swept = toolpath.buffer(tool.radius_mm, quad_segs=mesh.settings.quad_segs)
    columns: list[ColumnPiece] = []
    removed: list[ColumnPiece] = []
    cut: list[ColumnPiece] = []

    def add_piece(cell: LocalCell, polygon: Polygon, covered: bool) -> None:
        if polygon.is_empty or polygon.area <= 1e-9:
            return
        if covered:
            distance = float(polygon.centroid.distance(toolpath))
            top = float(tool.bottom_z(tip_z_mm, np.array([distance]), np.array([0.0]))[0])
            top = min(stock_top_z_mm, top)
            kind = "cut"
        else:
            top = stock_top_z_mm
            kind = "stock"
        if top <= stock_bottom_z_mm + 1e-9:
            removed.append(
                ColumnPiece(polygon, stock_bottom_z_mm, stock_bottom_z_mm, cell.index, covered, "removed")
            )
            return
        piece = ColumnPiece(polygon, stock_bottom_z_mm, top, cell.index, covered, kind)
        columns.append(piece)
        if covered:
            cut.append(piece)

    for cell in mesh.cells:
        inside = cell.polygon.intersection(swept)
        outside = cell.polygon.difference(swept)
        for part in _polygon_parts(outside):
            add_piece(cell, part, False)
        for part in _polygon_parts(inside):
            add_piece(cell, part, True)

    return LocalColumnsResult(
        mesh=mesh,
        toolpath=toolpath,
        tool=tool,
        tip_z_mm=tip_z_mm,
        stock_top_z_mm=stock_top_z_mm,
        stock_bottom_z_mm=stock_bottom_z_mm,
        swept=swept,
        columns=tuple(columns),
        removed=tuple(removed),
        cut=tuple(cut),
    )


__all__ = ["ColumnPiece", "LocalColumnsResult", "build_local_columns"]


@dataclass(frozen=True, slots=True)
class ColumnSelection:
    """Column classification with XY clipping of touched columns."""

    all_columns: tuple[ColumnPiece, ...]
    removed: tuple[ColumnPiece, ...]
    touched: tuple[ColumnPiece, ...]
    untouched: tuple[ColumnPiece, ...]
    toolpath: LineString
    tool_radius_mm: float
    tip_z_mm: float
    clipped: tuple[ColumnPiece, ...] = ()
    swept: Any = None

    @property
    def kept_columns(self) -> tuple[ColumnPiece, ...]:
        if self.clipped:
            return self.untouched + self.clipped
        return tuple(column for column in self.all_columns if column not in self.removed)

    @property
    def removed_volume_mm3(self) -> float:
        initial = sum(column.volume_mm3 for column in self.all_columns)
        return initial - self.remaining_volume_mm3

    @property
    def remaining_volume_mm3(self) -> float:
        return sum(column.volume_mm3 for column in self.kept_columns)

    def to_dict(self) -> dict[str, Any]:
        return {
            "all_columns": len(self.all_columns),
            "removed_columns": len(self.removed),
            "touched_columns": len(self.touched),
            "untouched_columns": len(self.untouched),
            "clipped_pieces": len(self.clipped),
            "removed_volume_mm3": self.removed_volume_mm3,
            "remaining_volume_mm3": self.remaining_volume_mm3,
            "tip_z_mm": self.tip_z_mm,
        }


def build_initial_columns(
    mesh: LocalCorridorMesh,
    toolpath: LineString,
    tool: ToolProfile,
    *,
    stock_top_z_mm: float,
    stock_bottom_z_mm: float = 0.0,
) -> LocalColumnsResult:
    """One full-height column per local corridor cell."""
    columns = tuple(
        ColumnPiece(
            polygon=cell.polygon,
            z0=stock_bottom_z_mm,
            z1=stock_top_z_mm,
            source_cell=cell.index,
            covered=False,
            kind="stock",
        )
        for cell in mesh.cells
    )
    return LocalColumnsResult(
        mesh=mesh,
        toolpath=toolpath,
        tool=tool,
        tip_z_mm=stock_top_z_mm,
        stock_top_z_mm=stock_top_z_mm,
        stock_bottom_z_mm=stock_bottom_z_mm,
        swept=Polygon(),
        columns=columns,
        removed=(),
        cut=(),
    )


def classify_columns_for_tool(
    columns: tuple[ColumnPiece, ...],
    toolpath: LineString,
    tool: ToolProfile,
    tip_z_mm: float,
    *,
    tolerance_mm: float = 1e-6,
) -> ColumnSelection:
    """Remove only columns fully inside the swept tool envelope.

    A column is removed when its entire footprint is within the tool radius and
    the tool bottom is at or below the column bottom at the farthest footprint
    point. Columns that only intersect the envelope are kept and marked touched.
    """
    radius = tool.footprint_radius_mm()
    removed: list[ColumnPiece] = []
    touched: list[ColumnPiece] = []
    untouched: list[ColumnPiece] = []
    for column in columns:
        polygon = column.polygon
        min_distance = float(polygon.distance(toolpath))
        if min_distance > radius + tolerance_mm:
            untouched.append(column)
            continue
        vertices = list(polygon.exterior.coords)[:-1]
        max_distance = max(float(toolpath.distance(Point(x, y))) for x, y in vertices)
        min_bottom = float(
            tool.bottom_z(tip_z_mm, np.array([min_distance]), np.array([0.0]))[0]
        )
        max_bottom = float(
            tool.bottom_z(tip_z_mm, np.array([max_distance]), np.array([0.0]))[0]
        )
        if max_distance <= radius + tolerance_mm and max_bottom <= column.z0 + tolerance_mm:
            removed.append(column)
        elif min_bottom >= column.z1 - tolerance_mm:
            untouched.append(column)
        else:
            touched.append(column)
    swept = toolpath.buffer(radius)
    clipped: list[ColumnPiece] = []
    for column in touched:
        material = column.polygon.difference(swept)
        for part in _polygon_parts(material):
            clipped.append(
                ColumnPiece(
                    polygon=part,
                    z0=column.z0,
                    z1=column.z1,
                    source_cell=column.source_cell,
                    covered=True,
                    kind="clipped",
                )
            )
    return ColumnSelection(
        all_columns=columns,
        removed=tuple(removed),
        touched=tuple(touched),
        untouched=tuple(untouched),
        toolpath=toolpath,
        tool_radius_mm=radius,
        tip_z_mm=tip_z_mm,
        clipped=tuple(clipped),
        swept=swept,
    )


__all__ = [
    "ColumnPiece",
    "ColumnSelection",
    "LocalColumnsResult",
    "build_initial_columns",
    "build_local_columns",
    "classify_columns_for_tool",
]
