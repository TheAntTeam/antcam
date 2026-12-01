"""Local 2.5D columns with a Z plane at the toolpath and refined layers above.

Below the path Z the material is a single base column. Above it, Z is split into
small layers; each layer is classified as removed/clipped/untouched in XY.
No global Z layer grid is created.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from shapely.geometry import LineString, Polygon

from antcam_rc4.simulation.contracts import ToolProfile
from antcam_rc4.simulation.local_columns import ColumnPiece
from antcam_rc4.simulation.local_corridor import LocalCorridorMesh


@dataclass(frozen=True, slots=True)
class ZRefinedResult:
    mesh: LocalCorridorMesh
    toolpath: LineString
    tool: ToolProfile
    tip_z_mm: float
    stock_top_z_mm: float
    stock_bottom_z_mm: float
    layer_height_mm: float
    z_levels: tuple[float, ...]
    columns: tuple[ColumnPiece, ...]
    removed: tuple[ColumnPiece, ...]
    touched_sources: tuple[int, ...]
    swept: Any

    @property
    def initial_volume_mm3(self) -> float:
        return self.mesh.area_mm2 * (self.stock_top_z_mm - self.stock_bottom_z_mm)

    @property
    def remaining_volume_mm3(self) -> float:
        return sum(column.volume_mm3 for column in self.columns)

    @property
    def removed_volume_mm3(self) -> float:
        return self.initial_volume_mm3 - self.remaining_volume_mm3

    def to_dict(self) -> dict[str, Any]:
        return {
            "z_levels": list(self.z_levels),
            "columns": len(self.columns),
            "removed": len(self.removed),
            "touched_sources": len(self.touched_sources),
            "initial_volume_mm3": self.initial_volume_mm3,
            "remaining_volume_mm3": self.remaining_volume_mm3,
            "removed_volume_mm3": self.removed_volume_mm3,
        }


def _parts(geometry) -> list[Polygon]:
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    return [part for part in getattr(geometry, "geoms", ()) if not part.is_empty]


def _effective_radius(tool: ToolProfile, tip_z: float, layer_top_z: float) -> float:
    max_radius = tool.footprint_radius_mm()
    radii = np.array([0.0, max_radius], dtype=np.float64)
    heights = np.asarray(tool.bottom_z(tip_z, radii, np.zeros_like(radii)), dtype=np.float64)
    if not np.isfinite(heights).all():
        return max_radius
    if heights[0] > layer_top_z:
        return 0.0
    if heights[1] <= layer_top_z:
        return max_radius
    low, high = 0.0, max_radius
    for _ in range(28):
        middle = (low + high) * 0.5
        value = float(tool.bottom_z(tip_z, np.array([middle]), np.array([0.0]))[0])
        if value <= layer_top_z:
            low = middle
        else:
            high = middle
    return low


def _z_levels(tip_z: float, top_z: float, layer_height: float) -> tuple[float, ...]:
    if layer_height <= 0.0:
        raise ValueError("layer_height must be positive")
    levels = [tip_z]
    while levels[-1] < top_z - 1e-9:
        levels.append(min(top_z, levels[-1] + layer_height))
    return tuple(levels)


def build_z_refined_columns(
    mesh: LocalCorridorMesh,
    toolpath: LineString,
    tool: ToolProfile,
    tip_z_mm: float,
    *,
    stock_top_z_mm: float,
    stock_bottom_z_mm: float = 0.0,
    layer_height_mm: float = 1.0,
) -> ZRefinedResult:
    if stock_top_z_mm <= tip_z_mm:
        raise ValueError("stock top must be above tip")
    if tip_z_mm < stock_bottom_z_mm:
        raise ValueError("tip must be inside stock")
    levels = _z_levels(tip_z_mm, stock_top_z_mm, layer_height_mm)
    columns: list[ColumnPiece] = []
    removed: list[ColumnPiece] = []
    touched_sources: set[int] = set()
    swept_all = toolpath.buffer(tool.footprint_radius_mm(), quad_segs=mesh.settings.quad_segs)

    for cell in mesh.cells:
        # The base layer below the path is untouched material and supplies the
        # floor at the path Z.
        if tip_z_mm > stock_bottom_z_mm + 1e-9:
            columns.append(
                ColumnPiece(cell.polygon, stock_bottom_z_mm, tip_z_mm, cell.index, False, "base")
            )
        for z0, z1 in zip(levels, levels[1:], strict=False):
            radius = _effective_radius(tool, tip_z_mm, z1)
            if radius <= 1e-9:
                columns.append(ColumnPiece(cell.polygon, z0, z1, cell.index, False, "stock"))
                continue
            swept = toolpath.buffer(radius, quad_segs=mesh.settings.quad_segs)
            inside = cell.polygon.intersection(swept)
            outside = cell.polygon.difference(swept)
            has_inside = not inside.is_empty and inside.area > 1e-9
            if has_inside:
                touched_sources.add(cell.index)
                for part in _parts(inside):
                    removed.append(ColumnPiece(part, z0, z1, cell.index, True, "removed"))
            if has_inside:
                for part in _parts(outside):
                    columns.append(ColumnPiece(part, z0, z1, cell.index, True, "clipped"))
            else:
                columns.append(ColumnPiece(cell.polygon, z0, z1, cell.index, False, "stock"))

    return ZRefinedResult(
        mesh=mesh,
        toolpath=toolpath,
        tool=tool,
        tip_z_mm=tip_z_mm,
        stock_top_z_mm=stock_top_z_mm,
        stock_bottom_z_mm=stock_bottom_z_mm,
        layer_height_mm=layer_height_mm,
        z_levels=levels,
        columns=tuple(columns),
        removed=tuple(removed),
        touched_sources=tuple(sorted(touched_sources)),
        swept=swept_all,
    )


__all__ = ["ZRefinedResult", "build_z_refined_columns"]
