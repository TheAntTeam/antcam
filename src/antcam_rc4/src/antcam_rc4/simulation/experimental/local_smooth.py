"""Local corridor columns with a continuous top surface.

The XY footprint is not clipped by the tool radius. The top is not a stack of Z
layers: every vertex of the cell gets its own Z from the tool profile. The only
XY split is the material boundary where the top surface crosses ``stock_top``;
this removes the cell-grid staircase from the cut outline. Fully removed cells
are dropped. No shell is built.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from antcam_rc4.simulation.contracts import StockBounds, ToolProfile
from antcam_rc4.simulation.experimental.local_corridor import LocalCorridorMesh


@dataclass(frozen=True, slots=True)
class SmoothColumn:
    polygon: Polygon
    z0: float
    top: tuple[tuple[float, float, float], ...]
    source_cell: int
    kind: str
    fast_volume: bool = False
    _volume_cache: float | None = None
    _bbox_cache: tuple[float, float, float, float] | None = None

    def __post_init__(self) -> None:
        if self._bbox_cache is None:
            object.__setattr__(self, "_bbox_cache", _bounds(self.polygon))
        if self._volume_cache is None:
            object.__setattr__(self, "_volume_cache", self._compute_volume())

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return self._bbox_cache or _bounds(self.polygon)

    @property
    def area_mm2(self) -> float:
        return float(self.polygon.area)

    @property
    def top_z_min(self) -> float:
        return min(point[2] for point in self.top) if self.top else self.z0

    @property
    def top_z_max(self) -> float:
        return max(point[2] for point in self.top) if self.top else self.z0

    def _compute_volume(self) -> float:
        if not self.top:
            return 0.0
        if self.fast_volume:
            mean_top = sum(point[2] for point in self.top) / len(self.top)
            return max(0.0, self.area_mm2 * (mean_top - self.z0))
        # Integrate linearly varying top over a triangulation of the footprint.
        top_by_point = {(round(x, 7), round(y, 7)): z for x, y, z in self.top}
        total = 0.0
        for triangle in _triangles(self.polygon):
            coords = list(triangle.exterior.coords)[:3]
            zs = [top_by_point.get((round(x, 7), round(y, 7)), self.top_z_min) for x, y in coords]
            total += triangle.area * ((sum(zs) / 3.0) - self.z0)
        return max(0.0, total)

    @property
    def volume_mm3(self) -> float:
        return 0.0 if self._volume_cache is None else self._volume_cache

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_cell": self.source_cell,
            "kind": self.kind,
            "area_mm2": self.area_mm2,
            "z0": self.z0,
            "top_z_min": self.top_z_min,
            "top_z_max": self.top_z_max,
            "volume_mm3": self.volume_mm3,
        }


@dataclass(frozen=True, slots=True)
class SmoothColumnsResult:
    mesh: LocalCorridorMesh
    toolpath: LineString
    tool: ToolProfile
    tip_z_mm: float
    stock_top_z_mm: float
    stock_bottom_z_mm: float
    swept: Any
    columns: tuple[SmoothColumn, ...]
    removed_sources: tuple[int, ...]
    touched_sources: tuple[int, ...]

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
            "columns": len(self.columns),
            "removed_sources": len(self.removed_sources),
            "touched_sources": len(self.touched_sources),
            "initial_volume_mm3": self.initial_volume_mm3,
            "remaining_volume_mm3": self.remaining_volume_mm3,
            "removed_volume_mm3": self.removed_volume_mm3,
        }


@dataclass(frozen=True, slots=True)
class SmoothMeshSnapshot:
    """Immutable simulation state for rendering and playback."""

    bounds: StockBounds
    settings: Any
    columns: tuple[SmoothColumn, ...]
    stats: tuple[tuple[str, Any], ...] = ()

    @property
    def volume_mm3(self) -> float:
        return sum(column.volume_mm3 for column in self.columns)

    @property
    def element_count(self) -> int:
        return len(self.columns)

    def to_dict(self) -> dict[str, Any]:
        return {
            "columns": len(self.columns),
            "volume_mm3": self.volume_mm3,
            "stats": {key: value for key, value in self.stats},
        }

    # SelfRendering protocol (antcam_rc4.simulation.render).
    def render_meshes(self) -> tuple[Any, ...]:
        from antcam_rc4.simulation.experimental.smooth_render import smooth_snapshot_to_mesh

        return (
            smooth_snapshot_to_mesh(self, name="stock", color=(0.52, 0.67, 0.82, 1.0), kind="stock"),
            smooth_snapshot_to_mesh(self, name="cut", color=(0.95, 0.57, 0.20, 1.0), kind="cut", sides=False),
        )

    def render_wireframe(self) -> tuple[Any, ...]:
        from antcam_rc4.simulation.experimental.smooth_render import smooth_wireframe

        return smooth_wireframe(self)


def stock_columns_from_mesh(
    mesh: LocalCorridorMesh,
    *,
    stock_top_z_mm: float,
    stock_bottom_z_mm: float = 0.0,
    fast_volume: bool = False,
    cut_region: Any = None,
) -> tuple[SmoothColumn, ...]:
    """Initial full-stock columns with a flat top, no removal applied.

    If ``cut_region`` is supplied, cells crossing its boundary are split at
    that boundary. For a V-bit this is the stock-level cone contour, so the
    groove outline is not snapped to the XY cell grid.
    """
    columns: list[SmoothColumn] = []

    def add(polygon: Polygon, source: int) -> None:
        if polygon.is_empty or polygon.area <= 1e-12:
            return
        top = tuple((x, y, stock_top_z_mm) for x, y in list(polygon.exterior.coords)[:-1])
        columns.append(
            SmoothColumn(
                polygon,
                stock_bottom_z_mm,
                top,
                source,
                "stock",
                fast_volume,
            )
        )

    for cell in mesh.cells:
        if cut_region is None:
            add(cell.polygon, cell.index)
            continue
        inside = cell.polygon.intersection(cut_region)
        outside = cell.polygon.difference(cut_region)
        for part in _parts(inside):
            add(part, cell.index)
        for part in _parts(outside):
            add(part, cell.index)
    return tuple(columns)


def _bounds(polygon: Polygon) -> tuple[float, float, float, float]:
    min_x, min_y, max_x, max_y = polygon.bounds
    return float(min_x), float(min_y), float(max_x), float(max_y)


def _triangles(polygon: Polygon) -> tuple[Polygon, ...]:
    from shapely.ops import triangulate

    result: list[Polygon] = []
    for triangle in triangulate(polygon):
        overlap = polygon.intersection(triangle)
        if overlap.is_empty:
            continue
        if abs(overlap.area - triangle.area) <= max(1e-7, triangle.area * 1e-5):
            result.append(triangle)
    return tuple(result)


def _parts(geometry) -> list[Polygon]:
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    return [part for part in getattr(geometry, "geoms", ()) if not part.is_empty]


def _top_vertices(
    polygon: Polygon,
    toolpath: LineString,
    tool: ToolProfile,
    tip_z_mm: float,
    stock_top_z_mm: float,
    stock_bottom_z_mm: float,
) -> tuple[tuple[float, float, float], ...]:
    vertices: list[tuple[float, float, float]] = []
    for x, y in list(polygon.exterior.coords)[:-1]:
        distance = float(toolpath.distance(Point(x, y)))
        z = float(tool.bottom_z(tip_z_mm, np.array([distance]), np.array([0.0]))[0])
        z = min(stock_top_z_mm, max(stock_bottom_z_mm, z))
        vertices.append((x, y, z))
    return tuple(vertices)


def _unique_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    result: list[tuple[float, float]] = []
    for point in points:
        if not any(abs(point[0] - other[0]) <= 1e-9 and abs(point[1] - other[1]) <= 1e-9 for other in result):
            result.append(point)
    return result


def _ordered_polygon(points: list[tuple[float, float]]) -> Polygon | None:
    points = _unique_points(points)
    if len(points) < 3:
        return None
    cx = sum(point[0] for point in points) / len(points)
    cy = sum(point[1] for point in points) / len(points)
    points.sort(key=lambda point: math.atan2(point[1] - cy, point[0] - cx))
    polygon = Polygon(points)
    if polygon.is_empty or polygon.area <= 1e-12 or not polygon.is_valid:
        return None
    return polygon


def _clip_triangle_by_stock(
    triangle: Polygon,
    z_values: tuple[float, float, float],
    stock_top_z_mm: float,
) -> tuple[list[Polygon], list[Polygon]]:
    """Split one linear top triangle at z = stock_top.

    Returns (cut_pieces, stock_pieces). The new edge is the real material
    contour; it is not a tool-radius buffer and it does not grid-snap.
    """
    coords = list(triangle.exterior.coords)[:3]
    eps = 1e-9
    cut_flags = [z < stock_top_z_mm - eps for z in z_values]
    if all(cut_flags):
        return [triangle], []
    stock_flags = [z > stock_top_z_mm + eps for z in z_values]
    if all(stock_flags):
        return [], [triangle]
    cut_points: list[tuple[float, float]] = []
    stock_points: list[tuple[float, float]] = []
    for index in range(3):
        nxt = (index + 1) % 3
        point = coords[index]
        next_point = coords[nxt]
        z = z_values[index]
        next_z = z_values[nxt]
        if z <= stock_top_z_mm + eps:
            cut_points.append(point)
        if z >= stock_top_z_mm - eps:
            stock_points.append(point)
        if (z - stock_top_z_mm) * (next_z - stock_top_z_mm) < 0.0:
            t = (stock_top_z_mm - z) / (next_z - z)
            crossing = (
                point[0] + t * (next_point[0] - point[0]),
                point[1] + t * (next_point[1] - point[1]),
            )
            cut_points.append(crossing)
            stock_points.append(crossing)
    return (
        [poly for poly in (_ordered_polygon(cut_points),) if poly is not None],
        [poly for poly in (_ordered_polygon(stock_points),) if poly is not None],
    )


def _top_at(
    x: float,
    y: float,
    toolpath: LineString,
    tool: ToolProfile,
    tip_z_mm: float,
    stock_top_z_mm: float,
    stock_bottom_z_mm: float,
) -> float:
    distance = float(toolpath.distance(Point(x, y)))
    z = float(tool.bottom_z(tip_z_mm, np.array([distance]), np.array([0.0]))[0])
    return min(stock_top_z_mm, max(stock_bottom_z_mm, z))


def _split_at_stock(
    polygon: Polygon,
    top: tuple[tuple[float, float, float], ...],
    stock_top_z_mm: float,
) -> tuple[list[Polygon], list[Polygon]]:
    top_map = {(round(x, 7), round(y, 7)): z for x, y, z in top}
    cut: list[Polygon] = []
    stock: list[Polygon] = []
    for triangle in _triangles(polygon):
        coords = list(triangle.exterior.coords)[:3]
        z0, z1, z2 = (top_map.get((round(x, 7), round(y, 7)), top[0][2]) for x, y in coords)
        values = (z0, z1, z2)
        cut_parts, stock_parts = _clip_triangle_by_stock(triangle, values, stock_top_z_mm)
        cut.extend(cut_parts)
        stock.extend(stock_parts)
    return cut, stock


def _column_top_from_map(
    polygon: Polygon,
    old_top: tuple[tuple[float, float, float], ...],
    stock_top_z_mm: float,
    *,
    is_cut: bool,
) -> tuple[tuple[float, float, float], ...]:
    old_map = {(round(x, 7), round(y, 7)): z for x, y, z in old_top}
    result: list[tuple[float, float, float]] = []
    for x, y in list(polygon.exterior.coords)[:-1]:
        z = old_map.get((round(x, 7), round(y, 7)), stock_top_z_mm)
        z = min(z, stock_top_z_mm)
        if is_cut and z > stock_top_z_mm - 1e-9:
            z = stock_top_z_mm
        result.append((x, y, z))
    return tuple(result)


def split_column_at_stock(
    column: SmoothColumn,
    stock_top_z_mm: float,
    *,
    fast_volume: bool = False,
) -> tuple[SmoothColumn, ...]:
    """Split one column at the material contour z=stock_top.

    Used by the incremental backend so V-bit/ball boundaries do not follow the
    XY cell grid. The split line is the real top-surface contour, not a tool
    radius buffer.
    """
    if not column.top:
        return (column,)
    if min(point[2] for point in column.top) >= stock_top_z_mm - 1e-9:
        return (column,)
    if max(point[2] for point in column.top) <= stock_top_z_mm + 1e-9:
        return (column,)
    cut_geoms, stock_geoms = _split_at_stock(column.polygon, column.top, stock_top_z_mm)
    result: list[SmoothColumn] = []
    groups = (
        (unary_union(cut_geoms) if cut_geoms else None, True),
        (unary_union(stock_geoms) if stock_geoms else None, False),
    )
    for geometry, is_cut in groups:
        for part in _parts(geometry):
            top = (
                _column_top_from_map(part, column.top, stock_top_z_mm, is_cut=True)
                if is_cut
                else tuple((x, y, stock_top_z_mm) for x, y in list(part.exterior.coords)[:-1])
            )
            if not top or max(point[2] for point in top) <= column.z0 + 1e-9:
                continue
            result.append(
                SmoothColumn(
                    part,
                    column.z0,
                    top,
                    column.source_cell,
                    "cut" if is_cut else "stock",
                    fast_volume=fast_volume,
                )
            )
    return tuple(result) if result else (column,)


def build_smooth_columns(
    mesh: LocalCorridorMesh,
    toolpath: LineString,
    tool: ToolProfile,
    tip_z_mm: float,
    *,
    stock_top_z_mm: float,
    stock_bottom_z_mm: float = 0.0,
) -> SmoothColumnsResult:
    """Keep every XY cell footprint and refine only its top Z surface.

    There is no XY clipping and no intermediate Z layer. Each original local
    cell gets one top vertex per footprint vertex, evaluated from the tool
    profile. A cell is removed only when the tool reaches below the stock bottom
    over its entire footprint.
    """
    if stock_top_z_mm <= stock_bottom_z_mm:
        raise ValueError("stock top must be above bottom")
    swept = toolpath.buffer(tool.footprint_radius_mm(), quad_segs=mesh.settings.quad_segs)
    columns: list[SmoothColumn] = []
    removed_sources: set[int] = set()
    touched_sources: set[int] = set()
    for cell in mesh.cells:
        top = _top_vertices(
            cell.polygon,
            toolpath,
            tool,
            tip_z_mm,
            stock_top_z_mm,
            stock_bottom_z_mm,
        )
        if not top or max(point[2] for point in top) <= stock_bottom_z_mm + 1e-9:
            removed_sources.add(cell.index)
            continue
        if min(point[2] for point in top) >= stock_top_z_mm - 1e-9:
            columns.append(SmoothColumn(cell.polygon, stock_bottom_z_mm, top, cell.index, "stock"))
            continue
        if max(point[2] for point in top) <= stock_bottom_z_mm + 1e-9:
            removed_sources.add(cell.index)
            continue
        cut_geoms, stock_geoms = _split_at_stock(cell.polygon, top, stock_top_z_mm)
        cell_cut = False
        for geometry in (unary_union(cut_geoms) if cut_geoms else None,):
            for part in _parts(geometry):
                part_top = _top_vertices(
                    part,
                    toolpath,
                    tool,
                    tip_z_mm,
                    stock_top_z_mm,
                    stock_bottom_z_mm,
                )
                if not part_top or max(point[2] for point in part_top) <= stock_bottom_z_mm + 1e-9:
                    continue
                columns.append(SmoothColumn(part, stock_bottom_z_mm, part_top, cell.index, "cut"))
                cell_cut = True
        for geometry in (unary_union(stock_geoms) if stock_geoms else None,):
            for part in _parts(geometry):
                part_top = tuple((x, y, stock_top_z_mm) for x, y in list(part.exterior.coords)[:-1])
                columns.append(SmoothColumn(part, stock_bottom_z_mm, part_top, cell.index, "stock"))
        if cell_cut:
            touched_sources.add(cell.index)
    return SmoothColumnsResult(
        mesh=mesh,
        toolpath=toolpath,
        tool=tool,
        tip_z_mm=tip_z_mm,
        stock_top_z_mm=stock_top_z_mm,
        stock_bottom_z_mm=stock_bottom_z_mm,
        swept=swept,
        columns=tuple(columns),
        removed_sources=tuple(sorted(removed_sources)),
        touched_sources=tuple(sorted(touched_sources)),
    )
