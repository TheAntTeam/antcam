"""Deterministic loop ordering with a retract-aware cost model.

The first pass is nearest-neighbour; 2-opt improves the order without changing
which loops are cut. This is a Phase 3 fallback, not a global TSP solver.
"""

from __future__ import annotations

import math
from typing import Protocol

Point2 = tuple[float, float]


class LoopLike(Protocol):
    @property
    def start(self) -> Point2: ...

    @property
    def end(self) -> Point2: ...


def distance(a: Point2, b: Point2) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def sequence_cost[LoopT: LoopLike](
    loops: list[LoopT],
    *,
    start_point: Point2 = (0.0, 0.0),
    retract_cost_mm: float = 5.0,
    stay_down_threshold_mm: float = 2.0,
) -> float:
    """Travel + retract penalty for a loop sequence."""
    current = start_point
    cost = 0.0
    for loop in loops:
        link = distance(current, loop.start)
        cost += link
        if link > stay_down_threshold_mm:
            cost += retract_cost_mm
        current = loop.end
    return cost


def nearest_neighbor[LoopT: LoopLike](loops: list[LoopT], *, start_point: Point2 = (0.0, 0.0)) -> list[LoopT]:
    """Deterministic nearest-neighbour ordering with stable tie-breaking."""
    remaining = list(loops)
    ordered: list[LoopT] = []
    current = start_point
    while remaining:
        best = min(
            remaining,
            key=lambda loop: (
                distance(current, loop.start),
                loop.start[0],
                loop.start[1],
            ),
        )
        ordered.append(best)
        remaining.remove(best)
        current = best.end
    return ordered


def order_loops[LoopT: LoopLike](
    loops: list[LoopT],
    *,
    start_point: Point2 = (0.0, 0.0),
    retract_cost_mm: float = 5.0,
    stay_down_threshold_mm: float = 2.0,
    max_passes: int = 20,
) -> list[LoopT]:
    """Nearest-neighbour + 2-opt under the retract-aware cost.

    Closed loops are assumed: reversing the *order* of a segment does not change
    each loop's own geometry. Open paths should not use this function yet.
    """
    if len(loops) <= 1:
        return list(loops)

    best = nearest_neighbor(loops, start_point=start_point)
    best_cost = sequence_cost(
        best,
        start_point=start_point,
        retract_cost_mm=retract_cost_mm,
        stay_down_threshold_mm=stay_down_threshold_mm,
    )
    passes = 0
    improved = True
    while improved and passes < max_passes:
        improved = False
        passes += 1
        for first in range(len(best) - 1):
            for last in range(first + 1, len(best)):
                candidate = best[:first] + list(reversed(best[first : last + 1])) + best[last + 1 :]
                candidate_cost = sequence_cost(
                    candidate,
                    start_point=start_point,
                    retract_cost_mm=retract_cost_mm,
                    stay_down_threshold_mm=stay_down_threshold_mm,
                )
                if candidate_cost + 1e-9 < best_cost:
                    best = candidate
                    best_cost = candidate_cost
                    improved = True
    return best
