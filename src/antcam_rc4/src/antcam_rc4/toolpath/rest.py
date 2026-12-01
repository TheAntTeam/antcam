"""Rest machining: what the previous tool did not cover.

The coverage model is geometric and conservative: every previous tool-center
loop is buffered by its cutter radius, and the rest is the original region minus
that union. It is a 2.5D approximation, not a voxel stock simulation.
"""

from __future__ import annotations

from dataclasses import dataclass

from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from antcam_rc4.toolpath.area_clearing import ClearingLoop, ClearingResult, ClearingSettings, clear_polygon
from antcam_rc4.toolpath.capabilities import MaterialContext, ToolAsset

Point2 = tuple[float, float]


@dataclass(frozen=True, slots=True)
class RestRegion:
    polygons: tuple[Polygon, ...]
    area_mm2: float
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "polygon_count": len(self.polygons),
            "area_mm2": self.area_mm2,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True, slots=True)
class RestMachiningResult:
    rest: RestRegion
    results: tuple[ClearingResult, ...]
    total_loops: int
    total_length_mm: float
    warnings: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return bool(self.results) and all(result.allowed for result in self.results)

    def to_dict(self) -> dict:
        return {
            "rest": self.rest.to_dict(),
            "region_results": len(self.results),
            "total_loops": self.total_loops,
            "total_length_mm": self.total_length_mm,
            "allowed": self.allowed,
            "warnings": list(self.warnings),
            "assumptions": list(self.assumptions),
        }


def rest_region(
    outer: list[Point2] | tuple[Point2, ...],
    *,
    holes: list[list[Point2]] | tuple[tuple[Point2, ...], ...] = (),
    previous_loops: tuple[ClearingLoop, ...] | list[ClearingLoop],
    previous_tool: ToolAsset,
    margin_mm: float = 0.0,
    min_area_mm2: float = 1.0,
) -> RestRegion:
    """Return the area not covered by the previous tool-center loops."""
    if len(outer) < 3:
        raise ValueError("outer region needs at least 3 points")
    if previous_tool.radius_mm <= 0.0:
        raise ValueError("previous tool radius must be positive")
    if margin_mm < 0.0:
        raise ValueError("margin_mm must be non-negative")

    original = Polygon(outer)
    if not original.is_valid:
        original = original.buffer(0)
    if holes:
        original = original.difference(unary_union([Polygon(hole) for hole in holes if len(hole) >= 3]))

    coverage_parts = []
    for loop in previous_loops:
        if len(loop.points) < 2:
            continue
        coverage_parts.append(LineString(loop.points).buffer(previous_tool.radius_mm + margin_mm))
    coverage = unary_union(coverage_parts) if coverage_parts else None
    rest = original if coverage is None else original.difference(coverage)

    polygons: list[Polygon] = []
    for polygon in getattr(rest, "geoms", [rest]):
        if polygon.geom_type == "Polygon" and polygon.area >= min_area_mm2:
            polygons.append(polygon)
    warnings: list[str] = []
    if rest.area > 0 and not polygons:
        warnings.append(f"rest area {rest.area:.3f} mm2 is below the minimum threshold and was discarded")
    return RestRegion(
        polygons=tuple(polygons),
        area_mm2=sum(polygon.area for polygon in polygons),
        warnings=tuple(warnings),
    )


def rest_machining(
    outer: list[Point2] | tuple[Point2, ...],
    *,
    holes: list[list[Point2]] | tuple[tuple[Point2, ...], ...] = (),
    previous_loops: tuple[ClearingLoop, ...] | list[ClearingLoop],
    previous_tool: ToolAsset,
    new_tool: ToolAsset,
    material: MaterialContext,
    settings: ClearingSettings,
    margin_mm: float = 0.0,
    min_area_mm2: float = 1.0,
) -> RestMachiningResult:
    """Clear residual regions with a smaller tool."""
    rest = rest_region(
        outer,
        holes=holes,
        previous_loops=previous_loops,
        previous_tool=previous_tool,
        margin_mm=margin_mm,
        min_area_mm2=min_area_mm2,
    )
    results: list[ClearingResult] = []
    for polygon in rest.polygons:
        results.append(clear_polygon(new_tool, material, polygon, settings=settings))
    total_loops = sum(len(result.loops) for result in results)
    total_length = sum(result.total_length_mm for result in results)
    warnings: list[str] = list(rest.warnings)
    if not rest.polygons:
        warnings.append("no residual region to machine")
    return RestMachiningResult(
        rest=rest,
        results=tuple(results),
        total_loops=total_loops,
        total_length_mm=total_length,
        warnings=tuple(warnings),
        assumptions=(
            "Rest region is a 2.5D geometric difference of buffered previous paths.",
            "For a true stock-aware rest, use the heightfield/SDF simulator later.",
        ),
    )
