"""The planner's view of the material (plan M2).

The state is a measurement, so the test compares measured volumes and heights with the geometry the kernel
already agreed on — not with a copy of the heightfield logic.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from antcam_rc4.part import analyze_part
from antcam_rc4.planner import PlanKind, plan_part
from antcam_rc4.planner.material import MaterialState

DATA = Path(__file__).parent / "data" / "step"


@pytest.fixture(scope="module")
def flange():
    analysis = analyze_part(DATA / "flange.step")
    return analysis, plan_part(analysis, part_name="flange")


def test_a_new_state_is_the_whole_stock(flange) -> None:
    _analysis, job = flange
    stock = job.stock
    state = MaterialState(stock, resolution_mm=1.0)
    volume = (stock.max_x - stock.min_x) * (stock.max_y - stock.min_y) * (stock.top_z - stock.bottom_z)
    assert state.volume_above(stock.bottom_z) == pytest.approx(volume, rel=0.01)
    assert state.height_at(0.0, 0.0) == pytest.approx(stock.top_z)
    assert state.height_at(1000.0, 1000.0) == pytest.approx(stock.bottom_z), "outside the stock there is nothing"
    assert not state.material_at(0.0, 0.0, stock.top_z + 1.0)


def test_applying_an_operation_changes_the_state(flange) -> None:
    """A hole is not a plan detail: it is material that is no longer there."""

    _analysis, job = flange
    # The first operation is the roughing pass now: the bore is the deep hole through the boss.
    bore = next(
        operation for operation in job.operations if operation.kind is PlanKind.HOLE and operation.depth_mm > 10.0
    )
    state = MaterialState(job.stock, resolution_mm=1.0)
    before = state.volume_above(job.stock.bottom_z)
    delta = state.apply(bore.moves, bore.tool.to_profile())
    assert delta.removed_mm3 > 0.0
    assert state.height_at(0.0, 0.0) == pytest.approx(0.0, abs=0.01), "the bore reaches the floor"
    assert before - state.volume_above(job.stock.bottom_z) == pytest.approx(delta.removed_mm3, rel=0.05)
    assert delta.cut_length_mm == pytest.approx(bore.length_mm, rel=0.01)


def test_cutting_twice_removes_nothing_the_second_time(flange) -> None:
    """Scoring an order needs idempotency: re-applying a path cannot invent material."""
    _analysis, job = flange
    bore = job.operations[0]
    state = MaterialState(job.stock, resolution_mm=1.0)
    state.apply(bore.moves, bore.tool.to_profile())
    again = state.apply(bore.moves, bore.tool.to_profile())
    assert again.removed_mm3 == pytest.approx(0.0, abs=1.0)


def test_the_fingerprint_follows_the_state(flange) -> None:
    _analysis, job = flange
    bore = job.operations[0]
    state = MaterialState(job.stock, resolution_mm=1.0)
    first = state.fingerprint()
    assert state.fingerprint() == first, "the same state has the same identity"
    state.apply(bore.moves, bore.tool.to_profile())
    assert state.fingerprint() != first
    other = MaterialState(job.stock, resolution_mm=0.5)
    assert other.fingerprint() != first, "a different resolution is a different state"
