#!/usr/bin/env python3
"""Which operation leaves material, and which one digs into the part.

The finishing has been fixed by guessing for too long: a defect was visible, a pass was added, the result got
worse. This tool answers the only question that ends the guessing — *per operation* — by applying the plan
one operation at a time on a fine state and comparing the field with the part's surface.

Run from ``src/antcam_rc4`` (bounded, ~30 s):

    .venv/bin/python tools/finishing_audit.py tests/data/step/flange.step
    .venv/bin/python tools/finishing_audit.py tests/data/step/flange.step --resolution 0.25

Columns, per operation:

- ``removed``   volume the operation took away, from the state;
- ``gouge``     cells where the state is **below** the part surface by more than one cell — material removed
                that the part has;
- ``rest``      cells where the state is **above** it by more than one cell — material left;
- ``max``       the worst of the two, in mm.

Cells within one cell of a vertical edge are excluded: there the nearest-cell comparison measures the grid,
not the process (the state and the part grid have different origins).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from antcam_rc4.geometry import part_heights
from antcam_rc4.part import analyze_part
from antcam_rc4.planner import plan_part
from antcam_rc4.planner.material import MaterialState

__all__ = ["audit"]


def _edge_mask(heights: np.ndarray, iterations: int = 2) -> np.ndarray:
    """Cells close to a vertical edge: where the part grid has no surface next door."""
    missing = ~np.isfinite(heights)
    grown = missing.copy()
    for _ in range(iterations):
        shifted = grown.copy()
        shifted[1:, :] |= grown[:-1, :]
        shifted[:-1, :] |= grown[1:, :]
        shifted[:, 1:] |= grown[:, :-1]
        shifted[:, :-1] |= grown[:, 1:]
        grown = shifted
    return grown


def audit(step: Path, *, resolution_mm: float = 0.5, cell_mm: float = 0.5) -> int:
    analysis = analyze_part(step)
    job = plan_part(analysis, part_name=step.stem)
    grid = part_heights(analysis.model, resolution_mm=resolution_mm)
    heights = grid.heights
    edge = _edge_mask(heights)
    inside = np.isfinite(heights) & ~edge
    tolerance = max(cell_mm, resolution_mm)

    print(f"{step.name}: {len(job.operations)} operations, state at {resolution_mm:g} mm, part at {resolution_mm:g} mm")
    header = f"{'#':>3} {'operation':<20} {'tool':<20} {'removed':>9} {'gouge':>7} {'rest':>6} {'max':>7}"
    print(header)
    print("-" * len(header))
    state = MaterialState(job.stock, resolution_mm=resolution_mm)
    offenders: list[str] = []
    for index, operation in enumerate(job.operations, start=1):
        delta = state.apply(operation.moves, operation.tool.to_profile())
        difference = state.heights_on(grid.x, grid.y) - heights
        gouge = int((inside & (difference < -tolerance)).sum())
        rest = int((inside & (difference > tolerance)).sum())
        worst = float(
            max(
                -np.min(difference[inside]) if inside.any() else 0.0,
                np.max(difference[inside]) if inside.any() else 0.0,
            )
        )
        print(
            f"{index:>3} {operation.feature_id[:20]:<20} {operation.tool.tool_id[:20]:<20} "
            f"{delta.removed_mm3:9.0f} {gouge:7d} {rest:6d} {worst:7.2f}"
        )
        if gouge > 0 or rest > 0:
            offenders.append(f"{index} {operation.feature_id}")
    if offenders:
        print(f"\noperations that still own a defect: {', '.join(offenders)}")
    else:
        print("\nno operation leaves more than one cell of gouge or rest")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Per-operation finishing audit")
    parser.add_argument("step", type=Path)
    parser.add_argument("--resolution", type=float, default=0.5, help="state and part grid, in mm")
    args = parser.parse_args(argv)
    if not args.step.is_file():
        print(f"no such file: {args.step}", file=sys.stderr)
        return 2
    return audit(args.step, resolution_mm=args.resolution, cell_mm=args.resolution)


if __name__ == "__main__":
    raise SystemExit(main())
