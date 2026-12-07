"""Roughing and the holes that follow it (plan M3, M4).

The point of the two milestones together: the stock loses the material above the part *before* anything
else is planned, so a hole in the plate is entered at the plate and not under 13 mm of stock. The numbers
are the verifier's, applied level by level on one state — the same engine the product uses.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from antcam_rc4.part import analyze_part
from antcam_rc4.planner import PlanKind, plan_part
from antcam_rc4.planner.material import MaterialState

DATA = Path(__file__).parent / "data" / "step"
PLATE_HOLES = ((60.0, 26.0), (-60.0, 26.0), (-60.0, -26.0), (60.0, -26.0))


@pytest.fixture(scope="module")
def analysis():
    return analyze_part(DATA / "flange.step")


@pytest.fixture(scope="module")
def job(analysis):
    return plan_part(analysis, part_name="flange")


def _sequence(job):
    """Apply the operations in order on one state; returns (state, deltas)."""
    state = MaterialState(job.stock, resolution_mm=1.0)
    deltas = [state.apply(operation.moves, operation.tool.to_profile()) for operation in job.operations]
    return state, deltas


def test_the_plan_starts_by_removing_the_stock_above_the_part(job) -> None:
    """The roughing pass steps down one level at a time, so a slanted face is approximated as a staircase."""
    roughing = [operation for operation in job.operations if operation.kind is PlanKind.ROUGHING]
    assert roughing and job.operations[0].kind is PlanKind.ROUGHING, (
        "the material goes away before anything is cut into it"
    )
    assert sum(operation.depth_mm for operation in roughing) == pytest.approx(13.0, abs=0.01)
    assert all(operation.tool.diameter_mm == pytest.approx(6.0) for operation in roughing)
    assert all(operation.moves for operation in roughing)
    # One group of levels, not one operation per level: same cutter, same work, ramp entry each time.
    assert len(roughing) == 1
    assert "5 levels" in roughing[0].notes


def test_after_roughing_the_plate_is_the_surface_the_holes_find(job) -> None:
    """This is the whole point: 13 mm of stock are gone where the plate holes are."""
    state = MaterialState(job.stock, resolution_mm=1.0)
    for operation in job.operations:
        if operation.kind is not PlanKind.ROUGHING:
            break
        state.apply(operation.moves, operation.tool.to_profile())
    for x, y in PLATE_HOLES:
        assert state.height_at(x, y) == pytest.approx(5.0, abs=0.1)
    assert state.height_at(0.0, 0.0) == pytest.approx(job.stock.top_z, abs=0.1), "the boss is untouched"


def test_the_plate_holes_are_through(job) -> None:
    """A through hole needs the full diameter past the floor, which is why these are bored, not drilled."""
    state, deltas = _sequence(job)
    holes = [
        (operation, delta)
        for operation, delta in zip(job.operations, deltas, strict=True)
        if operation.kind is PlanKind.HOLE and operation.tool.diameter_mm < 4.0
    ]
    assert len(holes) == 4, "one operation per plate hole"
    for operation, delta in holes:
        assert not operation.tool.tool_id.startswith("drill"), "a drill leaves its point below the shoulder"
        assert operation.tool.diameter_mm == pytest.approx(3.175)
        assert 90.0 <= delta.removed_mm3 <= 170.0, f"Ø6 x 5 mm is ~141 mm3, got {delta.removed_mm3:.0f}"
    # Through means open over the whole diameter, not just at the centre.
    for radius in (0.0, 1.0, 2.0, 2.9):
        assert state.height_at(60.0 + radius, 26.0) <= 0.6, f"material left at r={radius}"
    assert state.height_at(60.0 + 3.2, 26.0) == pytest.approx(5.0, abs=0.1), "the plate beyond the hole"


def test_the_whole_plan_runs_without_collisions(job) -> None:
    _state, deltas = _sequence(job)
    collisions = [issue.message for delta in deltas for issue in delta.collisions]
    assert not collisions, collisions
    removed = sum(delta.removed_mm3 for delta in deltas)
    # 148 172 mm3 is what the stock has above the part; the difference is the allowance left for finishing.
    assert 130_000.0 <= removed <= 150_000.0, removed


def test_a_drill_is_only_used_for_a_blind_hole() -> None:
    """The point of a drill reaches past the shoulder: in a through hole it would leave a cone."""
    from antcam_rc4.planner.plan import _drill_point_allowance

    assert _drill_point_allowance(6.0) == pytest.approx(1.8, abs=0.01), "r / tan(59°)"
    assert _drill_point_allowance(3.175) == pytest.approx(0.95, abs=0.01)


def test_without_roughing_the_holes_are_cut_blind_and_the_plan_says_so(analysis) -> None:
    """The switch exists so the difference is testable, not so the product can stay wrong."""
    without = plan_part(analysis, part_name="flange", roughing=False)
    assert all(operation.kind is not PlanKind.ROUGHING for operation in without.operations)
    assert any("roughing: disabled" in decision for decision in without.decisions)
    _state, deltas = _sequence(without)
    plate = [
        delta
        for operation, delta in zip(without.operations, deltas, strict=True)
        if operation.kind is PlanKind.HOLE and operation.tool.diameter_mm < 4.0
    ]
    assert len(plate) == 4
    # The drill enters at z = 5 under 13 mm of stock: a Z-map then removes the *whole* 18 mm column
    # (509 mm3 by geometry) instead of the 5 mm the hole is. The plan is physically wrong and only the
    # roughing pass makes those numbers mean something.
    # Entering at z = 5 under 13 mm of stock, the heightfield lowers the whole column instead of the hole:
    # 576 mm3 where the hole is 141. The plan only means something after the roughing pass.
    assert all(delta.removed_mm3 > 300.0 for delta in plate), [delta.removed_mm3 for delta in plate]
