"""Shank and holder collision checks (plan step C1).

Two pockets at 20 mm depth in a 30 mm tall block, both machined with a Ø6 flat cutter:

- *tight*: the raster reaches the walls, so the wall is 3 mm from the tool axis (one tool radius) —
  any assembly wider than the cutter hits it, as it does in reality;
- *wide*: the pocket is roughed out wider and the checked path stays 12 mm from the walls, the
  routine case of a finishing path inside a pocket, where nothing must be reported.

The carved field is a max-CSG lower bound and its zero level is accurate to about half a voxel, so
the cases that must stay clean use a one-voxel margin (0,5 mm at 0,5 mm resolution).
"""

from __future__ import annotations

import numpy as np
import pytest

from antcam_rc4.simulation import MotionKind, Move, RevolvedToolProfile, StockBounds
from antcam_rc4.simulation.contracts import CollisionKind
from antcam_rc4.simulation.holder import HolderProfile, check_assembly
from antcam_rc4.simulation.sdf3d import SdfGrid, box_sdf, carve_moves, material_distance_sampler

STOCK = StockBounds(0.0, 0.0, 60.0, 60.0, 30.0, 0.0)
RESOLUTION = 0.5
TOOL = RevolvedToolProfile("flat", 6.0)
# Ø6 cutter, 3 mm stepover: walls at x = 3 / 57 and y = 3 / 57 for the wide pocket, and 3 mm away
# from every path point for the tight one.
TIGHT = [Move(MotionKind.CUT, (6.0, y, 10.0), (54.0, y, 10.0), 800.0) for y in np.arange(6.0, 54.1, 3.0).tolist()]
WIDE_ROUGHING = [
    Move(MotionKind.CUT, (9.0, y, 10.0), (51.0, y, 10.0), 800.0) for y in np.arange(9.0, 51.1, 3.0).tolist()
]
INNER = [Move(MotionKind.CUT, (18.0, y, 10.0), (42.0, y, 10.0), 800.0) for y in (18.0, 24.0, 30.0, 36.0, 42.0)]
# 12 mm from the walls: the wide pocket is 6..54 in x and y, i.e. 12 mm from x = 18 and x = 42.
SHANK = dict(flute_length_mm=8.0, stickout_mm=12.0, shank_diameter_mm=6.0)
#: Necked cutter: Ø6 flutes on a Ø3 shank, flutes 8 mm long.
NECKED = RevolvedToolProfile("flat", 6.0, flute_length_mm=8.0, shank_diameter_mm=3.0)


def _grid(moves: list[Move]) -> SdfGrid:
    grid = SdfGrid(STOCK, RESOLUTION)
    carve_moves(grid, moves, TOOL, step_mm=RESOLUTION)
    return grid


def test_holder_hits_the_wall_of_a_deep_pocket() -> None:
    check = check_assembly(
        TIGHT, HolderProfile(holder_diameter_mm=32.0, **SHANK), _grid(TIGHT).sample, top_z=STOCK.top_z
    )

    assert not check.collision_free
    worst = check.worst
    assert worst is not None
    assert worst.kind is CollisionKind.HOLDER_THROUGH_MATERIAL
    assert worst.height_mm >= 12.0
    # 16 mm of holder radius against a wall 3 mm from the path. The depth is an *upper* bound: the
    # field under-reports how far the material surface is, never the sign.
    assert 0.0 < worst.depth_mm <= 16.0
    assert 0 <= worst.move_index < len(TIGHT)
    issue = check.to_issues()[0]
    assert issue.kind is CollisionKind.HOLDER_THROUGH_MATERIAL
    assert "holder runs" in issue.message


def test_holder_inside_a_wide_pocket_is_collision_free() -> None:
    """12 mm from the walls, a Ø20 holder (radius 10) must pass: no false positive."""
    grid = _grid(WIDE_ROUGHING)
    holder = HolderProfile(holder_diameter_mm=20.0, **SHANK)
    check = check_assembly(INNER, holder, grid.sample, top_z=STOCK.top_z, margin_mm=RESOLUTION)

    assert check.collision_free, check.collisions
    assert check.samples > 0


def test_wide_holder_hits_the_wall_of_the_wide_pocket() -> None:
    grid = _grid(WIDE_ROUGHING)
    holder = HolderProfile(holder_diameter_mm=32.0, **SHANK)  # radius 16 > 12 mm of clearance
    check = check_assembly(INNER, holder, grid.sample, top_z=STOCK.top_z)

    assert not check.collision_free
    assert {collision.kind for collision in check.collisions} == {CollisionKind.HOLDER_THROUGH_MATERIAL}


def test_shank_no_wider_than_the_cutter_clears_the_walls_it_cut() -> None:
    grid = _grid(TIGHT)
    holder = HolderProfile(flute_length_mm=8.0, stickout_mm=25.0, shank_diameter_mm=5.6, holder_diameter_mm=40.0)
    check = check_assembly(TIGHT, holder, grid.sample, top_z=STOCK.top_z, margin_mm=RESOLUTION)

    assert check.collision_free, check.collisions


def test_wider_shank_hits_the_pocket_wall() -> None:
    grid = _grid(TIGHT)
    holder = HolderProfile(flute_length_mm=8.0, stickout_mm=25.0, shank_diameter_mm=10.0, holder_diameter_mm=40.0)
    check = check_assembly(TIGHT, holder, grid.sample, top_z=STOCK.top_z)

    assert not check.collision_free
    assert {collision.kind for collision in check.collisions} == {CollisionKind.SHANK_THROUGH_MATERIAL}
    assert all(collision.height_mm < 25.0 for collision in check.collisions)


def test_holder_above_the_stock_is_not_a_collision() -> None:
    """Material above the stock top does not exist: the holder is there, and it is fine."""
    grid = _grid(TIGHT)
    holder = HolderProfile(flute_length_mm=8.0, stickout_mm=35.0, shank_diameter_mm=5.6, holder_diameter_mm=40.0)
    check = check_assembly(TIGHT, holder, grid.sample, top_z=STOCK.top_z, margin_mm=RESOLUTION)

    assert check.collision_free, check.collisions


def test_pillar_inside_the_holder_is_found_by_the_inner_radii() -> None:
    """Material inside the assembly that touches neither the axis nor its surface.

    A thin pillar left between two passes is exactly this case: sampling only the axis and the
    surface of the holder would walk past it.
    """
    # One third of the holder radius beside the axis: a radial grid with 4 samples lands on it.
    centre = np.array([20.0 + 16.0 / 3.0, 20.0, 24.0])
    field = lambda points: np.linalg.norm(points - centre, axis=1) - 1.5  # noqa: E731
    moves = [Move(MotionKind.CUT, (20.0, 20.0, 10.0), (20.0, 20.0, 10.0), 800.0)]
    holder = HolderProfile(holder_diameter_mm=32.0, **SHANK)

    coarse = check_assembly(moves, holder, field, top_z=STOCK.top_z, radial_samples=2)
    assert coarse.collision_free  # documented blind spot of axis + surface sampling

    fine = check_assembly(moves, holder, field, top_z=STOCK.top_z, radial_samples=4)
    assert fine.samples > coarse.samples
    assert not fine.collision_free
    assert fine.worst is not None
    assert fine.worst.depth_mm == pytest.approx(1.5, abs=0.1)


def test_check_is_one_vectorized_call_and_deterministic() -> None:
    grid = _grid(TIGHT)
    holder = HolderProfile(holder_diameter_mm=32.0, **SHANK)
    calls: list[int] = []

    def counting_field(points: np.ndarray) -> np.ndarray:
        calls.append(points.shape[0])
        return grid.sample(points)

    first = check_assembly(TIGHT, holder, counting_field, top_z=STOCK.top_z)
    second = check_assembly(TIGHT, holder, counting_field, top_z=STOCK.top_z)

    # One vectorized sweep per check, whatever the path length, plus one field call per bisection
    # step of the contact refinement.
    assert calls[0] == first.samples
    assert calls[0] == first.samples == second.samples
    # One vectorized sweep plus one field call per bisection step of the refinement, whatever the
    # path length or the number of collisions is.
    assert len(calls) == 2 * (1 + 16)
    assert first == second
    assert first.fingerprint() == second.fingerprint()


def test_sample_matches_the_box_field() -> None:
    grid = SdfGrid(STOCK, RESOLUTION)
    rng = np.random.default_rng(3)
    points = np.column_stack((rng.uniform(0.5, 59.5, 800), rng.uniform(0.5, 59.5, 800), rng.uniform(0.5, 29.5, 800)))
    want = box_sdf(points[:, 0], points[:, 1], points[:, 2], STOCK)
    got = grid.sample(points)

    away_from_faces = np.abs(want) > 3.0 * RESOLUTION  # near an edge the trilinear blend folds
    assert away_from_faces.sum() > 200
    assert np.abs(got[away_from_faces] - want[away_from_faces]).max() < RESOLUTION


def test_sample_outside_the_grid_uses_the_grid_distance() -> None:
    grid = SdfGrid(STOCK, RESOLUTION)
    point = np.array([[grid.min_corner[0] - 3.0, grid.min_corner[1] + 1.0, grid.min_corner[2] + 1.0]])
    assert float(grid.sample(point)[0]) == pytest.approx(3.0)


def collision_demo_check_shim():
    from antcam_rc4.simulation.demo import collision_demo, collision_demo_check

    return collision_demo_check(collision_demo(), resolution_mm=0.5)


def test_collision_demo_geometry_actually_collides() -> None:
    """The scene the demo draws is the scene the test checks: it must collide, and be small enough."""
    from antcam_rc4.simulation.demo import collision_demo, collision_demo_check

    demo = collision_demo()
    check = collision_demo_check(demo)
    assert not check.collision_free
    assert check.worst is not None
    assert check.worst.kind is CollisionKind.HOLDER_THROUGH_MATERIAL
    assert check.worst.depth_mm > 0.5
    # The view builds a grid from these bounds: keep it inside a few hundred megavoxels.
    voxels = (demo.stock.width_x / demo.resolution_mm) * (demo.stock.width_y / demo.resolution_mm)
    voxels *= demo.stock.height_z / demo.resolution_mm
    assert voxels < 30e6


def test_holder_is_derived_from_the_tool_so_the_two_models_agree() -> None:
    """The collision check must start where the cutter stops cutting, and use the real shank."""
    holder = HolderProfile.from_tool(NECKED, stickout_mm=30.0, holder_diameter_mm=30.0)

    assert holder.flute_length_mm == NECKED.flute_length_mm
    assert holder.shank_diameter_mm == 3.0  # necked shank, not the Ø6 of the flutes
    assert holder.radius_mm_at(10.0) == 1.5  # above the flutes: the shank
    assert holder.radius_mm_at(35.0) == 15.0  # above the stickout: the holder


def test_a_tool_without_flute_length_cannot_be_checked() -> None:
    with pytest.raises(ValueError, match="flute_length_mm"):
        HolderProfile.from_tool(RevolvedToolProfile("flat", 6.0), stickout_mm=20.0, holder_diameter_mm=30.0)


def test_necked_shank_clears_a_slot_a_wider_shank_cannot() -> None:
    """A Ø3 shank under Ø6 flutes runs down a 6 mm slot the flutes cut; a Ø8 shank would not.

    The slot is pre-cut with unbounded flutes: that is the roughing pass, which is what an operation
    with a short flute length always relies on.
    """
    stock = StockBounds(0.0, 0.0, 60.0, 60.0, 30.0, 0.0)
    moves = [Move(MotionKind.CUT, (10.0, 30.0, 10.0), (50.0, 30.0, 10.0), 800.0)]
    grid = SdfGrid(stock, RESOLUTION)
    carve_moves(grid, moves, RevolvedToolProfile("flat", 6.0), step_mm=RESOLUTION)  # roughing

    necked = check_assembly(
        moves,
        HolderProfile.from_tool(NECKED, stickout_mm=30.0, holder_diameter_mm=30.0),
        grid.sample,
        top_z=stock.top_z,
        margin_mm=RESOLUTION,
    )
    assert necked.collision_free, necked.collisions

    fat = HolderProfile(flute_length_mm=8.0, stickout_mm=30.0, shank_diameter_mm=8.0, holder_diameter_mm=30.0)
    assert not check_assembly(moves, fat, grid.sample, top_z=stock.top_z).collision_free


def test_clearance_is_a_policy_not_a_measurement_tolerance() -> None:
    """The holder keeps 0,5 mm by default; asking for 14 mm turns a free pass into a report."""
    grid = _grid(WIDE_ROUGHING)
    holder = HolderProfile(holder_diameter_mm=20.0, **SHANK)
    # A clearance is measured in millimetres, so it needs the real distance: the carved field's
    # magnitude in air is only a lower bound (see the test below).
    sample = material_distance_sampler(grid)
    tight = check_assembly(INNER, holder, sample, top_z=STOCK.top_z, margin_mm=RESOLUTION)
    assert tight.collision_free, tight.collisions

    strict = check_assembly(INNER, holder, sample, top_z=STOCK.top_z, margin_mm=RESOLUTION, holder_clearance_mm=14.0)
    assert not strict.collision_free
    assert strict.worst is not None
    # Nothing is inside the holder: the material is ~2 mm from its surface, but 14 mm were required.
    assert strict.worst.depth_mm == 0.0
    assert strict.worst.distance_mm == pytest.approx(2.0, abs=1.0)
    assert strict.worst.clearance_mm == 14.0
    assert "clearance required" in strict.worst.to_issue().message
    assert strict.worst.kind is CollisionKind.HOLDER_THROUGH_MATERIAL


def test_distance_transform_is_the_one_to_use_for_clearances() -> None:
    """The carved field's magnitude in air is a lower bound, not a distance: 1,7 mm instead of 8."""
    grid = _grid(WIDE_ROUGHING)
    point = np.array([[18.0, 19.5, 18.0]])  # in the pocket void, 8 mm above the floor
    carved = float(grid.sample(point)[0])
    true = float(material_distance_sampler(grid)(point)[0])

    assert 0.0 < carved < 2.5  # the max-CSG bound: distance to the swept volume, not to material
    assert true == pytest.approx(8.0, abs=1.0)
    assert true > carved


def test_policy_defaults_are_zero_for_the_shank_and_half_a_millimetre_for_the_holder() -> None:
    """User decision: the non-cutting shank may touch, the collet keeps 0,5 mm of free space."""
    grid = _grid(WIDE_ROUGHING)
    sample = material_distance_sampler(grid)
    # 11 mm holder radius with 12 mm of free space: fine under the 0,5 mm policy, reported at 13 mm.
    holder = HolderProfile(holder_diameter_mm=22.0, **SHANK)
    idle = check_assembly(INNER, holder, sample, top_z=STOCK.top_z, margin_mm=RESOLUTION)
    assert idle.collision_free, idle.collisions

    strict = check_assembly(INNER, holder, sample, top_z=STOCK.top_z, holder_clearance_mm=13.0)
    assert strict.worst is not None
    assert strict.worst.clearance_mm == 13.0
    assert "clearance" in strict.worst.to_issue().message

    # The shank has no clearance by default: a shank that grazes material but stays outside is not a
    # collision, while a holder in the same place, at 0,5 mm, is.
    assert check_assembly.__kwdefaults__ is not None
    assert check_assembly.__kwdefaults__["shank_clearance_mm"] == 0.0
    assert check_assembly.__kwdefaults__["holder_clearance_mm"] == 0.5


def test_coverage_is_reported_and_the_contact_is_refined() -> None:
    """The sample spacing is part of the result, and the reported depth is not the sampling error."""
    check = collision_demo_check_shim()
    assert check.coverage_mm == 2.0  # sample spacing of the demo check, reported not hidden
    assert not check.collision_free
    worst = check.worst
    assert worst is not None
    # Refined contact: the depth is the real penetration, not the 0,5 mm sampling grid.
    assert worst.depth_mm == pytest.approx(9.2, abs=0.3)
    assert worst.depth_mm % 0.5 > 1e-3  # not a multiple of the sampling step


def test_holder_profile_rejects_impossible_setups() -> None:
    with pytest.raises(ValueError):
        HolderProfile(flute_length_mm=20.0, stickout_mm=10.0, shank_diameter_mm=6.0, holder_diameter_mm=30.0)
    with pytest.raises(ValueError):
        HolderProfile(flute_length_mm=8.0, stickout_mm=12.0, shank_diameter_mm=6.0, holder_diameter_mm=4.0)
