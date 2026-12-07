"""Motion layer: toolpath loops -> the simulation's ``Move`` sequence (plan step 5.3).

`toolpath/` stops at 2D loops plus an entry decision: `clear_area` / `finish_contour` say *where* the
tool centre goes at what depth, never how the machine gets there. This module is that link. It turns the
loops into the contract the rest of the product already speaks (`simulation.contracts.Move`), so the
same path can be simulated, verified against the design part and — later — posted as G-code.

What it decides, and why in one place:

* **step-down**: one pass per ``depth_passes`` of the result, the last exactly at the floor, so the
  depth is never undershot by rounding;
* **entry**: the method `clear_area` chose (`plunge`, `ramp`, `helix`, `predrill`), because that choice
  is the *tool capability* decision and re-deciding it here would let the two diverge. A plain plunge is
  emitted only when the decision allows it; otherwise the descent moves in XY as it goes down;
* **links and retracts**: a rapid at the clearance plane between loops, never at cutting depth;
* **feeds**: taken from the caller, which gets them from `calculators` (every number has a source —
  no magic constants in this module).

Geometry is 2.5D: every level is a flat Z, which is what the 2D primitives promise. Multi-level /
3-D compensation is out of scope until `toolpath/` grows it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from antcam_rc4.simulation.contracts import MotionKind, Move
from antcam_rc4.toolpath.area_clearing import ClearingLoop, ClearingResult
from antcam_rc4.toolpath.capabilities import EntryMethod
from antcam_rc4.toolpath.finishing import FinishingResult
from antcam_rc4.toolpath.ordering import order_loops

__all__ = ["MotionSettings", "clearing_moves", "finishing_moves", "level_depths_mm"]


@dataclass(frozen=True, slots=True)
class MotionSettings:
    """Feeds, clearance and entry geometry for one operation.

    The feeds are *inputs*: the planner passes what `calculators` computed for the tool/material pair.
    """

    top_z: float
    cut_feed_mm_min: float
    plunge_feed_mm_min: float
    rapid_feed_mm_min: float = 3000.0
    clearance_mm: float = 2.0
    ramp_angle_deg: float = 2.0
    helix_radius_mm: float | None = None
    helix_pitch_mm: float = 0.5
    safe_gap_mm: float = 0.5
    """Distance above the surface where a rapid stops and the feed takes over. Rapid *to* the cut surface
    would touch the material at speed, which the simulator reports as a collision."""
    clearance_z_mm: float | None = None
    """Absolute rapid plane. When a feature sits lower than the stock top (a hole in the plate under a
    boss) the cut starts at the feature's own surface, but the rapids must stay above the whole stock."""

    def __post_init__(self) -> None:
        if self.cut_feed_mm_min <= 0.0 or self.plunge_feed_mm_min <= 0.0:
            raise ValueError("feeds must be positive (they come from the calculator)")
        if self.clearance_mm < 0.0:
            raise ValueError("clearance_mm must not be negative")
        if self.ramp_angle_deg <= 0.0 or self.ramp_angle_deg >= 90.0:
            raise ValueError("ramp_angle_deg must be in (0, 90)")
        if self.helix_pitch_mm <= 0.0:
            raise ValueError("helix_pitch_mm must be positive")
        if self.safe_gap_mm < 0.0:
            raise ValueError("safe_gap_mm must not be negative")

    @property
    def clearance_z(self) -> float:
        if self.clearance_z_mm is not None:
            return float(self.clearance_z_mm)
        return float(self.top_z) + float(self.clearance_mm)


def level_depths_mm(depth_mm: float, depth_passes: int, top_z: float) -> tuple[float, ...]:
    """Z of every step-down level, from the first cut down to exactly the floor.

    ``depth_passes`` comes from the clearing/finishing result (it already accounts for the radial
    depth of cut), so the levels divide the depth by it instead of re-deriving a stepdown here.
    """
    if depth_mm <= 0.0:
        raise ValueError("depth_mm must be positive")
    passes = max(1, int(depth_passes))
    return tuple(float(top_z) - depth_mm * index / passes for index in range(1, passes + 1))


def clearing_moves(result: ClearingResult, *, depth_mm: float, settings: MotionSettings) -> tuple[Move, ...]:
    """Moves for one clearing operation: every level, every loop, with its entry and links."""
    if not result.allowed:
        raise ValueError(f"the clearing result is not usable: {result.warnings or result.entry.blocked_reasons}")
    return _loops_to_moves(
        result.loops,
        entry=result.entry,
        levels=level_depths_mm(depth_mm, result.depth_passes, settings.top_z),
        settings=settings,
    )


def finishing_moves(result: FinishingResult, *, depth_mm: float, settings: MotionSettings) -> tuple[Move, ...]:
    """Moves for one contour finishing operation (one closed loop per pass at the final depth)."""
    if not result.allowed:
        raise ValueError(f"the finishing result is not usable: {result.warnings or result.entry.blocked_reasons}")
    return _loops_to_moves(
        result.loops,
        entry=result.entry,
        levels=level_depths_mm(depth_mm, result.depth_passes, settings.top_z),
        settings=settings,
    )


def stacked_moves(
    level_sets: tuple[tuple[float, tuple[ClearingLoop, ...]], ...],
    *,
    entry,
    settings: MotionSettings,
) -> tuple[Move, ...]:
    """One operation over several levels, each with *its own* loops (finishing and roughing groups).

    Two things differ from a single level: the loops change with the depth (the section of the part does),
    and the entry is the same ramp or helix as the contour uses, so every level starts cutting on the
    surface instead of dropping into it. Everything is one sequence: one operation, one tool, one group.
    """
    moves: list[Move] = []
    clearance_z = settings.clearance_z
    first = level_sets[0][1] if level_sets else ()
    position: tuple[float, float, float] = (
        (first[0].start[0], first[0].start[1], clearance_z) if first else (0.0, 0.0, clearance_z)
    )
    start_xy = (position[0], position[1])
    # The tool enters the material from the surface *above the cut*: the stock top for the first level,
    # the previous level afterwards.
    from_z = float(settings.top_z)
    for level_z, loops in level_sets:
        if not loops:
            from_z = level_z
            continue
        ordered = order_loops(list(loops), start_point=start_xy)
        previous_key = _link_key(ordered[0]) if ordered else None
        for loop_index, loop in enumerate(ordered):
            start = (float(loop.start[0]), float(loop.start[1]))
            # Linking in the cut is only safe inside one connected region *and* never onto an island loop:
            # the two loops around an island are separated by the island itself, and a straight link between
            # them cuts across it (it took the top off the boss).
            key = _link_key(loop)
            same_region = key == previous_key
            previous_key = key
            if loop_index == 0 or not same_region:
                # Rapid policy between *levels*: straight up, across at the clearance plane, then straight
                # down to the surface above the cut, and feed the last gap (a rapid that lands on the cut
                # surface touches material at speed).
                position = _rapid(moves, position, (position[0], position[1], clearance_z), settings)
                position = _rapid(moves, position, (start[0], start[1], clearance_z), settings)
                position = _rapid(moves, position, (start[0], start[1], from_z + settings.safe_gap_mm), settings)
                position = _cut(moves, position, (start[0], start[1], from_z), settings.plunge_feed_mm_min)
            else:
                # Same level, next loop: stay down and link in the cut. Retracting here would drop the
                # rapid back through material that this very pass has not removed yet.
                position = _cut(moves, position, (start[0], start[1], level_z), settings.cut_feed_mm_min)
            position = _enter_and_cut(moves, position, loop, level_z, entry, settings)
            start_xy = start
        from_z = level_z
    if position[2] < clearance_z:
        position = _rapid(moves, position, (position[0], position[1], clearance_z), settings)
    return tuple(moves)


def _loops_to_moves(
    loops: tuple[ClearingLoop, ...],
    *,
    entry,
    levels: tuple[float, ...],
    settings: MotionSettings,
) -> tuple[Move, ...]:
    """The same loops at every level (one clearing result, several step-downs)."""
    return stacked_moves(tuple((level, loops) for level in levels), entry=entry, settings=settings)


def _link_key(loop: ClearingLoop) -> tuple[int, str]:
    """Loops that may be linked in the cut share this key; an island loop never links."""
    return (loop.region_index, loop.kind)


def _rapid(
    moves: list[Move], start: tuple[float, float, float], end: tuple[float, float, float], settings: MotionSettings
):
    if math.dist(start, end) <= 1e-9:
        return start
    moves.append(Move(MotionKind.RAPID, start, end, settings.rapid_feed_mm_min))
    return end


def _cut(moves: list[Move], start, end, feed: float):
    if math.dist(start, end) <= 1e-9:
        return start
    moves.append(Move(MotionKind.CUT, start, end, feed))
    return end


def _helix(
    moves: list[Move],
    start,
    level_z: float,
    radius: float,
    settings: MotionSettings,
    *,
    centre: tuple[float, float] | None = None,
):
    """Helical descent tangent to ``start``, orbiting a centre that lies *inside* the pocket.

    ``centre`` is the point the cutter orbits (the hole's axis for a bore): the first orbit touches the
    loop at ``start`` and every later point stays inside it, so the tool never leaves the pocket it is
    entering. Omitting it keeps the old behaviour of orbiting around ``start`` itself.
    """
    drop = start[2] - level_z
    turns = max(1.0, drop / settings.helix_pitch_mm)
    segments = max(8, int(round(12.0 * turns)))
    cx, cy = (start[0], start[1]) if centre is None else centre
    start_angle = math.atan2(start[1] - cy, start[0] - cx) if centre is not None else 0.0
    position = (start[0], start[1], start[2])
    for index in range(1, segments + 1):
        angle = start_angle + 2.0 * math.pi * turns * index / segments
        target = (
            cx + radius * math.cos(angle),
            cy + radius * math.sin(angle),
            start[2] - drop * index / segments,
        )
        position = _cut(moves, position, target, settings.plunge_feed_mm_min)
    # Close the last turn at the final depth so the loop starts from a clean circle.
    return position


def _enter_and_cut(moves: list[Move], start, loop: ClearingLoop, level_z: float, entry, settings: MotionSettings):
    """Enter the cut at ``level_z`` and walk the loop, with the entry method the toolpath chose.

    A ramp goes *along the contour*: descending in a straight line from the loop start would leave the
    pocket (it needs ``drop / tan(angle)`` millimetres, tens of them for a 1 mm step-down at 2 degrees).
    """
    method = entry.selected if entry is not None else EntryMethod.PLUNGE
    if method is None:
        raise ValueError("the entry decision has no selected method")
    if method in {EntryMethod.PLUNGE, EntryMethod.PREDRILL}:
        # `predrill` means the hole is already there: the plunge is into air.
        moves.append(Move(MotionKind.PLUNGE, start, (start[0], start[1], level_z), settings.plunge_feed_mm_min))
        position = (start[0], start[1], level_z)
        return _walk_loop(moves, position, loop, level_z, settings, skip_length=0.0)
    if method is EntryMethod.LATERAL:
        moves.append(Move(MotionKind.CUT, start, (start[0], start[1], level_z), settings.plunge_feed_mm_min))
        return _walk_loop(moves, (start[0], start[1], level_z), loop, level_z, settings, skip_length=0.0)
    if method is EntryMethod.HELIX:
        if float(settings.helix_radius_mm or 0.0) <= 0.0:
            raise ValueError("a helix entry needs settings.helix_radius_mm")
        position = _helix_entry(moves, start, loop, level_z, settings)
        radius = settings.helix_radius_mm or 0.0
        return _walk_loop(
            moves,
            position,
            loop,
            level_z,
            settings,
            skip_length=0.0,
            overlap_length=2.0 * math.pi * min(radius, _room_for_orbit(loop, start)),
        )
    if method is EntryMethod.RAMP:
        drop = start[2] - level_z
        ramp_length = drop / math.tan(math.radians(settings.ramp_angle_deg))
        loop_length = float(loop.length_mm)
        if ramp_length > loop_length:
            # The entry decision sizes the ramp on the depth and on the *outer* loop; a small inner loop
            # cannot hold it. A helix descends in place, so it is the fallback instead of a dead end.
            position = _helix_entry(moves, start, loop, level_z, settings)
            radius = _room_for_orbit(loop, start)
            return _walk_loop(
                moves,
                position,
                loop,
                level_z,
                settings,
                skip_length=0.0,
                overlap_length=2.0 * math.pi * radius if radius > 0.0 else 0.0,
            )
        return _walk_loop(
            moves,
            start,
            loop,
            level_z,
            settings,
            skip_length=0.0,
            ramp_from_z=start[2],
            ramp_length=ramp_length,
            overlap_length=ramp_length,
        )
    raise ValueError(f"unsupported entry method {method!r}")


def _room_for_orbit(loop: ClearingLoop, start) -> float:
    """Orbit radius the loop can hold: half the distance from its start to its centre."""
    cx, cy = _loop_centre(loop)
    distance = math.hypot(cx - start[0], cy - start[1])
    return 0.0 if distance <= 1e-9 else min(float(0.5 * distance), 1e6)


def _helix_entry(moves: list[Move], start, loop: ClearingLoop, level_z: float, settings: MotionSettings):
    """Enter with an orbit tangent to the loop, or straight down when there is no room to orbit."""
    radius = float(settings.helix_radius_mm or 0.0)
    cx, cy = _loop_centre(loop)
    dx, dy = cx - start[0], cy - start[1]
    distance = math.hypot(dx, dy)
    radius = 0.0 if distance <= 1e-9 else min(radius, 0.5 * distance)
    if radius <= 1e-9:
        moves.append(Move(MotionKind.PLUNGE, start, (start[0], start[1], level_z), settings.plunge_feed_mm_min))
        return (start[0], start[1], level_z)
    centre = (start[0] + radius * dx / distance, start[1] + radius * dy / distance)
    return _helix(moves, start, level_z, radius, settings, centre=centre)


def _loop_centre(loop: ClearingLoop) -> tuple[float, float]:
    """A point inside the loop: its centroid, which is exact for a bore and inside for an offset loop."""
    points = loop.points
    return (
        sum(float(point[0]) for point in points) / len(points),
        sum(float(point[1]) for point in points) / len(points),
    )


def _walk_loop(
    moves: list[Move],
    start,
    loop: ClearingLoop,
    level_z: float,
    settings: MotionSettings,
    *,
    skip_length: float,
    ramp_from_z: float | None = None,
    ramp_length: float = 0.0,
    overlap_length: float = 0.0,
):
    """Walk the closed loop from ``start``; with ``ramp_from_z`` descend over the first millimetres."""
    points = [(float(point[0]), float(point[1])) for point in loop.points]
    first = points[0]
    path = points + [first]  # closed
    position = start
    travelled = 0.0
    for target_xy in path:
        distance = math.dist(position[:2], target_xy)
        if travelled + distance <= skip_length:
            position = (target_xy[0], target_xy[1], position[2])
            travelled += distance
            continue
        if ramp_from_z is not None and travelled < ramp_length:
            # Split the segment where the ramp ends, so the descent is one clean move.
            remaining = ramp_length - travelled
            if distance > remaining > 1e-9:
                ratio = remaining / distance
                mid = (
                    position[0] + (target_xy[0] - position[0]) * ratio,
                    position[1] + (target_xy[1] - position[1]) * ratio,
                )
                position = _cut(moves, position, (mid[0], mid[1], level_z), settings.plunge_feed_mm_min)
                moved = math.dist(position[:2], target_xy)
                position = _cut(moves, position, (target_xy[0], target_xy[1], level_z), settings.cut_feed_mm_min)
                travelled += moved + remaining
                continue
            z = ramp_from_z + (level_z - ramp_from_z) * (travelled + distance) / max(ramp_length, 1e-9)
            position = _cut(moves, position, (target_xy[0], target_xy[1], z), settings.plunge_feed_mm_min)
            travelled += distance
            continue
        position = _cut(moves, position, (target_xy[0], target_xy[1], level_z), settings.cut_feed_mm_min)
        travelled += distance
    # Entry overlap: the entry covered only part of the loop at intermediate depths (a ramp descends, a
    # helix orbits), so the stretch it entered through is walked again at the level. A bore closes here.
    if overlap_length > 1e-9:
        # The entry reaches the level only at the end of the ramp, so the strip it descended over was cut
        # at intermediate depths. Walk that stretch again at the level: without it a skin of material is
        # left exactly where the ramp went in.
        remaining = overlap_length
        position = (position[0], position[1], level_z)
        for target_xy in path:
            if remaining <= 1e-9:
                break
            distance = math.dist(position[:2], target_xy)
            if distance >= remaining:
                ratio = remaining / distance
                mid = (
                    position[0] + (target_xy[0] - position[0]) * ratio,
                    position[1] + (target_xy[1] - position[1]) * ratio,
                )
                position = _cut(moves, position, (mid[0], mid[1], level_z), settings.cut_feed_mm_min)
                break
            position = _cut(moves, position, (target_xy[0], target_xy[1], level_z), settings.cut_feed_mm_min)
            remaining -= distance
    return position
