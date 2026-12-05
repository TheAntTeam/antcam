"""3D SDF material engine: box, tool subtraction, volume loss."""

from __future__ import annotations

import numpy as np
import pytest

from antcam_rc4.simulation import MotionKind, Move, RevolvedToolProfile, StockBounds
from antcam_rc4.simulation.profiles import body_height_mm
from antcam_rc4.simulation.sdf3d import (
    SdfGrid,
    carve_moves,
    segment_array,
    stamp_array,
    tool_sdf,
    tool_segment_sdf,
)

STOCK = StockBounds(0.0, 0.0, 60.0, 40.0, 10.0, 0.0)


def _volume(grid: SdfGrid) -> float:
    return float((grid.values < 0.0).sum()) * grid.resolution_mm**3


def test_grid_has_outside_and_inside_voxels() -> None:
    g = SdfGrid(STOCK, 2.0)
    assert g.values.min() < 0.0  # inside material
    assert g.values.max() > 0.0  # outside (margin voxels)
    assert abs(_volume(g) - 60.0 * 40.0 * 10.0) < 60.0 * 40.0 * 10.0 * 0.05


def test_carve_removes_material() -> None:
    g = SdfGrid(STOCK, 1.0)
    before = _volume(g)
    tool = RevolvedToolProfile("flat", 6.0)
    moves = [Move(MotionKind.CUT, (10.0, 20.0, 6.0), (50.0, 20.0, 6.0), 800.0)]
    carve_moves(g, moves, tool, step_mm=1.0)
    after = _volume(g)
    removed = before - after
    expected = (40.0 * 6.0 + np.pi * 9.0) * 4.0
    np.testing.assert_allclose(removed, expected, rtol=0.2)


def test_stamp_array_is_vectorized_and_covers_the_moves() -> None:
    moves = [
        Move(MotionKind.CUT, (10.0, 20.0, 6.0), (20.0, 20.0, 6.0), 800.0),
        Move(MotionKind.RAPID, (20.0, 20.0, 6.0), (30.0, 20.0, 6.0), 2000.0),
    ]
    stamps = stamp_array(moves, step_mm=1.0)
    assert stamps.dtype == np.float32
    assert stamps.shape == (11, 3)  # 10 mm move at 1 mm -> 11 stamps; rapids are skipped
    assert np.allclose(stamps[:, 2], 6.0)
    assert stamps[0].tolist() == [10.0, 20.0, 6.0]
    assert stamps[-1].tolist() == [20.0, 20.0, 6.0]


def _zero_level_z(tool, radius_offsets, tip_z: float = 7.0) -> list[float | None]:
    """Find the tool surface z at each radial offset by scanning for the sign change of the SDF.

    Returns ``None`` when the offset is outside the tool footprint (no crossing).
    """
    heights = np.arange(tip_z - 1.0, tip_z + 8.0, 0.002)
    result: list[float | None] = []
    for offset in radius_offsets:
        values = tool_sdf(
            np.full_like(heights, 10.0 + offset),
            np.full_like(heights, 10.0),
            heights,
            tool,
            10.0,
            10.0,
            tip_z,
            10.0,
        )
        crossing = np.nonzero(np.signbit(values[:-1]) != np.signbit(values[1:]))[0]
        result.append(float(heights[crossing[0]]) if crossing.size else None)
    return result


def test_tool_sdf_zero_level_matches_the_profile() -> None:
    """The SDF isosurface must coincide with the tool profile used by the rest of the CAM."""
    cases = [
        (RevolvedToolProfile("flat", 6.0), [0.0, 1.0, 2.5]),
        (RevolvedToolProfile("ball", 6.0), [0.0, 1.0, 2.5]),
        (RevolvedToolProfile("bull", 6.0, corner_radius_mm=1.5), [0.0, 1.0, 2.0, 2.5]),
        (RevolvedToolProfile("vbit", 6.0, v_angle_deg=60.0), [0.0, 1.0, 2.0]),
        (RevolvedToolProfile("drill", 6.0, drill_point_angle_deg=118.0), [0.0, 1.0, 2.0]),
    ]
    for tool, offsets in cases:
        surface = _zero_level_z(tool, offsets)
        for offset, got in zip(offsets, surface, strict=True):
            want = float(tool.bottom_z(7.0, np.array([offset]), np.array([0.0]))[0])
            if not np.isfinite(want):
                continue
            assert got is not None, f"{tool.kind}: no isosurface at r={offset}"
            assert abs(got - want) < 5e-3, f"{tool.kind} r={offset}: {got:.4f} != {want:.4f}"


def test_vbit_cone_stops_at_the_shank_diameter() -> None:
    """A 30° V-bit on a Ø6 shank cannot remove a Ø11 cone 20 mm above the tip.

    The removal volume is the *tool body*: the cone up to where it reaches the shank radius (11,2 mm
    for 30°/Ø6), then the shank cylinder. Before, the cone kept widening without bound and the field
    removed material well outside the shank.
    """
    tool = RevolvedToolProfile("vbit", 6.0, v_angle_deg=30.0)
    height = body_height_mm(tool)
    assert height == pytest.approx(3.0 / np.tan(np.radians(15.0)), rel=1e-9)

    def field(radius: float, dz: float) -> float:
        return float(tool_sdf(np.array([radius]), np.array([0.0]), np.array([dz]), tool, 0.0, 0.0, 0.0, 100.0)[0])

    assert field(2.0, height + 5.0) < 0.0  # inside the shank cylinder
    assert field(3.5, height + 5.0) > 0.0  # outside it: the cone would have been Ø9 there
    assert field(2.0, height - 1.0) < 0.0  # just below the shoulder the cone is Ø5.5, not Ø6
    assert field(3.5, height - 1.0) > 0.0  # ... so 3.5 mm out is still air there
    assert field(3.0, 0.5) > 0.0  # just above the tip the cone is narrow


def test_removal_stops_at_the_end_of_the_flutes() -> None:
    """Above the flutes the tool does not cut any more: that material stays (and the shank hits it)."""
    tool = RevolvedToolProfile("flat", 6.0, flute_length_mm=5.0)
    values = tool_sdf(
        np.array([0.0, 0.0]),
        np.array([0.0, 0.0]),
        np.array([4.0, 6.0]),
        tool,
        0.0,
        0.0,
        0.0,
        100.0,
    )
    assert values[0] < 0.0  # inside the flutes
    assert values[1] > 0.0  # above them: nothing is removed

    # Unknown flute length: the body is not capped above (the old behaviour), so this stays negative.
    unbounded = RevolvedToolProfile("flat", 6.0)
    unbounded_value = float(
        tool_sdf(np.array([0.0]), np.array([0.0]), np.array([6.0]), unbounded, 0.0, 0.0, 0.0, 100.0)[0]
    )
    assert unbounded_value < 0.0


def test_removed_volume_is_unbounded_above_the_tool_body() -> None:
    """A pocket deeper than the tool body must not keep a lid of material above it.

    The removal volume of the ball, bull and drill cutters was the sphere / torus / capped cylinder
    alone, so everything above it survived: for a bull Ø6 r1.5 that is 3 mm above the floor, and for
    a drill Ø6 118° less than 1 mm above the point.
    """
    radius = 3.0
    tools = [
        RevolvedToolProfile("ball", 2 * radius),
        RevolvedToolProfile("bull", 2 * radius, corner_radius_mm=1.5),
        RevolvedToolProfile("drill", 2 * radius, drill_point_angle_deg=118.0),
    ]
    for tool in tools:
        for offset in (0.0, 0.9 * radius):
            x = np.array([offset])
            zero = np.zeros(1)
            above = float(tool_sdf(x, zero, np.array([10.0]), tool, 0.0, 0.0, 0.0, 10.0)[0])
            assert above < 0.0, f"{tool.kind}: material left 10 mm above the tip at r={offset}"
            # Above the profile only the shank bounds the volume: the distance is to its wall.
            assert abs(above + (radius - offset)) < 1e-9, f"{tool.kind} r={offset}: {above:.6f}"
        outside = float(
            tool_sdf(np.array([1.05 * radius]), np.zeros(1), np.array([10.0]), tool, 0.0, 0.0, 0.0, 10.0)[0]
        )
        assert outside > 0.0, f"{tool.kind}: shank wider than the tool radius"


def test_tool_sdf_is_negative_inside_and_positive_outside() -> None:
    tool = RevolvedToolProfile("ball", 6.0)
    inside = float(tool_sdf(np.array([10.0]), np.array([10.0]), np.array([7.5]), tool, 10.0, 10.0, 7.0, 10.0)[0])
    outside = float(tool_sdf(np.array([12.0]), np.array([10.0]), np.array([7.5]), tool, 10.0, 10.0, 7.0, 10.0)[0])
    above = float(tool_sdf(np.array([10.0]), np.array([10.0]), np.array([14.0]), tool, 10.0, 10.0, 7.0, 10.0)[0])
    assert inside < 0.0
    assert outside > 0.0
    # 4 mm above the tip the sphere is over, but the shank (same radius) still removes material there.
    assert above < 0.0


def test_segment_array_splits_moves_and_keeps_the_deepest_tip() -> None:
    moves = [Move(MotionKind.CUT, (10.0, 20.0, 6.0), (13.0, 20.0, 6.0), 800.0)]
    segments = segment_array(moves, chunk_mm=1.0)
    assert segments.shape == (3, 5)
    assert segments[0].tolist() == [10.0, 20.0, 11.0, 20.0, 6.0]
    assert segments[-1, 2] == 13.0
    # Consecutive chunks join exactly: no gap, no overlap of the swept volumes.
    assert segments[0, 2] == segments[1, 0]
    assert segments[1, 2] == segments[2, 0]

    plunge = [Move(MotionKind.PLUNGE, (15.0, 14.0, 10.0), (15.0, 14.0, 4.0), 200.0)]
    deep = segment_array(plunge, chunk_mm=1.0)
    assert deep.shape == (1, 5)
    assert deep[0, 4] == 4.0  # the stamp height is the deepest point


def test_carved_wall_has_no_offset_in_the_field() -> None:
    """The stamp box needs a margin, like the GPU carve.

    Without it the voxels just outside the box keep the untouched stock distance while the ones
    inside are air, and the trilinear blend across that jump reports the wall as material tens of
    millimetres deep (14,75 mm at a shank exactly tangent to the wall it cut).
    """
    stock = StockBounds(0.0, 0.0, 40.0, 40.0, 20.0, 0.0)
    tool = RevolvedToolProfile("flat", 10.0)  # radius 5
    grid = SdfGrid(stock, 0.5)
    carve_moves(grid, [Move(MotionKind.CUT, (10.0, 20.0, 10.0), (30.0, 20.0, 10.0), 800.0)], tool, step_mm=0.5)

    wall = np.array([[20.0, 15.0, 15.0], [20.0, 25.0, 15.0]])  # the two walls of the slot
    assert np.abs(grid.sample(wall)).max() < 1.0
    assert float(grid.sample(np.array([[20.0, 20.0, 15.0]]))[0]) > 1.0  # air in the slot
    assert float(grid.sample(np.array([[20.0, 20.0, 5.0]]))[0]) < -1.0  # material below the floor


def test_swept_segment_leaves_no_scallops() -> None:
    """A translation sweep must give a flat floor along the whole pass, not one ridge per sample.

    With discrete stamps the floor between sample positions sits above the tip; the swept segment
    is exact, so every point on the centreline has its surface exactly at the tip height.
    """
    tool = RevolvedToolProfile("flat", 3.175)
    segments = segment_array(
        [Move(MotionKind.CUT, (10.0, 20.0, 6.0), (20.0, 20.0, 6.0), 800.0)],
        chunk_mm=1.0,
    )
    xs = np.linspace(10.5, 19.5, 37)  # between chunk boundaries, where stamps would scallop
    for x in xs:
        d = float(
            tool_segment_sdf(
                np.array([x]),
                np.array([20.0]),
                np.array([6.0]),
                tool,
                tuple(segments[min(9, int(x - 10.0))]),
                10.0,
            )[0]
        )
        assert abs(d) < 1e-9, f"x={x}: floor is {d:.6f} mm off the tip height"
