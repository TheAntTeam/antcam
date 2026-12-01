"""3D local swept-tube reference: straight path, flat cylindrical tool.

This is deliberately a narrow 3D prototype, not the final general backend:

- path along X;
- flat tool (constant circular cross-section);
- local tube mesh around the path, no global stock Z layers;
- YZ cross-section mesh refined around the tool boundary;
- fully covered cells removed;
- partial cells clipped and triangulated;
- remaining triangles extruded along X as triangular-base prisms.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import triangulate

Point2 = tuple[float, float]
Point3 = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class SweptTubeSettings:
    cross_base_cell_mm: float = 10.0
    cross_min_cell_mm: float = 1.25
    fine_margin_mm: float = 1.0
    outer_margin_mm: float = 3.0
    max_cells: int = 100_000
    quad_segs: int = 32

    def __post_init__(self) -> None:
        if self.cross_base_cell_mm <= 0.0 or self.cross_min_cell_mm <= 0.0:
            raise ValueError("cell sizes must be positive")
        if self.cross_min_cell_mm > self.cross_base_cell_mm:
            raise ValueError("cross_min_cell_mm must not exceed cross_base_cell_mm")
        if self.fine_margin_mm < 0.0 or self.outer_margin_mm < self.fine_margin_mm:
            raise ValueError("margins must satisfy 0 <= fine <= outer")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CrossSectionCell:
    index: int
    polygon: Polygon
    source_cell: tuple[float, float, float, float]
    depth: int
    fine: bool

    @property
    def area_mm2(self) -> float:
        return float(self.polygon.area)


@dataclass(frozen=True, slots=True)
class TubePrism:
    triangle: tuple[Point2, Point2, Point2]
    x0: float
    x1: float
    source_cell: int = -1

    @property
    def area_mm2(self) -> float:
        return float(Polygon(self.triangle).area)

    @property
    def volume_mm3(self) -> float:
        return self.area_mm2 * max(0.0, self.x1 - self.x0)

    @property
    def vertices3d(self) -> tuple[Point3, ...]:
        return tuple((self.x0, y, z) for y, z in self.triangle) + tuple((self.x1, y, z) for y, z in self.triangle)


@dataclass(frozen=True, slots=True)
class SweptTubeResult:
    path: LineString
    tool_radius_mm: float
    length_mm: float
    corridor: BaseGeometry
    fine_band: BaseGeometry
    tool_circle: BaseGeometry
    settings: SweptTubeSettings
    cells: tuple[CrossSectionCell, ...]
    removed: tuple[CrossSectionCell, ...]
    partial: tuple[CrossSectionCell, ...]
    untouched: tuple[CrossSectionCell, ...]
    remaining_triangles: tuple[Polygon, ...]
    prisms: tuple[TubePrism, ...]

    @property
    def cross_section_area_mm2(self) -> float:
        return sum(cell.area_mm2 for cell in self.cells)

    @property
    def remaining_area_mm2(self) -> float:
        # All remaining material, including untouched cells and clipped pieces.
        return sum(polygon.area for polygon in self.remaining_triangles)

    @property
    def removed_area_mm2(self) -> float:
        return self.cross_section_area_mm2 - self.remaining_area_mm2

    @property
    def removed_volume_mm3(self) -> float:
        return self.removed_area_mm2 * self.length_mm

    @property
    def remaining_volume_mm3(self) -> float:
        return self.remaining_area_mm2 * self.length_mm

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_radius_mm": self.tool_radius_mm,
            "length_mm": self.length_mm,
            "settings": self.settings.to_dict(),
            "cross_section_cells": len(self.cells),
            "removed_cells": len(self.removed),
            "partial_cells": len(self.partial),
            "untouched_cells": len(self.untouched),
            "remaining_triangles": len(self.remaining_triangles),
            "prisms": len(self.prisms),
            "cross_section_area_mm2": self.cross_section_area_mm2,
            "removed_area_mm2": self.removed_area_mm2,
            "remaining_area_mm2": self.remaining_area_mm2,
            "removed_volume_mm3": self.removed_volume_mm3,
            "remaining_volume_mm3": self.remaining_volume_mm3,
        }


def _root_cells(radius: float, base: float) -> list[tuple[float, float, float, float, int]]:
    cells: list[tuple[float, float, float, float, int]] = []
    x = -radius
    while x < radius - 1e-9:
        right = min(radius, x + base)
        y = -radius
        while y < radius - 1e-9:
            top = min(radius, y + base)
            cells.append((x, y, right, top, 0))
            y = top
        x = right
    return cells


def _triangle_xy(triangle: Polygon) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    (x0, y0), (x1, y1), (x2, y2) = list(triangle.exterior.coords)[:3]
    return (float(x0), float(y0)), (float(x1), float(y1)), (float(x2), float(y2))


def _triangulate_inside(polygon: Polygon) -> tuple[Polygon, ...]:
    triangles: list[Polygon] = []
    for triangle in triangulate(polygon):
        overlap = polygon.intersection(triangle)
        if overlap.is_empty:
            continue
        if abs(overlap.area - triangle.area) <= max(1e-7, triangle.area * 1e-5):
            triangles.append(triangle)
    return tuple(triangles)


def build_swept_tube(
    tool_radius_mm: float,
    length_mm: float,
    *,
    settings: SweptTubeSettings | None = None,
) -> SweptTubeResult:
    if tool_radius_mm <= 0.0 or length_mm <= 0.0:
        raise ValueError("tool radius and length must be positive")
    settings = settings or SweptTubeSettings()
    outer_radius = tool_radius_mm + settings.outer_margin_mm
    corridor = Point(0.0, 0.0).buffer(outer_radius, quad_segs=settings.quad_segs)
    tool_circle = Point(0.0, 0.0).buffer(tool_radius_mm, quad_segs=settings.quad_segs)
    inner = max(0.0, tool_radius_mm - settings.fine_margin_mm)
    fine_band = corridor.difference(Point(0.0, 0.0).buffer(inner, quad_segs=settings.quad_segs))

    stack = _root_cells(outer_radius, settings.cross_base_cell_mm)
    leaves: list[tuple[float, float, float, float, int]] = []
    while stack:
        x0, y0, x1, y1, depth = stack.pop()
        cell = box(x0, y0, x1, y1)
        if not cell.intersects(corridor):
            continue
        size = max(x1 - x0, y1 - y0)
        if size > settings.cross_min_cell_mm + 1e-9 and cell.intersects(fine_band):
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

    cells: list[CrossSectionCell] = []
    for leaf in leaves:
        clipped = box(*leaf[:4]).intersection(corridor)
        if clipped.is_empty:
            continue
        cells.append(
            CrossSectionCell(
                index=len(cells),
                polygon=clipped,
                source_cell=leaf[:4],
                depth=leaf[4],
                fine=box(*leaf[:4]).intersects(fine_band),
            )
        )

    removed: list[CrossSectionCell] = []
    partial: list[CrossSectionCell] = []
    untouched: list[CrossSectionCell] = []
    remaining_triangles: list[Polygon] = []
    for cell in cells:
        polygon = cell.polygon
        if polygon.disjoint(tool_circle):
            untouched.append(cell)
            remaining_triangles.extend(_triangulate_inside(polygon))
        elif tool_circle.covers(polygon):
            removed.append(cell)
        else:
            material = polygon.difference(tool_circle)
            if material.is_empty or material.area <= 1e-9:
                removed.append(cell)
                continue
            partial.append(cell)
            parts = [material] if material.geom_type == "Polygon" else list(getattr(material, "geoms", ()))
            for part in parts:
                remaining_triangles.extend(_triangulate_inside(part))

    path = LineString([(0.0, 0.0), (length_mm, 0.0)])
    prisms = tuple(
        TubePrism(
            triangle=_triangle_xy(triangle),
            x0=0.0,
            x1=length_mm,
        )
        for triangle in remaining_triangles
    )
    return SweptTubeResult(
        path=path,
        tool_radius_mm=tool_radius_mm,
        length_mm=length_mm,
        corridor=corridor,
        fine_band=fine_band,
        tool_circle=tool_circle,
        settings=settings,
        cells=tuple(cells),
        removed=tuple(removed),
        partial=tuple(partial),
        untouched=tuple(untouched),
        remaining_triangles=tuple(remaining_triangles),
        prisms=prisms,
    )


__all__ = [
    "CrossSectionCell",
    "Point2",
    "Point3",
    "SweptTubeResult",
    "SweptTubeSettings",
    "TubePrism",
    "build_swept_tube",
]
