"""Tool-aware 2.5D area clearing (Phase 2).

This is intentionally not a generic "pocket operation". It computes tool-center
loops from the real tool radius, allowances and stepover, handles islands, asks
the capability layer for a valid entry, and returns explainable metadata.

It does not generate Z motion or G-code. The planner applies depth passes and
turns the loops into motion primitives.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from shapely.geometry import Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from antcam_rc4.toolpath.capabilities import (
    EntryDecision,
    FeatureAccess,
    MaterialContext,
    ToolAsset,
    decide_entry,
)
from antcam_rc4.toolpath.ordering import order_loops

Point2 = tuple[float, float]
ClearingStrategy = Literal["auto", "offset"]


@dataclass(frozen=True, slots=True)
class ClearingSettings:
    """Inputs for one 2.5D clearing region."""

    depth_mm: float
    stepdown_mm: float
    stepover_mm: float | None = None
    stock_allowance_mm: float = 0.0
    finish_allowance_mm: float = 0.0
    strategy: ClearingStrategy = "auto"
    available_ramp_length_mm: float | None = None
    helix_pocket_radius_mm: float | None = None
    has_pilot_hole: bool = False
    lateral_entry_possible: bool = False
    closed_pocket: bool = True
    feature_kind: str = "pocket"
    max_loops: int = 500
    min_loop_area_mm2: float = 1e-6
    simplify_tolerance_mm: float = 0.01
    quad_segs: int = 16


@dataclass(frozen=True, slots=True)
class ClearingLoop:
    """One closed tool-center loop.

    ``region_index`` names the connected piece of the cleared region this loop belongs to: two loops of
    different regions are separated by an island, so linking them in the cut would cross the part.
    """

    points: tuple[Point2, ...]
    kind: Literal["outer", "island"]
    pass_index: int
    area_mm2: float
    length_mm: float
    region_index: int = 0

    @property
    def start(self) -> Point2:
        return self.points[0]

    @property
    def end(self) -> Point2:
        return self.points[-1]


@dataclass(frozen=True, slots=True)
class ClearingResult:
    """Loops plus entry decision, metrics and assumptions."""

    strategy: str
    tool_id: str
    loops: tuple[ClearingLoop, ...]
    entry: EntryDecision
    stepover_mm: float
    offset_mm: float
    depth_passes: int
    total_length_mm: float
    cleared_area_mm2: float
    warnings: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return bool(self.loops) and self.entry.allowed

    def to_dict(self) -> dict:
        return {
            "strategy": self.strategy,
            "tool_id": self.tool_id,
            "loop_count": len(self.loops),
            "entry": self.entry.to_dict(),
            "stepover_mm": self.stepover_mm,
            "offset_mm": self.offset_mm,
            "depth_passes": self.depth_passes,
            "total_length_mm": self.total_length_mm,
            "cleared_area_mm2": self.cleared_area_mm2,
            "warnings": list(self.warnings),
            "assumptions": list(self.assumptions),
        }


def _polygons(geometry) -> list[Polygon]:
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    parts = getattr(geometry, "geoms", None)
    if parts is not None:
        result: list[Polygon] = []
        for part in parts:
            result.extend(_polygons(part))
        return result
    return []


def _ring_points(ring) -> tuple[Point2, ...]:
    points: list[Point2] = []
    for x, y in ring.coords:
        point = (float(x), float(y))
        if not points or points[-1] != point:
            points.append(point)
    if len(points) > 1 and points[0] != points[-1]:
        points.append(points[0])
    return tuple(points)


def _loop_length(points: tuple[Point2, ...]) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:], strict=False))


def clear_polygon(
    tool: ToolAsset,
    material: MaterialContext,
    polygon: Polygon,
    *,
    settings: ClearingSettings,
) -> ClearingResult:
    """Convenience wrapper for a Shapely polygon (used by rest machining)."""
    outer = [(float(x), float(y)) for x, y in polygon.exterior.coords]
    holes = [[(float(x), float(y)) for x, y in ring.coords] for ring in polygon.interiors]
    return clear_area(tool, material, outer, holes=holes, settings=settings)


def clear_area(
    tool: ToolAsset,
    material: MaterialContext,
    outer: list[Point2] | tuple[Point2, ...],
    *,
    holes: list[list[Point2]] | tuple[tuple[Point2, ...], ...] = (),
    settings: ClearingSettings,
) -> ClearingResult:
    """Generate tool-aware offset loops for one 2.5D region.

    The tool-center region is the outer polygon eroded by
    ``tool.radius + stock_allowance + finish_allowance``. Holes are expanded by
    the same distance so the tool stays clear of islands. Loops are concentric
    offsets at ``stepover_mm``.

    Phase 2 deliberately stops at 2D loops and an entry decision. Adaptive
    constant-engagement and rest machining are later phases.
    """
    if settings.strategy not in {"auto", "offset"}:
        raise ValueError(f"unsupported clearing strategy: {settings.strategy}")
    if len(outer) < 3:
        raise ValueError("outer region needs at least 3 points")
    if settings.depth_mm <= 0.0:
        raise ValueError("depth_mm must be positive")
    if settings.stepdown_mm <= 0.0:
        raise ValueError("stepdown_mm must be positive")
    if settings.stock_allowance_mm < 0.0 or settings.finish_allowance_mm < 0.0:
        raise ValueError("allowances must be non-negative")
    if tool.diameter_mm <= 0.0 or tool.radius_mm <= 0.0:
        raise ValueError("tool diameter must be positive")

    warnings: list[str] = []
    assumptions: list[str] = [
        "Offset clearing with constant stepover; adaptive/constant engagement is a later phase.",
        "Loops are tool-center 2D geometry; depth passes and Z motion are applied by the planner.",
        "Loop ordering is deterministic nearest-neighbour (Phase 2 fallback).",
    ]

    stepover = settings.stepover_mm if settings.stepover_mm is not None else tool.diameter_mm * 0.4
    if stepover <= 0.0:
        raise ValueError("stepover_mm must be positive")
    if stepover > tool.diameter_mm:
        warnings.append(
            f"stepover {stepover:.3f} mm is larger than the cutter diameter; clamped to {tool.diameter_mm:.3f} mm"
        )
        stepover = tool.diameter_mm
    if stepover > tool.diameter_mm * 0.75:
        warnings.append("stepover is above 75% of the cutter diameter: high engagement")

    offset_mm = tool.radius_mm + settings.stock_allowance_mm + settings.finish_allowance_mm
    if settings.finish_allowance_mm > 0.0:
        warnings.append(f"finish allowance {settings.finish_allowance_mm:.3f} mm is left for a separate finishing pass")

    outer_poly = Polygon(outer)
    if not outer_poly.is_valid:
        repaired = outer_poly.buffer(0)
        warnings.append("outer region was invalid and has been repaired with buffer(0)")
        outer_poly = repaired
    if outer_poly.is_empty:
        return ClearingResult(
            strategy="offset",
            tool_id=tool.id,
            loops=(),
            entry=decide_entry(tool, material, FeatureAccess(kind=settings.feature_kind, depth_mm=settings.depth_mm)),
            stepover_mm=stepover,
            offset_mm=offset_mm,
            depth_passes=max(1, math.ceil(settings.depth_mm / settings.stepdown_mm)),
            total_length_mm=0.0,
            cleared_area_mm2=0.0,
            warnings=tuple(warnings + ["outer region is empty"]),
            assumptions=tuple(assumptions),
        )

    clear = outer_poly.buffer(-offset_mm, quad_segs=settings.quad_segs, join_style=2)
    if holes:
        island_clear = unary_union(
            [
                Polygon(hole).buffer(offset_mm, quad_segs=settings.quad_segs, join_style=2)
                for hole in holes
                if len(hole) >= 3
            ]
        )
        clear = clear.difference(island_clear)
    if clear.is_empty:
        warnings.append("tool does not fit: the region is empty after tool radius and allowances")

    loops: list[ClearingLoop] = []
    current = clear
    pass_index = 0
    while not current.is_empty and pass_index < settings.max_loops:
        before = current.area
        for region_index, polygon in enumerate(_polygons(current)):
            if polygon.area < settings.min_loop_area_mm2:
                continue
            oriented = orient(polygon, sign=1.0)
            if settings.simplify_tolerance_mm > 0.0:
                oriented = oriented.simplify(settings.simplify_tolerance_mm, preserve_topology=True)
            exterior = _ring_points(oriented.exterior)
            if len(exterior) >= 4:
                loops.append(
                    ClearingLoop(
                        points=exterior,
                        kind="outer",
                        pass_index=pass_index,
                        area_mm2=float(Polygon(exterior).area),
                        length_mm=_loop_length(exterior),
                        region_index=region_index,
                    )
                )
            for interior in oriented.interiors:
                island = _ring_points(interior)
                if len(island) >= 4:
                    loops.append(
                        ClearingLoop(
                            points=island,
                            kind="island",
                            pass_index=pass_index,
                            area_mm2=float(Polygon(island).area),
                            length_mm=_loop_length(island),
                            region_index=region_index,
                        )
                    )
        next_region = current.buffer(-stepover, quad_segs=settings.quad_segs, join_style=2)
        if next_region.is_empty or abs(next_region.area - before) < 1e-9:
            break
        current = next_region
        pass_index += 1

    loops = order_loops(loops, start_point=(0.0, 0.0), retract_cost_mm=2.0)
    entry_feature = FeatureAccess(
        kind=settings.feature_kind,
        depth_mm=settings.depth_mm,
        pocket_radius_mm=settings.helix_pocket_radius_mm,
        available_ramp_length_mm=settings.available_ramp_length_mm,
        has_pilot_hole=settings.has_pilot_hole,
        lateral_entry_possible=settings.lateral_entry_possible,
        closed_pocket=settings.closed_pocket,
    )
    entry = decide_entry(tool, material, entry_feature)
    if not entry.allowed:
        warnings.append("entry is blocked; loops are generated for preview/analysis only")
    warnings.extend(entry.warnings)

    total_length = sum(loop.length_mm for loop in loops)
    depth_passes = max(1, math.ceil(settings.depth_mm / settings.stepdown_mm))
    if not loops:
        warnings.append("no clearing loops were produced")
    if loops and min(loop.area_mm2 for loop in loops) < tool.diameter_mm**2 * 0.05:
        warnings.append("some loops are very small relative to the cutter: check corner access")

    return ClearingResult(
        strategy="offset",
        tool_id=tool.id,
        loops=tuple(loops),
        entry=entry,
        stepover_mm=stepover,
        offset_mm=offset_mm,
        depth_passes=depth_passes,
        total_length_mm=total_length,
        cleared_area_mm2=float(clear.area) if not clear.is_empty else 0.0,
        warnings=tuple(warnings),
        assumptions=tuple(assumptions),
    )
