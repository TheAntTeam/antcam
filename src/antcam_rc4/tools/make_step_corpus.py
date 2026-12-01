#!/usr/bin/env python3
"""Regenerate the synthetic STEP fixtures in ``tests/data/step/synthetic/``.

The fixtures are committed: the tests read them and never generate geometry at runtime.
This script is the only place that uses OpenCascade, as an optional dev-time tool (OCP is
not a dependency of AntCAM). Run from ``src/antcam_rc4``:

    uv run --with cadquery-ocp python tools/make_step_corpus.py

Every part is described by ``PARTS`` (name → builder + description). Regenerating changes the
STEP header timestamps; commit only when the geometry changes.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "tests" / "data" / "step" / "synthetic"


def _ocp():
    try:
        from OCP import BRepAlgoAPI, BRepPrimAPI, IFSelect, STEPControl, gp
    except ImportError as exc:  # pragma: no cover - dev tool
        raise SystemExit("OCP is required: uv run --with cadquery-ocp python tools/make_step_corpus.py") from exc
    return BRepAlgoAPI, BRepPrimAPI, IFSelect, STEPControl, gp


def _box():
    _, prim, _, _, _ = _ocp()
    return prim.BRepPrimAPI_MakeBox(10, 20, 30).Shape()


def _horizontal_hole():
    algo, prim, _, _, gp = _ocp()
    base = prim.BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    cylinder = prim.BRepPrimAPI_MakeCylinder(gp.gp_Ax2(gp.gp_Pnt(-5, 15, 5), gp.gp_Dir(1, 0, 0)), 3, 50).Shape()
    return algo.BRepAlgoAPI_Cut(base, cylinder).Shape()


def _open_pocket():
    algo, prim, _, _, gp = _ocp()
    base = prim.BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    notch = prim.BRepPrimAPI_MakeBox(gp.gp_Pnt(-5, 10, 5), 10, 10, 10).Shape()
    return algo.BRepAlgoAPI_Cut(base, notch).Shape()


def _closed_pocket():
    algo, prim, _, _, gp = _ocp()
    base = prim.BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    tool = prim.BRepPrimAPI_MakeBox(gp.gp_Pnt(10, 10, 5), 20, 10, 10).Shape()
    return algo.BRepAlgoAPI_Cut(base, tool).Shape()


def _open_slot():
    algo, prim, _, _, gp = _ocp()
    base = prim.BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    tool = prim.BRepPrimAPI_MakeBox(gp.gp_Pnt(-5, 12, 5), 50, 6, 10).Shape()
    return algo.BRepAlgoAPI_Cut(base, tool).Shape()


def _boss():
    algo, prim, _, _, gp = _ocp()
    base = prim.BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    boss = prim.BRepPrimAPI_MakeBox(gp.gp_Pnt(15, 10, 10), 10, 10, 5).Shape()
    return algo.BRepAlgoAPI_Fuse(base, boss).Shape()


def _chamfer():
    algo, prim, _, _, gp = _ocp()
    base = prim.BRepPrimAPI_MakeBox(40, 30, 10).Shape()
    cone = prim.BRepPrimAPI_MakeCone(gp.gp_Ax2(gp.gp_Pnt(20, 15, 10), gp.gp_Dir(0, 0, -1)), 8, 3, 3).Shape()
    return algo.BRepAlgoAPI_Cut(base, cone).Shape()


def _torus():
    _, prim, _, _, _ = _ocp()
    return prim.BRepPrimAPI_MakeTorus(10, 2).Shape()


PARTS: dict[str, tuple[Callable[[], object], str]] = {
    "box_10x20x30": (_box, "box 10×20×30 mm at the origin"),
    "horizontal_hole": (_horizontal_hole, "block 40×30×10 with a Ø6 through hole along X at y=15, z=5"),
    "open_pocket": (_open_pocket, "block 40×30×10 with a 10×10×5 notch open on the x=0 side"),
    "closed_pocket": (_closed_pocket, "block 40×30×10 with a closed 20×10×5 pocket"),
    "open_slot": (_open_slot, "block 40×30×10 with a 6 mm wide, 5 mm deep slot through along X"),
    "boss": (_boss, "block 40×30×10 with a 10×10×5 boss on top"),
    "chamfer": (_chamfer, "block 40×30×10 with a conical countersink R8→R3, 3 mm deep"),
    "torus": (_torus, "torus R10 r2 (fillet-like toroidal face)"),
}


def _write(shape, path: Path) -> None:
    _, _, select, control, _ = _ocp()
    writer = control.STEPControl_Writer()
    if writer.Transfer(shape, control.STEPControl_StepModelType.STEPControl_AsIs) != select.IFSelect_RetDone:
        raise RuntimeError(f"transfer failed: {path.name}")
    if writer.Write(str(path)) != select.IFSelect_RetDone:
        raise RuntimeError(f"write failed: {path.name}")


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for name, (builder, description) in PARTS.items():
        path = OUTPUT / f"{name}.step"
        _write(builder(), path)
        manifest[path.name] = {"description": description, "generator": "tools/make_step_corpus.py (OpenCascade)"}
        print(path.relative_to(ROOT))
    (OUTPUT / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
