"""Tool-aware 2.5D contour finishing.

A finishing pass is not a smaller pocketing operation. It offsets the boundary
by the cutter radius plus stock allowance, keeps islands clear, and returns a
separate entry/exit decision and scallop metadata.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

from antcam_rc4.toolpath.area_clearing import ClearingLoop
from antcam_rc4.toolpath.capabilities import (
    EntryDecision,
    ExitDecision,
    FeatureAccess,
    MaterialContext,
    ToolAsset,
    decide_entry,
    decide_exit,
)
from antcam_rc4.toolpath.ordering import order_loops

Point2 = tuple[float, float]


@dataclass(frozen=True, slots=True)
class FinishingSettings:
    depth_mm: float
    stepdown_mm: float
    stock_allowance_mm: float = 0.0
    offset_mm: float | None = None
    """Offset of the loop from the surface, when it is not simply the tool radius. A ball finishing a steep
    face touches it with the *side* of the sphere: the tool axis sits ``R sin(theta)`` from the contact."""
    stepover_mm: float | None = None
    scallop_mm: float | None = None
    available_ramp_length_mm: float | None = None
    helix_pocket_radius_mm: float | None = None
    feature_kind: str = "profile"
    closed_pocket: bool = True
    outside_profile: bool = False
    """The tool runs *outside* the silhouette (an outer profile on the stock edge) instead of inside a
    closed region. Without this the loop would be offset inward and cut the part itself."""
    simplify_tolerance_mm: float = 0.01
    quad_segs: int = 16


@dataclass(frozen=True, slots=True)
class FinishingResult:
    loops: tuple[ClearingLoop, ...]
    entry: EntryDecision
    exit_decision: ExitDecision
    stepover_mm: float | None
    scallop_mm: float | None
    offset_mm: float
    depth_passes: int
    total_length_mm: float
    warnings: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return bool(self.loops) and self.entry.allowed

    def to_dict(self) -> dict:
        return {
            "loop_count": len(self.loops),
            "entry": self.entry.to_dict(),
            "exit": {
                "retract_to_clearance": self.exit_decision.retract_to_clearance,
                "lead_out": self.exit_decision.lead_out,
                "stay_down": self.exit_decision.stay_down,
                "warnings": list(self.exit_decision.warnings),
            },
            "stepover_mm": self.stepover_mm,
            "scallop_mm": self.scallop_mm,
            "offset_mm": self.offset_mm,
            "depth_passes": self.depth_passes,
            "total_length_mm": self.total_length_mm,
            "warnings": list(self.warnings),
            "assumptions": list(self.assumptions),
            "allowed": self.allowed,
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


def _scallop(stepover_mm: float | None, radius_mm: float | None) -> float | None:
    if stepover_mm is None or radius_mm is None or stepover_mm <= 0.0 or radius_mm <= 0.0:
        return None
    return stepover_mm * stepover_mm / (8.0 * radius_mm)


def finish_contour(
    tool: ToolAsset,
    material: MaterialContext,
    outer: list[Point2] | tuple[Point2, ...],
    *,
    holes: list[list[Point2]] | tuple[tuple[Point2, ...], ...] = (),
    settings: FinishingSettings,
) -> FinishingResult:
    """Generate one contour finishing pass per depth."""
    if len(outer) < 3:
        raise ValueError("outer region needs at least 3 points")
    if settings.depth_mm <= 0.0:
        raise ValueError("depth_mm must be positive")
    if settings.stepdown_mm <= 0.0:
        raise ValueError("stepdown_mm must be positive")
    if settings.stock_allowance_mm < 0.0:
        raise ValueError("stock_allowance_mm must be non-negative")
    if tool.diameter_mm <= 0.0:
        raise ValueError("tool diameter must be positive")

    warnings: list[str] = []
    assumptions: list[str] = [
        "Single 2.5D contour finishing pass per depth; 3D parallel/scallop passes are later.",
        "Scallop is reported for ball/bull tools from the requested stepover; it is not a generated 3D pass yet.",
    ]

    outer_poly = Polygon(outer)
    if not outer_poly.is_valid:
        outer_poly = outer_poly.buffer(0)
        warnings.append("outer region was invalid and has been repaired with buffer(0)")

    offset_mm = settings.offset_mm if settings.offset_mm is not None else tool.radius_mm + settings.stock_allowance_mm
    if settings.outside_profile:
        # The tool's centre must stay one radius *outside* the silhouette: buffering outward, not inward.
        finish_region = outer_poly.buffer(offset_mm, quad_segs=settings.quad_segs, join_style=2)
        assumptions.append("Outside profile: the path is the silhouette offset outward by the tool radius.")
    else:
        finish_region = outer_poly.buffer(-offset_mm, quad_segs=settings.quad_segs, join_style=2)
    if holes and not settings.outside_profile:
        from shapely.ops import unary_union

        island_clear = unary_union(
            [
                Polygon(hole).buffer(offset_mm, quad_segs=settings.quad_segs, join_style=2)
                for hole in holes
                if len(hole) >= 3
            ]
        )
        finish_region = finish_region.difference(island_clear)

    loops: list[ClearingLoop] = []
    if not finish_region.is_empty:
        for polygon in _polygons(finish_region):
            # Climb milling: the part stays on the same side of the cut. Inside a region the tool walks
            # counter-clockwise around it; outside a part it must walk clockwise.
            oriented = orient(polygon, sign=-1.0 if settings.outside_profile else 1.0)
            if settings.simplify_tolerance_mm > 0.0:
                oriented = oriented.simplify(settings.simplify_tolerance_mm, preserve_topology=True)
            exterior = _ring_points(oriented.exterior)
            if len(exterior) >= 4:
                loops.append(
                    ClearingLoop(
                        points=exterior,
                        kind="outer",
                        pass_index=0,
                        area_mm2=float(Polygon(exterior).area),
                        length_mm=_loop_length(exterior),
                    )
                )
            for interior in oriented.interiors:
                island = _ring_points(interior)
                if len(island) >= 4:
                    loops.append(
                        ClearingLoop(
                            points=island,
                            kind="island",
                            pass_index=0,
                            area_mm2=float(Polygon(island).area),
                            length_mm=_loop_length(island),
                        )
                    )
    else:
        warnings.append("tool does not fit: the finishing region is empty after the radius/allowance")

    loops = order_loops(loops, start_point=(0.0, 0.0), retract_cost_mm=1.0)

    entry_feature = FeatureAccess(
        kind=settings.feature_kind,
        depth_mm=settings.depth_mm,
        pocket_radius_mm=settings.helix_pocket_radius_mm,
        available_ramp_length_mm=settings.available_ramp_length_mm,
        closed_pocket=settings.closed_pocket,
    )
    entry = decide_entry(tool, material, entry_feature)
    if not entry.allowed:
        warnings.append("entry is blocked; finishing loops are generated for preview/analysis only")
    warnings.extend(entry.warnings)

    exit_feature = FeatureAccess(
        kind=settings.feature_kind,
        depth_mm=settings.depth_mm,
        closed_pocket=settings.closed_pocket,
    )
    exit_decision = decide_exit(tool, material, exit_feature)
    warnings.extend(exit_decision.warnings)

    stepover = settings.stepover_mm if settings.stepover_mm is not None else tool.diameter_mm * 0.1
    if stepover <= 0.0:
        raise ValueError("stepover_mm must be positive")
    radius = tool.corner_radius_for_scallop_mm()
    scallop = _scallop(stepover, radius)
    if settings.scallop_mm is not None:
        if radius is None:
            warnings.append("scallop requested for a tool without a ball/corner radius")
        else:
            requested_stepover = math.sqrt(8.0 * radius * settings.scallop_mm)
            warnings.append(f"scallop {settings.scallop_mm:g} mm corresponds to stepover {requested_stepover:.4f} mm")
            scallop = settings.scallop_mm

    depth_passes = max(1, math.ceil(settings.depth_mm / settings.stepdown_mm))
    total_length = sum(loop.length_mm for loop in loops)
    if not loops:
        warnings.append("no finishing loops were produced")

    return FinishingResult(
        loops=tuple(loops),
        entry=entry,
        exit_decision=exit_decision,
        stepover_mm=stepover,
        scallop_mm=scallop,
        offset_mm=offset_mm,
        depth_passes=depth_passes,
        total_length_mm=total_length,
        warnings=tuple(warnings),
        assumptions=tuple(assumptions),
    )
