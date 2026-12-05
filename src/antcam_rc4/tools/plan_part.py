#!/usr/bin/env python3
"""Plan a STEP part and, optionally, simulate the plan: the walking skeleton from the command line.

    .venv/bin/python tools/plan_part.py tests/data/step/flange.step --simulate

Prints the operations (kind, tool, depth, moves, cut length), the decisions the planner took — including
why it skipped a feature — and, with ``--simulate``, the material the plan really removes, the residual
rest and any collision. ``--out`` writes the job as JSON.

This is the step-5.6 CLI in miniature; the full ``antcam-rc4 plan`` entry point arrives with the G-code
post-processor (step 5.5).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from antcam_rc4.part import analyze_part
from antcam_rc4.planner import plan_part
from antcam_rc4.simulation import simulate
from antcam_rc4.simulation.backends.heightfield import HeightfieldBackend, HeightfieldSettings
from antcam_rc4.simulation.profiles import RevolvedToolProfile


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plan a STEP part (and simulate the plan)")
    parser.add_argument("step", type=Path, help="STEP file to plan")
    parser.add_argument("--tool", default="flat_3_175_2f", help="catalogue tool for pockets and holes")
    parser.add_argument("--material", default="acrylic", help="catalogue material")
    parser.add_argument("--machine", default="hobby_500w", help="catalogue machine")
    parser.add_argument("--simulate", action="store_true", help="run the plan in the simulator")
    parser.add_argument("--resolution", type=float, default=1.0, help="simulation cell (mm)")
    parser.add_argument("--out", type=Path, default=None, help="write the job as JSON")
    args = parser.parse_args(argv)

    analysis = analyze_part(args.step)
    job = plan_part(
        analysis,
        tool_key=args.tool,
        material_key=args.material,
        machine_key=args.machine,
        part_name=args.step.stem,
    )
    cut = sum(operation.length_mm for operation in job.operations)
    size = f"{job.stock.width_x:.0f}x{job.stock.width_y:.0f}x{job.stock.height_z:.0f} mm"
    print(f"{args.step.name}: stock {size}, {len(job.operations)} operazioni, {len(job.moves)} mosse, {cut:.0f} mm")

    for operation in job.operations:
        print(
            f"  {operation.kind.value:8s} Ø{operation.tool.diameter_mm:5.2f} "
            f"profondità {operation.depth_mm:5.2f} mm  {len(operation.moves):5d} mosse  "
            f"{operation.length_mm:7.0f} mm  feed {operation.tool.feed_mm_min:.0f} mm/min  "
            f"rpm {operation.tool.rpm:.0f}"
        )
    print("decisioni:")
    for line in job.decisions:
        print("  -", line)
    if args.out is not None:
        args.out.write_text(json.dumps(job.to_dict(), indent=2), encoding="utf-8")
        print(f"job scritto in {args.out}")
    if args.simulate:
        biggest = max((op.tool.diameter_mm for op in job.operations), default=3.175)
        tool = RevolvedToolProfile("flat", biggest, flute_length_mm=job.stock.height_z)
        backend = HeightfieldBackend(job.stock, HeightfieldSettings(resolution_mm=args.resolution))
        outcome = simulate(backend, job.moves, tool)
        print(
            f"simulazione a {args.resolution:g} mm: rimosso {outcome.removal.removed_volume_mm3:.0f} mm³, "
            f"rest sopra il piano {outcome.rest_state.excess_volume_mm3:.0f} mm³, "
            f"{len(outcome.collisions)} collisioni"
        )
        for issue in outcome.collisions[:3]:
            print(f"  collisione: {issue.kind.value} — {issue.message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
