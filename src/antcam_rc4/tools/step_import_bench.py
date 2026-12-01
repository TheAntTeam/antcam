#!/usr/bin/env python3
"""Benchmark STEP import + display mesh on the test corpora.

Measures the in-tree kernel (``antcam_rc4.geometry.load_step``) and, with ``--ocp``, the old
OpenCascade path at the same tessellation tolerances. OCP is not a dependency of AntCAM:

    uv run python tools/step_import_bench.py                              # kernel only
    uv run --with cadquery-ocp python tools/step_import_bench.py --ocp    # kernel vs OCP

Prints a Markdown table (optionally written with ``--out``).
"""

from __future__ import annotations

import argparse
import math
import statistics
import time
from pathlib import Path

from antcam_rc4.geometry import load_step

ROOT = Path(__file__).resolve().parents[1]
CORPORA = (
    ROOT / "tests" / "data" / "step",
    ROOT / "kernel" / "tests" / "step-conformance",
    ROOT / "kernel" / "tests" / "step-regressions",
)


def corpus() -> list[Path]:
    files: list[Path] = []
    for folder in CORPORA:
        files.extend(sorted(p for p in folder.rglob("*") if p.suffix.lower() in {".step", ".stp"}))
    return files


def kernel_run(path: Path, tolerance: float, angle: float) -> tuple[float, int, int, str]:
    started = time.perf_counter()
    try:
        model = load_step(path, tolerance_mm=tolerance, angle_deg=angle)
    except Exception as exc:  # noqa: BLE001 - reported in the table
        return time.perf_counter() - started, 0, 0, f"error: {exc}"[:80]
    note = "; ".join(model.warnings)[:80]
    return time.perf_counter() - started, len(model.bodies), model.triangle_count, note


def ocp_run(path: Path, tolerance: float, angle: float) -> tuple[float, int, int, str]:
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    started = time.perf_counter()
    try:
        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone:
            return time.perf_counter() - started, 0, 0, "error: read failed"
        reader.TransferRoots()
        shape = reader.OneShape()
        solids = 0
        explorer = TopExp_Explorer(shape, TopAbs_SOLID)
        while explorer.More():
            solids += 1
            explorer.Next()
        BRepMesh_IncrementalMesh(shape, tolerance, False, math.radians(angle), True).Perform()
        triangles = 0
        faces = TopExp_Explorer(shape, TopAbs_FACE)
        to_face = getattr(TopoDS, "Face_s", None) or TopoDS.Face
        while faces.More():
            triangulation = BRep_Tool.Triangulation_s(to_face(faces.Current()), TopLoc_Location())
            if triangulation is not None:
                triangles += triangulation.NbTriangles()
            faces.Next()
    except Exception as exc:  # noqa: BLE001 - reported in the table
        return time.perf_counter() - started, 0, 0, f"error: {exc}"[:80]
    return time.perf_counter() - started, solids, triangles, ""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ocp", action="store_true", help="also measure OpenCascade (needs cadquery-ocp)")
    parser.add_argument("--tolerance", type=float, default=0.05)
    parser.add_argument("--angle", type=float, default=2.0)
    parser.add_argument("--repeat", type=int, default=3, help="runs per file; the median is reported")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    header = "| File | Kernel s | Bodies | Triangles | Note |"
    rule = "|---|---:|---:|---:|---|"
    if args.ocp:
        header = "| File | Kernel s | Bodies | Triangles | OCP s | OCP solids | OCP triangles | Note |"
        rule = "|---|---:|---:|---:|---:|---:|---:|---|"
    lines = [
        f"Tolleranza {args.tolerance} mm, angolo {args.angle}°, mediana di {args.repeat} run "
        "(lettura + tessellazione).",
        "",
        header,
        rule,
    ]
    totals = {"kernel": 0.0, "ocp": 0.0}
    failures = {"kernel": 0, "ocp": 0}
    for path in corpus():
        runs = [kernel_run(path, args.tolerance, args.angle) for _ in range(args.repeat)]
        seconds = statistics.median(run[0] for run in runs)
        _, bodies, triangles, note = runs[-1]
        totals["kernel"] += seconds
        failures["kernel"] += note.startswith("error")
        name = str(path.relative_to(ROOT))
        if args.ocp:
            ocp_runs = [ocp_run(path, args.tolerance, args.angle) for _ in range(args.repeat)]
            ocp_seconds = statistics.median(run[0] for run in ocp_runs)
            _, solids, ocp_triangles, ocp_note = ocp_runs[-1]
            totals["ocp"] += ocp_seconds
            failures["ocp"] += ocp_note.startswith("error")
            notes = "; ".join(part for part in (note, f"OCP {ocp_note}" if ocp_note else "") if part)
            lines.append(
                f"| `{name}` | {seconds:.3f} | {bodies} | {triangles:,} | {ocp_seconds:.3f} | {solids} | "
                f"{ocp_triangles:,} | {notes} |"
            )
        else:
            lines.append(f"| `{name}` | {seconds:.3f} | {bodies} | {triangles:,} | {note} |")
    lines.append("")
    lines.append(f"Totale kernel: {totals['kernel']:.3f} s, errori {failures['kernel']}.")
    if args.ocp:
        lines.append(f"Totale OCP: {totals['ocp']:.3f} s, errori {failures['ocp']}.")
    text = "\n".join(lines) + "\n"
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
