"""Motion layer: loops -> the simulation's `Move` sequence, end to end (plan step 5.3).

The point of the layer is that the 2D toolpath becomes something the rest of the product can *run*: the
same tuple of moves goes to the simulator, which reports the volume removed, the rest material, the
collisions and — with the verification backend — the gouge against the design part.
"""

from __future__ import annotations

import math

import pytest

from antcam_rc4.calculators.presets import MATERIALS, TOOLS
from antcam_rc4.simulation import MotionKind, StockBounds, simulate
from antcam_rc4.simulation.backends.heightfield import HeightfieldBackend, HeightfieldSettings
from antcam_rc4.simulation.demo import demo_session
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.toolpath.area_clearing import ClearingSettings, clear_area
from antcam_rc4.toolpath.capabilities import EntryMethod, MaterialContext, ToolAsset
from antcam_rc4.toolpath.motion import (
    MotionSettings,
    clearing_moves,
    finishing_moves,
    level_depths_mm,
)

STOCK = StockBounds(0.0, 0.0, 40.0, 30.0, 10.0, 0.0)
TOOL = ToolAsset.from_tool_spec(TOOLS["o_flute_3_175"])
MATERIAL = MaterialContext.from_material_spec(MATERIALS["acrylic"])


def _square(width: float, height: float, offset: float = 5.0) -> list[tuple[float, float]]:
    return [
        (offset, offset),
        (offset + width, offset),
        (offset + width, offset + height),
        (offset, offset + height),
    ]


def _clearing(depth: float = 3.0, *, stepdown: float = 1.0, tool: ToolAsset = TOOL):
    return clear_area(
        tool,
        MATERIAL,
        _square(20.0, 12.0),
        settings=ClearingSettings(
            depth_mm=depth,
            stepdown_mm=stepdown,
            stepover_mm=1.0,
            available_ramp_length_mm=20.0,
        ),
    )


def _settings(**overrides) -> MotionSettings:
    # Helix entry: at 2 degrees a 1 mm step-down needs ~29 mm of ramp, more than the inner loops.
    base = {
        "top_z": STOCK.top_z,
        "cut_feed_mm_min": 800.0,
        "plunge_feed_mm_min": 200.0,
        "helix_radius_mm": 2.0,
        "ramp_angle_deg": 10.0,
    }
    base.update(overrides)
    return MotionSettings(**base)


def test_levels_end_exactly_on_the_floor() -> None:
    """Rounding must not leave a skin: the last level is the requested depth, not `depth - eps`."""
    levels = level_depths_mm(3.0, 3, 10.0)
    assert levels == (9.0, 8.0, 7.0)
    assert levels[-1] == pytest.approx(10.0 - 3.0)
    assert level_depths_mm(3.0, 1, 10.0) == (7.0,)


def test_clearing_moves_stay_inside_the_stock_and_rapid_above_it() -> None:
    result = _clearing()
    moves = clearing_moves(result, depth_mm=3.0, settings=_settings())
    assert moves
    for move in moves:
        for point in (move.start, move.end):
            assert 0.0 <= point[0] <= STOCK.max_x + 1e-6
            assert 0.0 <= point[1] <= STOCK.max_y + 1e-6
            assert point[2] >= STOCK.bottom_z - 1e-6
        if move.kind is MotionKind.RAPID:
            # Rapide policy: horizontally only at the clearance plane; below it only vertically, and
            # only to the stock top or to a level already cut (never into material).
            horizontal = math.dist(move.start[:2], move.end[:2]) > 1e-9
            if horizontal:
                assert move.start[2] >= STOCK.top_z and move.end[2] >= STOCK.top_z, "horizontal rapid below the top"
            else:
                assert min(move.start[2], move.end[2]) >= STOCK.bottom_z
                levels = level_depths_mm(3.0, 3, 10.0)
                # A vertical rapid stops one safe gap *above* the surface it is about to cut: the feed
                # covers the last half millimetre, so the rapid never lands on material at speed.
                gap = _settings().safe_gap_mm
                assert move.end[2] >= STOCK.top_z or any(abs(move.end[2] - (level + gap)) < 1e-6 for level in levels)
        assert move.feed_mm_min > 0.0


def test_every_level_is_cut_with_every_loop() -> None:
    result = _clearing(depth=3.0, stepdown=1.0)
    moves = clearing_moves(result, depth_mm=3.0, settings=_settings())
    cut_depths = sorted({round(move.end[2], 6) for move in moves if move.kind is MotionKind.CUT})
    gap = _settings().safe_gap_mm
    # Every level is cut (floor included); the only other cut depths are the safe-gap feeds above them and
    # the entry from the stock top (10.0), where the tool starts cutting at the surface.
    assert {7.0, 8.0, 9.0} <= set(cut_depths), "one pass per step-down, floor included"
    assert set(cut_depths) <= {10.0, 7.0, 8.0, 9.0, 7.0 + gap, 8.0 + gap, 9.0 + gap}
    # Each level closes as many loops as the clearing found.
    for level in (7.0, 8.0, 9.0):
        loops_at_level = [
            move
            for move in moves
            if move.kind is MotionKind.CUT and abs(move.end[2] - level) < 1e-9 and abs(move.start[2] - level) < 1e-9
        ]
        assert len(loops_at_level) >= len(result.loops)


def test_entry_respects_the_tool_capability() -> None:
    """Without a centre-cutting tool the descent must move in XY (ramp or helix), never a plain plunge."""
    result = _clearing()
    assert result.entry.selected is not None
    moves = clearing_moves(result, depth_mm=3.0, settings=_settings())
    descents = [move for move in moves if move.kind is MotionKind.PLUNGE]
    if result.entry.selected is EntryMethod.PLUNGE:
        assert descents, "a plunge-capable tool plunges"
    else:
        assert not descents, f"{result.entry.selected} must not emit a plain plunge"


def test_a_ramp_that_cannot_fit_falls_back_to_a_helix() -> None:
    """A 2 degree ramp cannot fit the inner loops: the layer descends in an orbit instead of cutting air.

    It used to raise, which turned every region with one short loop into an unpinnable plan (roughing
    regions are full of them).
    """
    result = _clearing()
    moves = clearing_moves(result, depth_mm=3.0, settings=_settings(ramp_angle_deg=2.0))
    descents = [move for move in moves if move.kind is MotionKind.CUT and move.end[2] < move.start[2] - 1e-9]
    assert len(descents) >= 4, "the descent is spread over the orbit, not a single plunge"
    deep_plunges = [move for move in moves if move.kind is MotionKind.PLUNGE and abs(move.start[2] - move.end[2]) > 0.5]
    assert not deep_plunges, "no straight plunge into the material"


def test_moves_are_deterministic() -> None:
    first = clearing_moves(_clearing(), depth_mm=3.0, settings=_settings())
    second = clearing_moves(_clearing(), depth_mm=3.0, settings=_settings())
    assert first == second


def test_the_path_machines_the_pocket_it_was_generated_for() -> None:
    """The closing of the loop: the moves are simulable, and the material really goes away."""
    result = _clearing(depth=3.0)
    moves = clearing_moves(result, depth_mm=3.0, settings=_settings())
    backend = HeightfieldBackend(STOCK, HeightfieldSettings(resolution_mm=0.5))
    outcome = simulate(backend, moves, demo_session(demo_key="pocket")[3])
    assert outcome.removal.removed_volume_mm3 > 0.0
    assert not outcome.collisions, [issue.message for issue in outcome.collisions]
    # The material removed is the *pocket* (20x12) times the depth, not the tool-centre area the loops
    # cover: `cleared_area_mm2` is the eroded region the loops travel in.
    expected = 20.0 * 12.0 * 3.0
    assert outcome.removal.removed_volume_mm3 == pytest.approx(expected, rel=0.1)
    assert outcome.cut_length_mm > 0.0
    assert math.isfinite(outcome.removal.removed_volume_mm3)


def test_a_ramped_profile_leaves_no_skin_on_its_footprint() -> None:
    """The ramp reaches the level only at its end, so the strip it descended over must be cut again.

    Without that second pass the profile leaves a skin of material along the entry stretch: this is the
    leftover a real perimeter showed, and the check is the simulator's own field, inside the cutter's
    footprint, against the floor.
    """
    import numpy as np
    from scipy.spatial import KDTree

    from antcam_rc4.toolpath.finishing import FinishingSettings, finish_contour

    result = finish_contour(
        TOOL,
        MATERIAL,
        _square(20.0, 12.0),
        settings=FinishingSettings(
            depth_mm=STOCK.top_z - STOCK.bottom_z,
            stepdown_mm=2.5,
            stepover_mm=1.0,
            # The entry decision sizes the ramp on the whole depth, so the room it is given must cover it;
            # the motion then descends one step-down at a time.
            available_ramp_length_mm=80.0,
            closed_pocket=False,
            feature_kind="profile",
            outside_profile=True,
        ),
    )
    settings = _settings(ramp_angle_deg=10.0)
    assert result.entry.selected is EntryMethod.RAMP, "this profile enters with a ramp"
    moves = finishing_moves(result, depth_mm=STOCK.top_z - STOCK.bottom_z, settings=settings)
    backend = HeightfieldBackend(STOCK, HeightfieldSettings(resolution_mm=0.25))
    simulate(backend, moves, RevolvedToolProfile("flat", TOOL.diameter_mm), collect_engagement=False)

    samples = []
    for move in moves:
        if move.kind is not MotionKind.CUT:
            continue
        steps = max(2, int(math.dist(move.start, move.end) / 0.2) + 1)
        for ratio in np.linspace(0.0, 1.0, steps):
            samples.append(
                (
                    move.start[0] + ratio * (move.end[0] - move.start[0]),
                    move.start[1] + ratio * (move.end[1] - move.start[1]),
                )
            )
    tree = KDTree(np.asarray(samples))
    grid_x, grid_y = np.meshgrid(backend._x, backend._y)  # noqa: SLF001 - the field is the oracle
    distance, _ = tree.query(np.column_stack((grid_x.ravel(), grid_y.ravel())))
    inside = (distance <= TOOL.radius_mm - 0.2).reshape(grid_x.shape)
    residual = inside & (backend._z > 0.3)  # noqa: SLF001
    assert int(residual.sum()) == 0, f"{int(residual.sum())} cells keep material inside the footprint"
