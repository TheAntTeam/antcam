"""FeatureGraph → layered adaptive XY prism mesh.

This is a simulation representation, not a CAD B-rep. Z is discretized into
layers; each layer is meshed in XY with a quadtree. Boundary cells are clipped by
the removed region and replaced by triangular-base prisms.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

from shapely import box
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import triangulate, unary_union

from antcam_rc4.features.models import FeatureGraph, FeatureKind, MachiningFeature
from antcam_rc4.simulation.contracts import Move, StockBounds, ToolProfile
from antcam_rc4.simulation.mesh import Point2, Prism, PrismKind, PrismLayer


@dataclass(frozen=True, slots=True)
class FeatureMeshSettings:
    base_cell_mm: float = 10.0
    min_cell_mm: float = 2.5
    layer_height_mm: float = 2.0
    max_cells: int = 200_000
    boundary_buffer_mm: float | None = None
    min_triangle_area_mm2: float = 1e-5
    quad_segs: int = 32

    def __post_init__(self) -> None:
        if self.base_cell_mm <= 0.0 or self.min_cell_mm <= 0.0:
            raise ValueError("base_cell_mm and min_cell_mm must be positive")
        if self.min_cell_mm > self.base_cell_mm:
            raise ValueError("min_cell_mm must not exceed base_cell_mm")
        if self.layer_height_mm <= 0.0:
            raise ValueError("layer_height_mm must be positive")
        if self.max_cells < 1:
            raise ValueError("max_cells must be positive")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class FeatureMeshBuild:
    layers: tuple[PrismLayer, ...]
    warnings: tuple[str, ...] = ()
    stats: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class _XYCell:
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
    def polygon(self) -> Polygon:
        return box(self.x0, self.y0, self.x1, self.y1)


@dataclass(frozen=True, slots=True)
class _Removal:
    feature: MachiningFeature
    polygon: Polygon
    z0: float
    z1: float
    tag: str


def _as_polygons(geometry) -> list[Polygon]:
    if geometry is None or geometry.is_empty:
        return []
    if isinstance(geometry, Polygon):
        return [geometry]
    if isinstance(geometry, MultiPolygon):
        return [part for part in geometry.geoms if not part.is_empty]
    return []


def _feature_footprint(feature: MachiningFeature, settings: FeatureMeshSettings) -> tuple[Polygon | None, str | None]:
    if feature.contour_segments:
        points: list[Point2] = []
        for segment in feature.contour_segments:
            for point in segment.points:
                xy = (float(point[0]), float(point[1]))
                if not points or points[-1] != xy:
                    points.append(xy)
        if len(points) >= 4:
            if points[0] != points[-1]:
                points.append(points[0])
            polygon = Polygon(points)
            if not polygon.is_valid:
                polygon = polygon.buffer(0)
            if not polygon.is_empty:
                return polygon, None
    if feature.kind is FeatureKind.HOLE and feature.opening_radius_mm:
        center_x = (feature.bbox_min[0] + feature.bbox_max[0]) * 0.5
        center_y = (feature.bbox_min[1] + feature.bbox_max[1]) * 0.5
        return Point(center_x, center_y).buffer(feature.opening_radius_mm, quad_segs=settings.quad_segs), None
    # Conservative fallback: the feature bounding box.
    polygon = box(feature.bbox_min[0], feature.bbox_min[1], feature.bbox_max[0], feature.bbox_max[1])
    return polygon, f"{feature.id}: footprint fallback to bbox"


def _removals(graph: FeatureGraph, settings: FeatureMeshSettings) -> tuple[list[_Removal], list[str]]:
    removals: list[_Removal] = []
    warnings: list[str] = []
    for feature in graph.features:
        if feature.kind not in {FeatureKind.POCKET, FeatureKind.SLOT, FeatureKind.HOLE}:
            continue
        if feature.kind is FeatureKind.HOLE and feature.setup != "3axis":
            warnings.append(f"{feature.id}: non-vertical hole skipped in XY prism mesh")
            continue
        polygon, warning = _feature_footprint(feature, settings)
        if warning:
            warnings.append(warning)
        if polygon is None or polygon.is_empty:
            warnings.append(f"{feature.id}: empty footprint skipped")
            continue
        z0 = float(feature.bbox_min[2])
        z1 = float(feature.bbox_max[2])
        if feature.entry_z_mm is not None:
            z1 = float(feature.entry_z_mm)
        if feature.depth_mm is not None and feature.entry_z_mm is not None:
            z0 = float(feature.entry_z_mm - feature.depth_mm)
        if z1 <= z0:
            warnings.append(f"{feature.id}: empty Z interval skipped")
            continue
        removals.append(_Removal(feature=feature, polygon=polygon, z0=z0, z1=z1, tag=feature.kind.value))
    return removals, warnings


def _z_levels(
    stock: StockBounds,
    removals: list[_Removal],
    layer_height: float,
    moves: tuple[Move, ...] = (),
) -> list[float]:
    cuts = {float(stock.bottom_z), float(stock.top_z)}
    for removal in removals:
        cuts.add(max(stock.bottom_z, min(stock.top_z, removal.z0)))
        cuts.add(max(stock.bottom_z, min(stock.top_z, removal.z1)))
    for move in moves:
        if not move.is_cutting:
            continue
        cuts.add(max(stock.bottom_z, min(stock.top_z, move.start[2])))
        cuts.add(max(stock.bottom_z, min(stock.top_z, move.end[2])))
    ordered = sorted(cuts)
    levels: list[float] = []
    for z0, z1 in zip(ordered, ordered[1:], strict=False):
        if z1 - z0 <= 1e-9:
            continue
        count = max(1, int(math.ceil((z1 - z0) / layer_height)))
        for index in range(count):
            levels.append(z0 + (z1 - z0) * index / count)
    levels.append(ordered[-1])
    return levels


def _toolpath_polygons(
    moves: tuple[Move, ...],
    tool: ToolProfile | None,
    margin_mm: float,
) -> list[Polygon]:
    if tool is None:
        return []
    radius = tool.footprint_radius_mm() + margin_mm
    if radius <= 0.0:
        return []
    polygons: list[Polygon] = []
    for move in moves:
        if not move.is_cutting:
            continue
        start = (move.start[0], move.start[1])
        end = (move.end[0], move.end[1])
        if math.dist(start, end) <= 1e-9:
            polygons.append(Point(start).buffer(radius, quad_segs=16))
        else:
            polygons.append(LineString([start, end]).buffer(radius, quad_segs=16))
    return polygons


def _root_cells(stock: StockBounds, base: float) -> list[_XYCell]:
    cells: list[_XYCell] = []
    x = stock.min_x
    while x < stock.max_x - 1e-9:
        y = stock.min_y
        x1 = min(stock.max_x, x + base)
        while y < stock.max_y - 1e-9:
            y1 = min(stock.max_y, y + base)
            cells.append(_XYCell(x, y, x1, y1, 0))
            y = y1
        x = x1
    return cells


def _refine(cells: list[_XYCell], boundary_buffer, settings: FeatureMeshSettings) -> list[_XYCell]:
    result: list[_XYCell] = []
    for cell in cells:
        size = max(cell.width, cell.height)
        if size <= settings.min_cell_mm + 1e-9 or not cell.polygon.intersects(boundary_buffer):
            result.append(cell)
            continue
        mx = (cell.x0 + cell.x1) * 0.5
        my = (cell.y0 + cell.y1) * 0.5
        result.extend(
            _refine(
                [
                    _XYCell(cell.x0, cell.y0, mx, my, cell.depth + 1),
                    _XYCell(mx, cell.y0, cell.x1, my, cell.depth + 1),
                    _XYCell(cell.x0, my, mx, cell.y1, cell.depth + 1),
                    _XYCell(mx, my, cell.x1, cell.y1, cell.depth + 1),
                ],
                boundary_buffer,
                settings,
            )
        )
    return result


def _triangulate_material(material, settings: FeatureMeshSettings) -> tuple[Polygon, ...]:
    triangles: list[Polygon] = []
    for polygon in _as_polygons(material):
        if polygon.area <= settings.min_triangle_area_mm2:
            continue
        for triangle in triangulate(polygon):
            overlap = polygon.intersection(triangle)
            if overlap.is_empty:
                continue
            if abs(overlap.area - triangle.area) <= max(settings.min_triangle_area_mm2, triangle.area * 1e-4):
                triangles.append(triangle)
    return tuple(triangles)


def _prism_from_polygon(
    polygon: Polygon,
    z0: float,
    z1: float,
    kind: PrismKind,
    cell: _XYCell,
    tags: tuple[str, ...],
) -> Prism:
    points = tuple((float(x), float(y)) for x, y in list(polygon.exterior.coords)[:-1])
    return Prism(
        base=points,
        z0=z0,
        z1=z1,
        kind=kind,
        source_cell=(cell.x0, cell.y0, cell.x1, cell.y1),
        tags=tags,
    )


def build_feature_mesh(
    graph: FeatureGraph,
    stock: StockBounds,
    settings: FeatureMeshSettings | None = None,
    *,
    moves: tuple[Move, ...] | list[Move] = (),
    tool: ToolProfile | None = None,
) -> FeatureMeshBuild:
    settings = settings or FeatureMeshSettings()
    moves = tuple(moves)
    removals, warnings = _removals(graph, settings)
    if not removals and not moves:
        warnings.append("no removable features or toolpath: the mesh is a solid stock block")
    z_levels = _z_levels(stock, removals, settings.layer_height_mm, moves)

    toolpath_polygons = _toolpath_polygons(
        moves,
        tool,
        settings.min_cell_mm * 1.4,
    )
    boundary_shapes = [removal.polygon.boundary for removal in removals]
    boundary_shapes.extend(polygon.boundary for polygon in toolpath_polygons)
    all_boundaries = unary_union(boundary_shapes) if boundary_shapes else None
    buffer_distance = settings.boundary_buffer_mm
    if buffer_distance is None:
        buffer_distance = settings.min_cell_mm * 1.4
    boundary_buffer = all_boundaries.buffer(buffer_distance) if all_boundaries is not None else None
    roots = _root_cells(stock, settings.base_cell_mm)
    leaves = _refine(roots, boundary_buffer, settings) if boundary_buffer is not None else roots
    if len(leaves) > settings.max_cells:
        warnings.append(f"adaptive leaves {len(leaves)} exceed max_cells {settings.max_cells}; mesh may be coarse")

    layers: list[PrismLayer] = []
    for z0, z1 in zip(z_levels, z_levels[1:], strict=False):
        active = [
            removal
            for removal in removals
            if z0 >= removal.z0 - 1e-7 and z1 <= removal.z1 + 1e-7
        ]
        removed_union = unary_union([removal.polygon for removal in active]) if active else None
        tags = tuple(sorted({removal.tag for removal in active}))
        prisms: list[Prism] = []
        deleted = 0
        boundary = 0
        full = 0
        for cell in leaves:
            cell_poly = cell.polygon
            if removed_union is None or removed_union.is_empty:
                prisms.append(_prism_from_polygon(cell_poly, z0, z1, PrismKind.QUAD, cell, ()))
                full += 1
                continue
            material = cell_poly.difference(removed_union)
            removed = cell_poly.intersection(removed_union)
            if material.area <= settings.min_triangle_area_mm2:
                deleted += 1
            elif removed.area <= settings.min_triangle_area_mm2:
                prisms.append(_prism_from_polygon(cell_poly, z0, z1, PrismKind.QUAD, cell, tags))
                full += 1
            else:
                triangles = _triangulate_material(material, settings)
                if not triangles:
                    deleted += 1
                    continue
                boundary += 1
                for triangle in triangles:
                    prisms.append(_prism_from_polygon(triangle, z0, z1, PrismKind.TRI, cell, tags))
        layers.append(
            PrismLayer(
                z0=z0,
                z1=z1,
                prisms=tuple(prisms),
                deleted_cells=deleted,
                boundary_cells=boundary,
                full_cells=full,
            )
        )

    total_prisms = sum(len(layer.prisms) for layer in layers)
    total_volume = sum(layer.volume for layer in layers)
    stats = (
        ("layers", len(layers)),
        ("xy_leaves", len(leaves)),
        ("prisms", total_prisms),
        ("volume_mm3", total_volume),
        ("removable_features", len(removals)),
        ("toolpath_polygons", len(toolpath_polygons)),
    )
    return FeatureMeshBuild(layers=tuple(layers), warnings=tuple(dict.fromkeys(warnings)), stats=stats)


__all__ = ["FeatureMeshBuild", "FeatureMeshSettings", "build_feature_mesh"]
