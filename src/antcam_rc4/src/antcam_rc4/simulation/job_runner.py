"""Verify a whole job on one stock: every operation, with its own tool, in the plan's order.

A single `simulate` call takes one tool because a heightfield backend carves with one cutter at a time.
A job is a sequence, so the state must persist across the calls: the material removed by operation 1 is
what operation 2 finds. This module is that loop, and it belongs here rather than in the planner because
it only reads moves and tools — it must not know what a `Job` is.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from antcam_rc4.simulation.backends.heightfield import HeightfieldBackend, HeightfieldSettings
from antcam_rc4.simulation.contracts import CollisionIssue, Move, StockBounds, ToolProfile
from antcam_rc4.simulation.runner import simulate

__all__ = ["OperationOutcome", "run_sequence"]


@dataclass(frozen=True, slots=True)
class OperationOutcome:
    """What one operation did to the stock it found."""

    index: int
    removed_mm3: float
    cut_length_mm: float
    collisions: tuple[CollisionIssue, ...]


def run_sequence(
    stock: StockBounds,
    operations: list[tuple[tuple[Move, ...], ToolProfile]] | tuple[tuple[tuple[Move, ...], ToolProfile], ...],
    *,
    resolution_mm: float = 1.0,
) -> tuple[OperationOutcome, ...]:
    """Simulate the operations in order on the same stock and report each one's own removal.

    The backend is created once: ``removed_volume_mm3`` is therefore cumulative, and the per-operation
    figure is the difference between consecutive runs.
    """
    if resolution_mm <= 0.0:
        raise ValueError("resolution_mm must be positive")
    if not operations:
        return ()
    backend = HeightfieldBackend(stock, HeightfieldSettings(resolution_mm=resolution_mm))
    outcomes: list[OperationOutcome] = []
    previous = 0.0
    for index, (moves, tool) in enumerate(operations):
        result = simulate(backend, moves, tool, collect_engagement=False)
        removed = float(result.removal.removed_volume_mm3)
        outcomes.append(
            OperationOutcome(
                index=index,
                removed_mm3=max(0.0, removed - previous),
                cut_length_mm=float(np.sum([move.length_mm for move in moves if move.is_cutting])),
                collisions=tuple(result.collisions),
            )
        )
        previous = removed
    return tuple(outcomes)
