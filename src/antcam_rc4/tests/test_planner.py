"""Planner v0: recognised features -> a job the simulator can run (plan step 5.2).

The acceptance of the walking skeleton's middle step: a real corpus part becomes operations with real
`Move`s, the choices are recorded with their reasons, and the result is deterministic and simulable.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from antcam_rc4.part import analyze_part
from antcam_rc4.planner import PlanKind, plan_part

DATA = Path(__file__).parent / "data" / "step"


@pytest.fixture(scope="module")
def flange():
    return plan_part(analyze_part(DATA / "flange.step"), part_name="flange")


def test_flange_gets_a_hole_operation_per_small_hole_and_one_contour(flange) -> None:
    kinds = [operation.kind for operation in flange.operations]
    # Four Ø6 mm plate holes plus the Ø24 mm through hole in the boss: the tool is now chosen per hole.
    assert kinds.count(PlanKind.HOLE) == 5, "four Ø6 mm holes and one Ø24 mm through hole"
    assert kinds.count(PlanKind.CONTOUR) == 1, "the outer profile, once (the recogniser sees it twice)"
    assert flange.moves, "the job has moves"
    for operation in flange.operations:
        assert operation.moves
        assert operation.tool.feed_mm_min > 0.0
        assert operation.tool.rpm > 0.0
        assert operation.depth_mm > 0.0


def test_skipped_features_are_recorded_with_the_reason(flange) -> None:
    log = "\n".join(flange.decisions)
    # Holes are no longer skipped for reach: the catalogue has a cutter for each of them, and the decision
    # says which one and why (Ø ≤ 70 % of the hole, shortest stickout that reaches the floor).
    assert "with flat_6mm_2f" in log, "the Ø24 through hole gets the 6 mm cutter"
    assert "with flat_3_175_2f" in log, "the Ø6 plate holes get the 3.175 mm cutter"
    assert "inner contours, not planned in v0" in log
    # The horizontal faces and the boss are not "skipped": they are covered by the level passes.
    assert "face_planar" in log and "machined by the level passes" in log
    assert "boss" in log and "wall is covered by the wall finishing" in log
    assert "duplicate of a contour already planned" in log
    assert "no strategy in planner v0" not in log, "every feature now has an answer"


def test_moves_stay_inside_the_stock(flange) -> None:
    stock = flange.stock
    for move in flange.moves:
        for point in (move.start, move.end):
            assert stock.min_x - 1e-6 <= point[0] <= stock.max_x + 1e-6
            assert stock.min_y - 1e-6 <= point[1] <= stock.max_y + 1e-6
            assert stock.bottom_z - 1e-6 <= point[2] <= stock.top_z + 2.5


def test_the_job_is_deterministic_and_serialisable(flange) -> None:
    again = plan_part(analyze_part(DATA / "flange.step"), part_name="flange")
    assert again.fingerprint() == flange.fingerprint()
    payload = json.loads(json.dumps(flange.to_dict()))
    assert payload["part"] == "flange"
    assert len(payload["operations"]) == len(flange.operations)
    assert payload["operations"][0]["tool"]["source"] == "calculators.calculate"


def test_the_plan_can_be_simulated(flange) -> None:
    """The closing of the skeleton: the job's moves run in the simulator, each with its own tool."""
    from antcam_rc4.simulation.job_runner import run_sequence

    outcomes = run_sequence(
        flange.stock,
        [(operation.moves, operation.tool.to_profile()) for operation in flange.operations],
        resolution_mm=1.0,
    )
    assert len(outcomes) == len(flange.operations)
    assert sum(outcome.removed_mm3 for outcome in outcomes) > 0.0
    # Every operation is simulated with the cutter the plan declared for it: a single tool for the whole
    # job would report the drill as a plunge without capability, and it would be the test's fault.
    assert sum(outcome.cut_length_mm for outcome in outcomes) == pytest.approx(
        sum(operation.length_mm for operation in flange.operations), rel=0.05
    )
    unexpected = [
        issue
        for outcome in outcomes
        for issue in outcome.collisions
        if issue.kind.value not in {"rapid_through_material", "plunge_without_capability"}
    ]
    assert not unexpected, [issue.message for issue in unexpected]


def test_a_through_contour_picks_a_tool_that_reaches(flange) -> None:
    contour = next(op for op in flange.operations if op.kind is PlanKind.CONTOUR)
    through = flange.stock.top_z - flange.stock.bottom_z
    assert contour.tool.diameter_mm >= 6.0, "the small end mill cannot reach a through profile"
    assert contour.depth_mm == pytest.approx(through)
