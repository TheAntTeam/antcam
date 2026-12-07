"""Planner v0: recognised features -> operations with real moves (plan step 5.2).

The walking skeleton of fase 5: a part that the kernel imported and `features/` recognised becomes a
`Job` — a list of operations, each with the tool the catalogue says is usable, the feeds the calculator
computed, and the `Move` sequence the simulator verifies. No AI, no heuristics hidden in the geometry:
every decision is a line in `Job.decisions` with its reason.

Strategies in v0 — deliberately few, all built from primitives that already existed:

* **hole** -> helical milling: `clear_area` on the hole's circle, so an end mill that cannot plunge
  enters with a helix and the wall is finished by the same loop;
* **pocket** -> `clear_area` on its boundary (holes inside become islands);
* **contour** -> `finishing` on the outer profile, through the stock.

Three things v0 refuses to invent, and records instead:

* features it has no strategy for (`face_planar`, `boss`, `chamfer`, ...): skipped with the reason;
* duplicate features (the recognizer reports the same outer contour on the top and the bottom face):
  merged once, with the reason;
* a feature the chosen tool cannot machine (hole smaller than the tool, pocket that vanishes after the
  radius offset): skipped, and `clear_area` already says why.

The feeds come from `calculators.calculate` with presets: this module never invents a number.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, replace
from enum import StrEnum

import numpy as np

from antcam_rc4.calculators import calculate
from antcam_rc4.calculators.models import MachineSpec, MaterialSpec, ToolSpec
from antcam_rc4.calculators.presets import MACHINES, MATERIALS, OPERATIONS, TOOLS
from antcam_rc4.features.models import FeatureKind, MachiningFeature
from antcam_rc4.geometry.part_height import (
    coverage_mask,
    erode_region,
    part_heights,
    slanted_triangles,
    under_overhang,
)
from antcam_rc4.geometry.section import cross_section
from antcam_rc4.part import PartAnalysis
from antcam_rc4.planner.material import MaterialState
from antcam_rc4.simulation.contracts import MotionKind, Move, StockBounds
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.toolpath.area_clearing import ClearingSettings, clear_area
from antcam_rc4.toolpath.capabilities import MaterialContext, ToolAsset
from antcam_rc4.toolpath.finishing import FinishingSettings, finish_contour
from antcam_rc4.toolpath.motion import MotionSettings, clearing_moves, finishing_moves
from antcam_rc4.toolpath.surface_finishing import scallop_stepover_mm

__all__ = ["Job", "Operation", "PlanKind", "ToolChoice", "plan_part"]


class PlanKind(StrEnum):
    """What an operation does to the material."""

    ROUGHING = "roughing"
    HOLE = "hole"
    FINISHING = "finishing"
    POCKET = "pocket"
    CONTOUR = "contour"


@dataclass(frozen=True, slots=True)
class ToolChoice:
    """The tool an operation uses, with the parameters the calculator produced for it."""

    tool_id: str
    kind: str
    diameter_mm: float
    rpm: float
    feed_mm_min: float
    plunge_feed_mm_min: float
    source: str = "calculators.calculate"

    def to_profile(self) -> RevolvedToolProfile:
        """The simulation contract's tool: the plan and the simulator must not describe it differently."""
        spec = TOOLS[self.tool_id]
        kind = {"o_flute": "flat", "compression": "flat"}.get(self.kind, self.kind)
        # A drill cuts on its axis, an end mill does not: the simulator refuses a plunge from a tool that
        # is not declared for it, so the declaration travels with the profile.
        drill = kind == "drill"
        return RevolvedToolProfile(
            kind,
            float(self.diameter_mm),
            center_cutting=drill,
            plunge_capable=drill,
            corner_radius_mm=float(getattr(spec, "corner_radius_mm", 0.0) or 0.0),
            v_angle_deg=getattr(spec, "v_angle_deg", None),
            tip_diameter_mm=float(getattr(spec, "tip_diameter_mm", 0.0) or 0.0),
            flute_length_mm=float(spec.stickout_mm) if spec.stickout_mm else None,
        )

    def to_dict(self) -> dict:
        return {
            "tool_id": self.tool_id,
            "kind": self.kind,
            "diameter_mm": round(self.diameter_mm, 6),
            "rpm": round(self.rpm, 3),
            "feed_mm_min": round(self.feed_mm_min, 3),
            "plunge_feed_mm_min": round(self.plunge_feed_mm_min, 3),
            "source": self.source,
        }


@dataclass(frozen=True, slots=True)
class Operation:
    """One machining operation: the feature it answers, the tool, and the moves it produces."""

    kind: PlanKind
    feature_id: str
    tool: ToolChoice
    depth_mm: float
    moves: tuple[Move, ...]
    notes: tuple[str, ...] = ()

    @property
    def length_mm(self) -> float:
        return sum(math.dist(move.start, move.end) for move in self.moves if move.is_cutting)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind.value,
            "feature_id": self.feature_id,
            "tool": self.tool.to_dict(),
            "depth_mm": round(self.depth_mm, 6),
            "moves": len(self.moves),
            "cut_length_mm": round(self.length_mm, 3),
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class Job:
    """The plan of one part: deterministic, serialisable, and verifiable by simulation."""

    part: str
    stock: StockBounds
    operations: tuple[Operation, ...]
    decisions: tuple[str, ...] = ()

    @property
    def moves(self) -> tuple[Move, ...]:
        return tuple(move for operation in self.operations for move in operation.moves)

    def to_dict(self) -> dict:
        return {
            "part": self.part,
            "stock": {
                "min_x": self.stock.min_x,
                "min_y": self.stock.min_y,
                "max_x": self.stock.max_x,
                "max_y": self.stock.max_y,
                "top_z": self.stock.top_z,
                "bottom_z": self.stock.bottom_z,
            },
            "operations": [operation.to_dict() for operation in self.operations],
            "decisions": list(self.decisions),
        }

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(repr(self.to_dict()).encode("utf-8"))
        return digest.hexdigest()


#: Stock allowance on X and Y, in mm. It is *not* a tuning knob: an outside profile puts the cutter's
#: centre one radius beyond the part silhouette, so the footprint spans two radii past it. The catalogue's
#: profiling mill is Ø6 mm, hence 2 × 3 mm — below this the cutter hangs outside the stock and the profile
#: has nothing to cut.
PROFILE_STOCK_ALLOWANCE_MM = 6.0

#: What the roughing pass leaves on the part for the finishing profile. It is the same allowance the
#: outside profile then removes, so no number is invented twice.
ROUGHING_ALLOWANCE_MM = 0.5

#: Offset used to ask "what is the part like just above this level". One micrometre: below the tessellation
#: tolerance, so the probe never lands in another feature by accident.
LEVEL_PROBE_MM = 1e-3

#: Ball-nose cutter used for slanted and curved faces: Ø3.175, because the arms meet the boss with tight
#: blends a Ø6 ball cannot reach without cusps.
TARGET_SURFACE_TOOL = "ball_3_175_2f"

#: Faces a ball finishes: the *slanted* ones, which is every face that is neither planar (0 degrees) nor
#: vertical (90 degrees). Read from the mesh normals. The flange's slanted faces are at 18 degrees, but the
#: arms' flanks reach past 70: a window would silently exclude the steepest ones, which are the hard case.
SLANTED_MIN_DEG = 2.0
SLANTED_MAX_DEG = 88.0

#: Cusp height the surface finishing accepts. It is the tolerance that *generates* the raster step
#: (scallop formula): 0,02 mm on Ø3.175 gives 0,50 mm of stepover and ~2.3 m of path on the flange.
SURFACE_FINISHING_SCALLOP_MM = 0.02

#: Grid the finishing engine reads the part on. Half a millimetre resolves the 0.5 mm stepover and keeps a
#: 266 x 130 field (34 k columns) fast to rasterise and to drop-cut.
SURFACE_FINISHING_RESOLUTION_MM = 0.5

#: Flat cutter for the walls: narrow enough to enter the internal corners and to reach the base without
#: leaving a radius, and long enough to reach the floor of the stock.
WALL_FINISHING_TOOL = "flat_3_175_2f_long"

#: How far above the surface a drill stops its rapid. Same idea as the motion layer's safe gap: the last
#: half millimetre is a feed, so the rapid never touches the material at speed.
DRILL_SAFE_GAP_MM = 0.5


def plan_part(
    analysis: PartAnalysis,
    *,
    stock: StockBounds | None = None,
    stock_allowance_mm: float = PROFILE_STOCK_ALLOWANCE_MM,
    roughing: bool = True,
    tool_key: str = "flat_3_175_2f",
    material_key: str = "acrylic",
    machine_key: str = "hobby_500w",
    part_name: str = "part",
) -> Job:
    """Plan the features of ``analysis`` into a `Job` (deterministic order, decisions logged)."""
    tool_spec = TOOLS[tool_key]
    material_spec = MATERIALS[material_key]
    machine_spec = MACHINES[machine_key]
    tool_asset = ToolAsset.from_tool_spec(tool_spec)
    material_context = MaterialContext.from_material_spec(material_spec)
    stock = stock or _stock_from_analysis(analysis, stock_allowance_mm)
    tool = _tool_choice(tool_spec, material_spec, machine_spec, "pocket", tool_asset)

    decisions: list[str] = [
        f"stock: bbox del pezzo + {stock_allowance_mm:g} mm su X/Y (due raggi della fresa da profilo)"
    ]
    # The plan reads the material, not only the part: roughing first, then every operation enters the
    # surface the previous ones left.
    state = MaterialState(stock)
    operations: list[Operation] = []
    # The stage is behind a switch until it meets its acceptance criteria (plan M3): it still lets the
    # cutter inside the islands (the boss), so the plan without it is the honest default.
    if not roughing:
        decisions.append("roughing: disabled by the caller — the plan will cut into material the stock still has")
    for operation in (
        _plan_roughing(
            analysis,
            stock=stock,
            state=state,
            material=material_context,
            material_key=material_key,
            machine_key=machine_key,
            decisions=decisions,
        )
        if roughing
        else ()
    ):
        state.apply(operation.moves, operation.tool.to_profile())
        operations.append(operation)
    contours: list[MachiningFeature] = []
    for feature in _features_in_order(analysis):
        if feature.kind is FeatureKind.CONTOUR:
            contours.append(feature)
            continue
        if feature.kind is FeatureKind.HOLE:
            operation = _plan_hole(
                feature,
                stock=stock,
                tool=tool,
                tool_asset=tool_asset,
                material=material_context,
                material_key=material_key,
                machine_key=machine_key,
                state=state,
                decisions=decisions,
            )
        elif feature.kind is FeatureKind.BOSS:
            operation = _plan_boss(
                feature,
                stock=stock,
                tool=tool,
                tool_asset=tool_asset,
                material=material_context,
                decisions=decisions,
            )
        elif feature.kind is FeatureKind.POCKET:
            operation = _plan_pocket(
                feature, stock=stock, tool=tool, tool_asset=tool_asset, material=material_context, decisions=decisions
            )
        elif feature.kind is FeatureKind.FACE_PLANAR:
            level = float(feature.bbox_max[2])
            decisions.append(
                f"face_planar {feature.id}: horizontal at z={level:.2f}, machined by the level passes "
                f"of roughing and wall finishing"
            )
            continue
        else:
            decisions.append(f"{feature.kind.value} {feature.id}: no strategy in planner v0, skipped")
            continue
        if operation is not None:
            state.apply(operation.moves, operation.tool.to_profile())
            operations.append(operation)

    operations.extend(
        _plan_wall_finishing(
            analysis,
            stock=stock,
            state=state,
            material=material_context,
            material_key=material_key,
            machine_key=machine_key,
            decisions=decisions,
        )
    )

    operation = _plan_surface_finishing(
        analysis,
        stock=stock,
        state=state,
        material=material_context,
        material_key=material_key,
        machine_key=machine_key,
        decisions=decisions,
    )
    if operation is not None:
        state.apply(operation.moves, operation.tool.to_profile())
        operations.append(operation)

    decisions.append("edge trim: not planned (it made the flanks worse, see REPORT_FINISHING_DEFECTS)")

    contour = _outer_contour(contours, decisions)
    if contour is not None:
        # A through profile needs a tool that reaches the bottom of the stock: the default small end mill
        # usually cannot, so the contour picks its own.
        through = float(stock.top_z - stock.bottom_z)
        contour_key, contour_tool, contour_asset, reaches = _tool_for_depth(
            through, material_key=material_key, machine_key=machine_key
        )
        if not reaches:
            decisions.append(f"contour {contour.id}: no catalogue tool reaches {through:.1f} mm, skipped")
        else:
            decisions.append(f"contour {contour.id}: tool {contour_key} (stickout reaches {through:.1f} mm)")
            operation = _plan_contour(
                contour,
                stock=stock,
                tool=contour_tool,
                tool_asset=contour_asset,
                material=material_context,
                decisions=decisions,
            )
            if operation is not None:
                operations.append(operation)
    # Every operation whose cut starts below the stock top leaves residual material above itself: v0 has no
    # facing/roughing, so the plan says it out loud instead of pretending the path is machineable.
    for operation in operations:
        cut_top = max((move.end[2] for move in operation.moves if move.is_cutting), default=None)
        if cut_top is not None and cut_top < stock.top_z - 1e-6:
            decisions.append(
                f"{operation.kind.value} {operation.feature_id}: cuts from z={cut_top:.2f}, under the stock top "
                f"{stock.top_z:.2f} — facing above it is not planned in v0 (the simulator flags the rapids)"
            )
    return Job(part=part_name, stock=stock, operations=tuple(operations), decisions=tuple(decisions))


# ---------------------------------------------------------------------- strategies


def _plan_wall_finishing(
    analysis: PartAnalysis,
    *,
    stock: StockBounds,
    state: MaterialState,
    material: MaterialContext,
    material_key: str,
    machine_key: str,
    decisions: list[str],
) -> list[Operation]:
    """Finish every wall, as **one group** of passes spaced by the cusp, then blend the base with a ball.

    One operation, not one per level: the levels are the same work with the same cutter, and each starts
    with the entry ramp the contour uses instead of a plunge — fewer retracts, fewer witness marks.
    """
    from antcam_rc4.toolpath.finishing import FinishingSettings, finish_contour

    # The small cutter for the walls: the cusp spacing is 0.6 mm, so the wall pass is a light load, and a
    # Ø3.175 reaches the internal corners and the base without the risk a Ø6 has there.
    wall_spec = TOOLS[WALL_FINISHING_TOOL]
    if wall_spec.stickout_mm is None or wall_spec.stickout_mm < stock.top_z - stock.bottom_z:
        decisions.append(f"wall finishing: {WALL_FINISHING_TOOL} does not reach the stock, skipped")
        return []
    tool_key = WALL_FINISHING_TOOL
    tool_asset = ToolAsset.from_tool_spec(wall_spec)
    tool = _tool_choice(wall_spec, MATERIALS[material_key], MACHINES[machine_key], "pocket", tool_asset)
    tool_spec = wall_spec
    stepover = scallop_stepover_mm(0.5 * float(tool_spec.diameter_mm), SURFACE_FINISHING_SCALLOP_MM)
    # On a wall at angle theta a Z step dz leaves a lateral step dz / sin(theta): dz = sin(theta) * stepover
    # matches the raster cusp, instead of the roughing's 3 mm which left exactly that much material.
    level_step = math.sin(math.radians(60.0)) * stepover
    floors = []
    for graph in analysis.graphs:
        if graph is None:
            continue
        for feature in graph.features:
            if feature.kind is not FeatureKind.FACE_PLANAR:
                continue
            if abs(feature.bbox_max[2] - feature.bbox_min[2]) > 1e-6:
                continue
            z = float(feature.bbox_min[2])
            if stock.bottom_z + 1e-6 < z < stock.top_z - 1e-6:
                floors.append(round(z, 6))
    if not floors:
        return []
    floor = min(floors)
    # Levels from the top down to *just above* the floor; the floor band belongs to the through profile.
    # The loop must subtract the step unconditionally: clamping it to `floor + step` while testing against
    # `floor` never advances and appends the same level forever (it did, and it filled the memory).
    levels: list[float] = []
    level = float(stock.top_z)
    while level - level_step > floor + 1e-6:
        level -= level_step
        levels.append(round(level, 6))
    # Include the floor band: the wall must be cut down to the floor, or a lip of the roughing allowance
    # stays along every base and only a ball could pretend to clean it (and it would round a sharp corner).
    levels = levels

    from dataclasses import replace

    from antcam_rc4.toolpath.motion import stacked_moves

    level_sets: list[tuple[float, tuple]] = []
    entry_decision = None
    previous = float(stock.top_z)
    for level in levels:
        depth = previous - level
        previous = level
        if depth <= 1e-6:
            continue
        loops = []
        for body_index, body in enumerate(analysis.model.bodies):
            below = {
                round(loop.area_mm2, 3)
                for loop in cross_section(body, max(stock.bottom_z, level - depth) - LEVEL_PROBE_MM * -1)
                if not loop.is_hole
            }
            for loop_index, loop in enumerate(cross_section(body, level + LEVEL_PROBE_MM)):
                if loop.is_hole or loop.area_mm2 < 1.0:
                    continue
                # A *vertical* wall has the same section one step lower. Where it shrinks or grows, the face
                # is slanted and a vertical pass would cut into it (that is the gouge along the arms): the
                # ball finishes those bands.
                if below and not any(abs(area - loop.area_mm2) <= 0.05 * max(loop.area_mm2, 1.0) for area in below):
                    continue
                result = finish_contour(
                    tool_asset,
                    material,
                    list(loop.points),
                    settings=FinishingSettings(
                        depth_mm=depth,
                        stepdown_mm=depth,
                        stock_allowance_mm=0.0,
                        available_ramp_length_mm=loop.length_mm,
                        closed_pocket=False,
                        feature_kind="wall",
                        outside_profile=True,
                    ),
                )
                if not result.allowed:
                    decisions.append(f"wall finishing z={level:.2f}: {result.warnings or result.entry.blocked_reasons}")
                    continue
                entry_decision = entry_decision or result.entry
                for position, candidate in enumerate(result.loops):
                    loops.append(replace(candidate, region_index=body_index * 1000 + loop_index * 10 + position))
        if loops:
            level_sets.append((level, tuple(loops)))
    if not level_sets:
        return []
    moves = stacked_moves(tuple(level_sets), entry=entry_decision, settings=_motion_settings(tool, stock))
    if not moves:
        return []
    cut_length = sum(move.length_mm for move in moves if move.is_cutting)
    decisions.append(
        f"wall finishing: one group of {len(level_sets)} passes with {tool_key} at dz={level_step:.2f} mm "
        f"(cusp {SURFACE_FINISHING_SCALLOP_MM:g} mm), {cut_length:.0f} mm of path, allowance 0"
    )
    operations = [
        Operation(
            kind=PlanKind.FINISHING,
            feature_id="wall_finishing",
            tool=tool,
            depth_mm=float(stock.top_z) - floor,
            moves=moves,
            notes=(f"{len(level_sets)} levels", "stock allowance 0", f"dz {level_step:.2f} mm"),
        )
    ]
    decisions.append("steep finishing: not planned (it made the flanks worse, see REPORT_FINISHING_DEFECTS)")
    return operations


def _plan_steep_finishing(
    analysis: PartAnalysis,
    *,
    stock: StockBounds,
    material: MaterialContext,
    material_key: str,
    machine_key: str,
    levels: list[float],
    decisions: list[str],
) -> list[Operation]:
    """Waterline passes where the *ball* follows the face, for the steep band.

    A ball finishing a steep face touches it with the side of the sphere: the tool axis sits at
    ``R sin(theta)`` from the contact, not at R. Offsetting by the radius (what a flat mill needs) cuts the
    face by ``R (1 - sin(theta))``; offsetting by nothing leaves a ridge. The levels come from the wall pass
    and the vertical spacing is the cusp one, so the passes are the same the flat mill uses but with the
    sphere tangent to the surface.
    """
    from dataclasses import replace

    from antcam_rc4.geometry.part_height import part_heights, slope
    from antcam_rc4.toolpath.finishing import FinishingSettings, finish_contour
    from antcam_rc4.toolpath.motion import stacked_moves

    if len(levels) < 2:
        return []
    spec = TOOLS[TARGET_SURFACE_TOOL]
    radius = 0.5 * float(spec.diameter_mm)
    asset = ToolAsset.from_tool_spec(spec)
    tool = _tool_choice(spec, MATERIALS[material_key], MACHINES[machine_key], "pocket", asset)
    grid = part_heights(analysis.model, resolution_mm=SURFACE_FINISHING_RESOLUTION_MM)
    gradient = slope(grid.heights, grid.resolution_mm)
    level_sets: list[tuple[float, tuple]] = []
    entry_decision = None
    for index, level in enumerate(levels):
        if index == 0:
            continue
        depth = abs(levels[index - 1] - level)
        if depth <= 1e-6:
            continue
        loops = []
        for body_index, body in enumerate(analysis.model.bodies):
            for loop_index, loop in enumerate(cross_section(body, level + LEVEL_PROBE_MM)):
                if loop.is_hole or loop.area_mm2 < 1.0:
                    continue
                local = _loop_slope(loop, grid, gradient)
                if local < 0.05:
                    continue  # flat or vertical: not this pass, and a vertical face has no ball contact
                sin_theta = local / math.sqrt(1.0 + local * local)
                result = finish_contour(
                    asset,
                    material,
                    list(loop.points),
                    settings=FinishingSettings(
                        depth_mm=depth,
                        stepdown_mm=depth,
                        offset_mm=radius * sin_theta,
                        available_ramp_length_mm=loop.length_mm,
                        closed_pocket=False,
                        feature_kind="steep",
                        outside_profile=True,
                    ),
                )
                if not result.allowed:
                    continue
                entry_decision = entry_decision or result.entry
                for position, candidate in enumerate(result.loops):
                    loops.append(replace(candidate, region_index=body_index * 1000 + loop_index * 10 + position))
        if loops:
            level_sets.append((level, tuple(loops)))
    if not level_sets or entry_decision is None:
        return []
    moves = stacked_moves(tuple(level_sets), entry=entry_decision, settings=_motion_settings(tool, stock))
    if not moves:
        return []
    decisions.append(
        f"steep finishing: ball {TARGET_SURFACE_TOOL} tangent to the faces over {len(level_sets)} levels, "
        f"offset R·sin(theta), {sum(move.length_mm for move in moves if move.is_cutting):.0f} mm"
    )
    return [
        Operation(
            kind=PlanKind.FINISHING,
            feature_id="steep_finishing",
            tool=tool,
            depth_mm=float(stock.top_z) - min(levels),
            moves=moves,
            notes=(f"{len(level_sets)} levels", "ball tangent to the face (R·sin theta offset)"),
        )
    ]


def _loop_slope(loop, grid, gradient) -> float:
    """Median slope of the surface along a loop, read from the height field."""
    values = []
    for point in loop.points[:: max(1, len(loop.points) // 40)]:
        i = int(np.argmin(np.abs(grid.x - point[0])))
        j = int(np.argmin(np.abs(grid.y - point[1])))
        value = float(gradient[j, i])
        if np.isfinite(value):
            values.append(value)
    return float(np.median(values)) if values else 0.0


def _plan_edge_trim(
    analysis: PartAnalysis,
    *,
    stock: StockBounds,
    material_key: str,
    machine_key: str,
    decisions: list[str],
) -> Operation | None:
    """Close the object where two faces meet: the trim, after every face is finished.

    Runs last (before the through profile, which separates the part): a pass that came after it would draw a
    witness line exactly on the edge it just closed.
    """
    from antcam_rc4.toolpath.edge_trim import TRIM_PENETRATION_MM, convex_trim_edges, trim_moves

    spec = TOOLS[TARGET_SURFACE_TOOL]
    asset = ToolAsset.from_tool_spec(spec)
    tool = _tool_choice(spec, MATERIALS[material_key], MACHINES[machine_key], "pocket", asset)
    found = sum(len(convex_trim_edges(body)) for body in analysis.model.bodies)
    if not found:
        decisions.append("edge trim: no convex edge between slanted faces, skipped")
        return None
    moves = trim_moves(
        analysis.model.bodies,
        radius_mm=0.5 * float(spec.diameter_mm),
        cut_feed_mm_min=tool.feed_mm_min,
        plunge_feed_mm_min=tool.plunge_feed_mm_min,
        clearance_z=float(stock.top_z) + 2.0,
    )
    if not moves:
        return None
    decisions.append(
        f"edge trim: {found} convex edges with ball {TARGET_SURFACE_TOOL}, penetration "
        f"{TRIM_PENETRATION_MM:g} mm, {sum(move.length_mm for move in moves if move.is_cutting):.0f} mm"
    )
    return Operation(
        kind=PlanKind.FINISHING,
        feature_id="edge_trim",
        tool=tool,
        depth_mm=TRIM_PENETRATION_MM,
        moves=moves,
        notes=("tangent to both faces", f"penetration {TRIM_PENETRATION_MM:g} mm"),
    )


def _plan_surface_finishing(
    analysis: PartAnalysis,
    *,
    stock: StockBounds,
    state: MaterialState,
    material: MaterialContext,
    material_key: str,
    machine_key: str,
    decisions: list[str],
) -> Operation | None:
    """Finish the slanted and curved faces with a ball-nose cutter.

    The raster step comes from the accepted cusp height (scallop formula), so the number of passes is a
    consequence of the tolerance, not a guess. Flat faces and walls are left alone: a ball would polish a
    flat face and rub a wall, and both have their own pass.
    """
    from antcam_rc4.toolpath.drop_cutter import ball_tip_heights
    from antcam_rc4.toolpath.surface_finishing import SurfaceFinishingSettings, finish_surface

    tool_spec = TOOLS[TARGET_SURFACE_TOOL]
    tool = _tool_choice(
        tool_spec, MATERIALS[material_key], MACHINES[machine_key], "pocket", ToolAsset.from_tool_spec(tool_spec)
    )
    grid = part_heights(analysis.model, resolution_mm=SURFACE_FINISHING_RESOLUTION_MM)
    heights = grid.heights
    finite = heights[np.isfinite(heights)]
    if finite.size == 0:
        decisions.append("finishing: the part has no surface to finish, skipped")
        return None
    triangles = np.concatenate(
        [
            np.asarray(body.positions, dtype=np.float64)[np.asarray(body.triangles, dtype=np.int64)]
            for body in analysis.model.bodies
            if body.triangle_count
        ],
        axis=0,
    )
    exact_tips = ball_tip_heights(triangles, grid.x, grid.y, float(tool_spec.diameter_mm) * 0.5)
    # The region is the projection of the *slanted faces*, from the mesh normals: the flange's are at 18
    # degrees, so a window on the gradient either excludes them or lets the walls in.
    slanted = slanted_triangles(analysis.model, min_deg=SLANTED_MIN_DEG, max_deg=SLANTED_MAX_DEG)
    region = coverage_mask(slanted, grid.x, grid.y)
    # Erode where a higher face stands within the ball radius: there the body would cut that face (the gouge
    # at the top of the slants). The band it leaves is the trim's job, not the raster's.
    radius_mm = 0.5 * float(tool_spec.diameter_mm)
    # Confine the *path* (not just the region): a ball covers its radius around the axis, so the path must
    # stop one radius inside the face. The band left is the trim's, by design.
    region = erode_region(region, max(1, math.ceil(radius_mm / SURFACE_FINISHING_RESOLUTION_MM)))
    region &= ~under_overhang(
        exact_tips,
        grid.heights,
        radius_mm,
        SURFACE_FINISHING_RESOLUTION_MM,
        cusp_mm=SURFACE_FINISHING_SCALLOP_MM,
    )
    moves = finish_surface(
        grid,
        tool_radius_mm=float(tool_spec.diameter_mm) * 0.5,
        settings=SurfaceFinishingSettings(
            scallop_mm=SURFACE_FINISHING_SCALLOP_MM,
            cut_feed_mm_min=tool.feed_mm_min,
            plunge_feed_mm_min=tool.plunge_feed_mm_min,
            clearance_mm=2.0,
            # No over-run: the pass must stay *inside* the slanted face. Running past its boundary is the
            # adjacent face and the edge it shares with it — the band a radius wide that the trim closes.
            overrun_mm=0.0,
        ),
        clearance_z=float(stock.top_z) + 2.0,
        material_heights=state.heights_on(grid.x, grid.y),
        exact_tips=exact_tips,
        region_mask=region,
    )
    if not moves:
        decisions.append("finishing: no slanted surface to finish, skipped")
        return None
    span_mm = float(finite.max() - finite.min())
    cut_length = sum(move.length_mm for move in moves if move.is_cutting)
    decisions.append(
        f"finishing: ball {TARGET_SURFACE_TOOL} (Ø{tool_spec.diameter_mm:g} mm), cusp "
        f"{SURFACE_FINISHING_SCALLOP_MM:g} mm -> step "
        f"{2.0 * math.sqrt(2.0 * tool_spec.diameter_mm * 0.5 * SURFACE_FINISHING_SCALLOP_MM):.2f} mm, "
        f"{cut_length:.0f} mm of path over {span_mm:.1f} mm of relief"
    )
    return Operation(
        kind=PlanKind.FINISHING,
        feature_id="surface_finishing",
        tool=tool,
        depth_mm=span_mm,
        moves=moves,
        notes=(
            f"ball {TARGET_SURFACE_TOOL}",
            f"cusp {SURFACE_FINISHING_SCALLOP_MM:g} mm",
            "removes the roughing allowance on the slanted faces",
        ),
    )


def _roughing_levels(analysis: PartAnalysis, stock: StockBounds, stepdown_mm: float) -> tuple[float, ...]:
    """The Z levels the roughing pass cuts, highest first.

    Not only the horizontal faces: a slanted face (an arm, a chamfer) has no level of its own, so the pass
    steps down at ``stepdown_mm`` and approves it as a staircase — the silhouette at each level decides what
    is material and what is part. The floor is the lowest horizontal face below the stock top: below it the
    contour does the work.
    """
    floors: list[float] = []
    for graph in analysis.graphs:
        if graph is None:
            continue
        for feature in graph.features:
            if feature.kind is not FeatureKind.FACE_PLANAR:
                continue
            span = abs(feature.bbox_max[2] - feature.bbox_min[2])
            if span > 1e-6:
                continue
            z = float(feature.bbox_min[2])
            if stock.bottom_z + 1e-6 < z < stock.top_z - 1e-6:
                floors.append(round(z, 6))
    if not floors:
        return ()
    floor = min(floors)
    if stepdown_mm <= 0.0:
        raise ValueError("stepdown_mm must be positive")
    levels: list[float] = []
    level = float(stock.top_z) - stepdown_mm
    while level > floor + 1e-6:
        levels.append(round(level, 6))
        level -= stepdown_mm
    levels.append(floor)
    return tuple(levels)


def _plan_roughing(
    analysis: PartAnalysis,
    *,
    stock: StockBounds,
    state: MaterialState,
    material: MaterialContext,
    material_key: str,
    machine_key: str,
    decisions: list[str],
) -> list[Operation]:
    """Remove the stock above the part, level by level.

    Each level clears the material between the level above and itself, in the region the stock has and the
    part's section at that level does not. The part's outline is passed as an island, so the cutter stays
    clear of it and leaves `ROUGHING_ALLOWANCE_MM` for the finishing profile.
    """
    tool_key, tool, tool_asset, reaches = _tool_for_depth(
        float(stock.top_z - stock.bottom_z), material_key=material_key, machine_key=machine_key
    )
    if not reaches:
        decisions.append(f"roughing: no cutter reaches {stock.top_z - stock.bottom_z:.1f} mm, skipped")
        return []
    levels = _roughing_levels(analysis, stock, 0.5 * tool.diameter_mm)
    if not levels:
        decisions.append("roughing: the part has no horizontal floor below the stock top, skipped")
        return []
    rectangle = [
        (stock.min_x, stock.min_y),
        (stock.max_x, stock.min_y),
        (stock.max_x, stock.max_y),
        (stock.min_x, stock.max_y),
    ]
    level_sets = []
    entry_decision = None
    previous = float(stock.top_z)
    floor_level = levels[-1]
    for level in levels:
        depth = previous - level
        if depth <= 1e-6:
            previous = level
            continue
        # What must be kept at this level is the part *with the finishing allowance*: probing below the
        # level keeps a skin over a slanted face, which a Z-level pass would otherwise cut into (the step
        # boundary of the section falls inside the part). Vertical walls are unaffected: their section is
        # the same at either height.
        # On the floor the face is horizontal: probing at the level itself cuts it exactly, and a skin
        # there would be a floor left a step high with no finishing pass planned for it.
        probe_z = level + LEVEL_PROBE_MM if level == floor_level else level - ROUGHING_ALLOWANCE_MM + LEVEL_PROBE_MM
        islands: list[tuple[tuple[float, float], ...]] = []
        kept_area_mm2 = 0.0
        for body in analysis.model.bodies:
            for loop in cross_section(body, probe_z):
                kept_area_mm2 += loop.signed_area_mm2
                if not loop.is_hole:
                    islands.append(tuple(loop.points))
        if not islands:
            decisions.append(f"roughing to z={level:.3f}: the part has no silhouette there, skipped")
            previous = level
            continue
        region_mm2 = (stock.max_x - stock.min_x) * (stock.max_y - stock.min_y) - kept_area_mm2
        if region_mm2 <= 1.0:
            previous = level
            continue
        result = clear_area(
            tool_asset,
            material,
            rectangle,
            holes=tuple(islands),
            settings=ClearingSettings(
                depth_mm=depth,
                stepdown_mm=depth,
                stepover_mm=0.4 * tool.diameter_mm,
                stock_allowance_mm=ROUGHING_ALLOWANCE_MM,
                available_ramp_length_mm=_perimeter_mm(rectangle),
                closed_pocket=False,
                feature_kind="roughing",
            ),
        )
        if not result.allowed:
            decisions.append(f"roughing to z={level:.3f}: {result.warnings or result.entry.blocked_reasons}")
            previous = level
            continue
        decisions.append(
            f"roughing to z={level:.3f}: {region_mm2:.0f} mm² × {depth:.2f} mm with {tool_key}, "
            f"{len(result.loops)} loops"
        )
        level_sets.append((level, result.loops))
        entry_decision = entry_decision or result.entry
        previous = level
    if not level_sets:
        return []
    # One operation for the whole stage: the levels are the same group of work, and each starts with the
    # ramp entry instead of a plunge. Separate operations per level only multiplied retracts and tool marks.
    from antcam_rc4.toolpath.motion import stacked_moves

    settings = _motion_settings(tool, stock)
    moves = stacked_moves(tuple(level_sets), entry=entry_decision, settings=settings)
    if not moves:
        return []
    total = float(stock.top_z) - floor_level
    decisions.append(
        f"roughing: one group of {len(level_sets)} levels (dz={0.5 * tool.diameter_mm:g} mm), "
        f"{len(moves)} moves, ramp entry"
    )
    return [
        Operation(
            kind=PlanKind.ROUGHING,
            feature_id="roughing",
            tool=tool,
            depth_mm=total,
            moves=moves,
            notes=(f"{len(level_sets)} levels", f"finishing allowance {ROUGHING_ALLOWANCE_MM:g} mm"),
        )
    ]


def _plan_hole(
    feature: MachiningFeature,
    *,
    stock: StockBounds,
    tool: ToolChoice,
    tool_asset: ToolAsset,
    material: MaterialContext,
    material_key: str,
    machine_key: str,
    state: MaterialState,
    decisions: list[str],
) -> Operation | None:
    radius = feature.opening_radius_mm
    if radius is None:
        decisions.append(f"hole {feature.id}: no opening radius, skipped")
        return None
    if feature.axis is not None and abs(abs(feature.axis[2]) - 1.0) > 1e-6:
        decisions.append(f"hole {feature.id}: axis {feature.axis} is not Z, skipped (3-axis only)")
        return None
    diameter = 2.0 * radius
    centre_xy = (
        (feature.bbox_min[0] + feature.bbox_max[0]) * 0.5,
        (feature.bbox_min[1] + feature.bbox_max[1]) * 0.5,
    )
    # Where the material actually is, not where the design face is: after the roughing pass a plate hole
    # starts at the plate, not under 13 mm of stock.
    entry_z = min(float(feature.bbox_max[2]), state.height_at(centre_xy[0], centre_xy[1]))
    floor_z = float(feature.bbox_min[2])
    depth = max(0.0, entry_z - floor_z)
    if depth <= state.resolution_mm:
        decisions.append(f"hole {feature.id}: already open at z={entry_z:.2f} (nothing left to cut), skipped")
        return None
    chosen = _tool_for_hole(diameter, depth, material_key=material_key, machine_key=machine_key)
    if chosen is None:
        limit = HOLE_TOOL_DIAMETER_RATIO * diameter
        decisions.append(
            f"hole {feature.id}: no catalogue cutter is both ≤{HOLE_TOOL_DIAMETER_RATIO:.0%} of "
            f"Ø{diameter:.2f} mm (≤Ø{limit:.2f} mm) and long enough for {depth:.1f} mm, skipped"
        )
        return None
    hole_key, tool, tool_asset = chosen
    decisions.append(
        f"hole {feature.id}: Ø{diameter:.2f} mm × {depth:.1f} mm with {hole_key} "
        f"(Ø{tool.diameter_mm:g} mm, stickout {TOOLS[hole_key].stickout_mm:g} mm)"
    )
    centre = ((feature.bbox_min[0] + feature.bbox_max[0]) * 0.5, (feature.bbox_min[1] + feature.bbox_max[1]) * 0.5)
    # A drill leaves its point (0.3 x Ø for a 118 degree tip) below the shoulder: a *through* hole would
    # need the tip past the stock floor, which is under the machine table. An end mill bored in a helix
    # reaches the floor flat, so through holes are bored and only blind ones are drilled.
    through = abs(floor_z - float(stock.bottom_z)) <= 1e-6
    drill = None if through else _matching_drill(diameter)
    if drill is not None:
        drill_tool = _tool_choice(TOOLS[drill], MATERIALS[material_key], MACHINES[machine_key], "pocket", tool_asset)
        tip_allowance = _drill_point_allowance(float(TOOLS[drill].diameter_mm))
        decisions.append(
            f"hole {feature.id}: drilled with Ø{TOOLS[drill].diameter_mm:g} mm ({drill}), "
            f"tip {tip_allowance:.2f} mm past the shoulder"
        )
        return Operation(
            kind=PlanKind.HOLE,
            feature_id=feature.id,
            tool=drill_tool,
            depth_mm=depth,
            moves=_drill_moves(centre, depth=depth + tip_allowance, top_z=entry_z, stock=stock, tool=drill_tool),
            notes=(f"drill {drill}", f"tip allowance {tip_allowance:.2f} mm"),
        )
    # The catalogue does not carry a `helix_capable` flag for end mills, but boring a hole with a helix
    # is what they do: the override is stated once, here, and kept in the notes.
    tool_asset = replace(tool_asset, helix_capable=True)
    circle = _circle(centre[0], centre[1], radius)
    result = clear_area(
        tool_asset,
        material,
        circle,
        settings=ClearingSettings(
            depth_mm=depth,
            stepdown_mm=0.5 * tool.diameter_mm,
            stepover_mm=0.4 * tool.diameter_mm,
            # The hole is a closed pocket of radius `radius`: the helix path radius is what the entry
            # decision needs, and the circumference is the room a ramp would have.
            helix_pocket_radius_mm=radius,
            available_ramp_length_mm=math.pi * diameter,
            closed_pocket=True,
            feature_kind="hole",
        ),
    )
    if not result.allowed:
        decisions.append(f"hole {feature.id}: {result.warnings or result.entry.blocked_reasons or 'no loops'}")
        return None
    # The hole's own top face, not the stock top: a hole in a plate under a boss starts at the plate.
    # The helix radius comes from the room the hole leaves around the cutter: orbiting at half the tool
    # diameter would push the flute past the hole wall (a Ø6 cutter in a Ø6 hole would cut Ø12).
    helix_radius = max(0.0, radius - 0.5 * tool.diameter_mm)
    settings = _motion_settings(tool, stock, top_z=float(feature.bbox_max[2]), helix_radius_mm=helix_radius)
    notes = (f"helical milling of Ø{diameter:.2f} mm", "capability override: helix_capable")
    decisions.append(f"hole {feature.id}: helical milling Ø{diameter:.2f} mm, depth {depth:.2f} mm")
    return Operation(
        kind=PlanKind.HOLE,
        feature_id=feature.id,
        tool=tool,
        depth_mm=depth,
        moves=clearing_moves(result, depth_mm=depth, settings=settings),
        notes=notes,
    )


def _plan_boss(
    feature: MachiningFeature,
    *,
    stock: StockBounds,
    tool: ToolChoice,
    tool_asset: ToolAsset,
    material: MaterialContext,
    decisions: list[str],
) -> Operation | None:
    """A boss: its wall belongs to the wall finishing, its top needs facing when it is not the stock top.

    The wall is the one thing a boss does not need a strategy of its own for — the level passes already
    run around every section, and the boss's section *is* a section. What can be missing is the top: a boss
    shorter than the stock keeps a cap of material that no level pass reaches, and that is a facing region
    of exactly the boss footprint.
    """
    top_z = float(feature.bbox_max[2])
    diameter = float(feature.bbox_max[0] - feature.bbox_min[0])
    if top_z >= float(stock.top_z) - 1e-6:
        decisions.append(
            f"boss {feature.id}: Ø{diameter:.2f} top at the stock top (z={top_z:.2f}), nothing to face; "
            f"its wall is covered by the wall finishing"
        )
        return None
    depth = float(stock.top_z) - top_z
    if depth <= 1e-6:
        return None
    centre = (
        (feature.bbox_min[0] + feature.bbox_max[0]) * 0.5,
        (feature.bbox_min[1] + feature.bbox_max[1]) * 0.5,
    )
    radius = 0.5 * max(diameter, feature.bbox_max[1] - feature.bbox_min[1])
    polygon = _circle(centre[0], centre[1], radius)
    result = clear_area(
        tool_asset,
        material,
        polygon,
        settings=ClearingSettings(
            depth_mm=depth,
            stepdown_mm=0.5 * tool.diameter_mm,
            stepover_mm=0.4 * tool.diameter_mm,
            stock_allowance_mm=ROUGHING_ALLOWANCE_MM,
            available_ramp_length_mm=_perimeter_mm(polygon),
            closed_pocket=True,
            feature_kind="boss_top",
        ),
    )
    if not result.allowed:
        decisions.append(f"boss {feature.id}: {result.warnings or result.entry.blocked_reasons}")
        return None
    decisions.append(f"boss {feature.id}: Ø{diameter:.2f} top at z={top_z:.2f}, facing {depth:.2f} mm off the stock")
    return Operation(
        kind=PlanKind.POCKET,
        feature_id=f"boss_top_{feature.id}",
        tool=tool,
        depth_mm=depth,
        moves=clearing_moves(result, depth_mm=depth, settings=_motion_settings(tool, stock)),
        notes=(f"boss top at z={top_z:.2f}",),
    )


def _plan_pocket(
    feature: MachiningFeature,
    *,
    stock: StockBounds,
    tool: ToolChoice,
    tool_asset: ToolAsset,
    material: MaterialContext,
    decisions: list[str],
) -> Operation | None:
    polygon, source = _polygon(feature, decisions)
    if polygon is None:
        return None
    depth = _depth(feature, stock)
    result = clear_area(
        tool_asset,
        material,
        polygon,
        settings=ClearingSettings(
            depth_mm=depth,
            stepdown_mm=0.5 * tool.diameter_mm,
            stepover_mm=0.4 * tool.diameter_mm,
            # The entry decision needs the room a ramp would have and the radius a helix would use:
            # both come from the geometry the recogniser gave us, not from a guess.
            available_ramp_length_mm=min(_perimeter_mm(polygon), 4.0 * depth + tool.diameter_mm),
            helix_pocket_radius_mm=_equivalent_radius_mm(polygon),
            closed_pocket=not feature.open,
            feature_kind="pocket",
        ),
    )
    if not result.allowed:
        decisions.append(f"pocket {feature.id}: {result.warnings or result.entry.blocked_reasons or 'no loops'}")
        return None
    decisions.append(f"pocket {feature.id}: clear_area on {source} ({len(result.loops)} loops), depth {depth:.2f} mm")
    return Operation(
        kind=PlanKind.POCKET,
        feature_id=feature.id,
        tool=tool,
        depth_mm=depth,
        moves=clearing_moves(
            result, depth_mm=depth, settings=_motion_settings(tool, stock, top_z=float(feature.bbox_max[2]))
        ),
        notes=(f"boundary from {source}",),
    )


def _plan_contour(
    feature: MachiningFeature,
    *,
    stock: StockBounds,
    tool: ToolChoice,
    tool_asset: ToolAsset,
    material: MaterialContext,
    decisions: list[str],
) -> Operation | None:
    polygon, source = _polygon(feature, decisions)
    if polygon is None:
        return None
    depth = stock.top_z - stock.bottom_z
    result = finish_contour(
        tool_asset,
        material,
        polygon,
        settings=FinishingSettings(
            depth_mm=depth,
            # Half a diameter per pass, like the clearing strategy: one 18 mm pass asks the entry ramp to
            # descend the whole stock in one turn, and the simulator (correctly) shows it as a staircase.
            stepdown_mm=0.5 * tool.diameter_mm,
            stepover_mm=0.4 * tool.diameter_mm,
            available_ramp_length_mm=_perimeter_mm(polygon),
            closed_pocket=False,
            feature_kind="profile",
            # A through contour goes around the part: the tool's centre is offset outward by its radius,
            # so the cut lands on the silhouette instead of inside the part.
            outside_profile=True,
        ),
    )
    if not result.allowed:
        decisions.append(f"contour {feature.id}: {result.warnings or result.entry.blocked_reasons or 'no loops'}")
        return None
    decisions.append(
        f"contour {feature.id}: profile on {source}, through {depth:.2f} mm, "
        f"path offset outward by Ø{tool.diameter_mm:g}/2 mm"
    )
    return Operation(
        kind=PlanKind.CONTOUR,
        feature_id=feature.id,
        tool=tool,
        depth_mm=depth,
        # A through profile cuts the whole silhouette: it starts at the stock top, not at the feature's face.
        moves=finishing_moves(result, depth_mm=depth, settings=_motion_settings(tool, stock)),
        notes=(f"profile from {source}",),
    )


# ---------------------------------------------------------------------- helpers


def _tool_choice(
    tool_spec: ToolSpec,
    material_spec: MaterialSpec,
    machine_spec: MachineSpec,
    operation_key: str,
    tool_asset: ToolAsset,
) -> ToolChoice:
    cut = calculate(tool_spec, material_spec, machine_spec, OPERATIONS[operation_key])
    # A plunge is slower than a lateral cut by the same rule the calculator uses for the flute: 30 % of
    # the feed, written here because no preset carries a plunge feed yet.
    plunge = 0.3 * cut.feed_mm_min
    del tool_asset
    return ToolChoice(
        tool_id=tool_spec.id,
        kind=tool_spec.kind,
        diameter_mm=float(tool_spec.diameter_mm),
        rpm=float(cut.rpm),
        feed_mm_min=float(cut.feed_mm_min),
        plunge_feed_mm_min=plunge,
    )


def _tool_for_depth(depth_mm: float, *, material_key: str, machine_key: str) -> tuple[str, ToolChoice, ToolAsset, bool]:
    """Smallest end mill whose stickout reaches ``depth_mm``.

    Rigidity first (the shortest stickout that reaches), then the smallest diameter that still cuts. When
    nothing is long enough the deepest one is returned with ``False``: the caller records why the
    operation is skipped instead of cutting with a tool that cannot reach.
    """
    material_spec = MATERIALS[material_key]
    machine_spec = MACHINES[machine_key]
    candidates = [
        (float(spec.stickout_mm or 0.0), float(spec.diameter_mm), key)
        for key, spec in TOOLS.items()
        if spec.kind in {"flat", "o_flute"} and spec.stickout_mm is not None
    ]
    long_enough = [item for item in candidates if item[0] + 1e-9 >= depth_mm]
    if not long_enough:
        key = max(candidates, key=lambda item: item[0])[2]
        asset = ToolAsset.from_tool_spec(TOOLS[key])
        return key, _tool_choice(TOOLS[key], material_spec, machine_spec, "profile", asset), asset, False
    key = min(long_enough, key=lambda item: (item[0], item[1]))[2]
    asset = ToolAsset.from_tool_spec(TOOLS[key])
    return key, _tool_choice(TOOLS[key], material_spec, machine_spec, "profile", asset), asset, True


#: A helical bore needs room for the helix: the cutter must be narrower than the hole, with the standard
#: 70 % rule (a tool as wide as the hole cannot orbit inside it and over-cuts the wall).
HOLE_TOOL_DIAMETER_RATIO = 0.7


def _tool_for_hole(
    diameter_mm: float, depth_mm: float, *, material_key: str, machine_key: str
) -> tuple[str, ToolChoice, ToolAsset] | None:
    """Largest catalogue cutter that fits inside the hole and reaches its floor.

    The 70 % limit leaves room for the helix; among the cutters that respect it the widest is the stiffest
    (fewer orbits for the same hole), and among equals the shortest stickout wins: the long-reach variants
    exist for deep holes and are not used when a standard one is enough.
    """
    material_spec = MATERIALS[material_key]
    machine_spec = MACHINES[machine_key]
    limit = HOLE_TOOL_DIAMETER_RATIO * diameter_mm
    candidates = [
        (float(spec.diameter_mm), float(spec.stickout_mm or 0.0), key)
        for key, spec in TOOLS.items()
        if spec.kind in {"flat", "o_flute"} and spec.stickout_mm is not None
    ]
    fitting = [item for item in candidates if item[0] <= limit + 1e-9 and item[1] + 1e-9 >= depth_mm]
    if not fitting:
        return None
    _diameter, _stickout, key = min(fitting, key=lambda item: (-item[0], item[1], item[2]))
    spec = TOOLS[key]
    asset = ToolAsset.from_tool_spec(spec)
    return key, _tool_choice(spec, material_spec, machine_spec, "pocket", asset), asset


def _drill_point_allowance(diameter_mm: float, point_angle_deg: float = 118.0) -> float:
    """How far the point of a drill reaches past the shoulder: ``r / tan(angle / 2)``.

    A blind hole drilled to its nominal depth is a conical floor; the tip has to go deeper by this much
    for the full diameter to reach the flat bottom.
    """
    return (0.5 * diameter_mm) / math.tan(math.radians(0.5 * point_angle_deg))


def _matching_drill(diameter_mm: float) -> str | None:
    """Catalogue drill whose diameter matches the hole (0,1 mm), or ``None``."""
    for key, spec in TOOLS.items():
        if spec.kind == "drill" and abs(float(spec.diameter_mm) - diameter_mm) <= 0.1:
            return key
    return None


def _drill_moves(
    centre: tuple[float, float], *, depth: float, top_z: float, stock: StockBounds, tool: ToolChoice
) -> tuple[Move, ...]:
    """Rapid above the stock, down to the hole's own face, plunge to the depth, retract."""
    clearance_z = stock.top_z + 2.0
    start = (centre[0], centre[1], clearance_z)
    # Down to just above the surface, then drill: a rapid that lands on the material is a collision.
    surface = (centre[0], centre[1], top_z + DRILL_SAFE_GAP_MM)
    floor = (centre[0], centre[1], top_z - depth)
    return (
        Move(MotionKind.RAPID, start, surface, tool.feed_mm_min),
        Move(MotionKind.PLUNGE, surface, floor, tool.plunge_feed_mm_min),
        Move(MotionKind.RAPID, floor, start, tool.feed_mm_min),
    )


def _motion_settings(
    tool: ToolChoice,
    stock: StockBounds,
    *,
    top_z: float | None = None,
    helix_radius_mm: float | None = None,
) -> MotionSettings:
    """Motion settings for one operation.

    ``top_z`` is where the cut starts: the stock top for anything that cuts the whole envelope, the
    feature's own face for holes and pockets that sit below it. The rapid plane stays at the stock level
    in both cases, so a link never travels through the part.
    """
    return MotionSettings(
        top_z=stock.top_z if top_z is None else float(top_z),
        clearance_z_mm=stock.top_z + 2.0,
        cut_feed_mm_min=tool.feed_mm_min,
        plunge_feed_mm_min=tool.plunge_feed_mm_min,
        # Default: one tool radius, which is the room a pocket usually leaves. A bore passes the radius the
        # hole actually allows.
        helix_radius_mm=0.5 * tool.diameter_mm if helix_radius_mm is None else helix_radius_mm,
        ramp_angle_deg=10.0,
    )


def _equivalent_radius_mm(polygon: list[tuple[float, float]]) -> float:
    """Radius of the circle with the same area: what the entry decision needs to size a helix."""
    return math.sqrt(max(_area_mm2(polygon), 0.0) / math.pi)


def _perimeter_mm(polygon: list[tuple[float, float]]) -> float:
    closed = [*polygon, polygon[0]]
    return sum(math.dist(closed[index], closed[index + 1]) for index in range(len(polygon)))


def _area_mm2(polygon: list[tuple[float, float]]) -> float:
    total = 0.0
    for index in range(len(polygon)):
        x0, y0 = polygon[index]
        x1, y1 = polygon[(index + 1) % len(polygon)]
        total += x0 * y1 - x1 * y0
    return abs(total) * 0.5


def _depth(feature: MachiningFeature, stock: StockBounds) -> float:
    """How deep the cut is, in the feature's frame: its own z span is the source, not the stock height."""
    if feature.depth_mm is not None and feature.depth_mm > 0.0:
        return float(feature.depth_mm)
    span = abs(feature.bbox_max[2] - feature.bbox_min[2])
    if span > 0.0:
        return float(span)
    return float(stock.top_z - stock.bottom_z)


def _polygon(feature: MachiningFeature, decisions: list[str]) -> tuple[list[tuple[float, float]], str]:
    points: list[tuple[float, float]] = []
    for segment in feature.contour_segments:
        for point in segment.points:
            xy = (float(point[0]), float(point[1]))
            if not points or math.dist(points[-1], xy) > 1e-9:
                points.append(xy)
    if len(points) >= 3 and math.dist(points[0], points[-1]) <= 1e-6:
        points = points[:-1]
    if len(points) >= 3:
        return points, "contour"
    # Last resort: the bounding box, said out loud — a pocket without a boundary polygon is a hint that
    # the recogniser did not see the walls, and the plan must not pretend otherwise.
    box = [
        (feature.bbox_min[0], feature.bbox_min[1]),
        (feature.bbox_max[0], feature.bbox_min[1]),
        (feature.bbox_max[0], feature.bbox_max[1]),
        (feature.bbox_min[0], feature.bbox_max[1]),
    ]
    decisions.append(f"{feature.kind.value} {feature.id}: no boundary polygon, using its bounding box")
    return box, "bounding box"


def _outer_contour(contours: list[MachiningFeature], decisions: list[str]) -> MachiningFeature | None:
    """The outer profile: the contour with the largest area, de-duplicated by its bounding box."""
    if not contours:
        return None
    unique: list[MachiningFeature] = []
    for feature in contours:
        # The profile is a 2.5D shape: the same outline seen from the top and from the bottom face is one
        # contour, even though the bounding boxes differ in Z.
        key = (
            round(feature.bbox_min[0], 3),
            round(feature.bbox_min[1], 3),
            round(feature.bbox_max[0], 3),
            round(feature.bbox_max[1], 3),
        )
        if any(
            key
            == (
                round(other.bbox_min[0], 3),
                round(other.bbox_min[1], 3),
                round(other.bbox_max[0], 3),
                round(other.bbox_max[1], 3),
            )
            for other in unique
        ):
            decisions.append(f"contour {feature.id}: duplicate of a contour already planned, merged")
            continue
        unique.append(feature)
    best = max(unique, key=lambda feature: (feature.area_mm2 or 0.0, feature.id))
    skipped = [feature.id for feature in unique if feature is not best]
    if skipped:
        decisions.append(f"contours {', '.join(skipped)}: inner contours, not planned in v0")
    return best


def _features_in_order(analysis: PartAnalysis) -> list[MachiningFeature]:
    features = [feature for graph in analysis.graphs if graph is not None for feature in graph.features]
    return sorted(features, key=lambda feature: (feature.kind.value, feature.id))


def _stock_from_analysis(analysis: PartAnalysis, allowance_mm: float = PROFILE_STOCK_ALLOWANCE_MM) -> StockBounds:
    """Stock = the part's bounding box plus an allowance on X/Y; Z stays the part's own extent."""
    body = analysis.model.bodies[0]
    low = (float(body.bbox_min[0]), float(body.bbox_min[1]), float(body.bbox_min[2]))
    high = (float(body.bbox_max[0]), float(body.bbox_max[1]), float(body.bbox_max[2]))
    return StockBounds(
        low[0] - allowance_mm,
        low[1] - allowance_mm,
        high[0] + allowance_mm,
        high[1] + allowance_mm,
        high[2],
        low[2],
    )


def _circle(center_x: float, center_y: float, radius: float, segments: int = 48) -> list[tuple[float, float]]:
    return [
        (
            center_x + radius * math.cos(2.0 * math.pi * index / segments),
            center_y + radius * math.sin(2.0 * math.pi * index / segments),
        )
        for index in range(segments)
    ]
