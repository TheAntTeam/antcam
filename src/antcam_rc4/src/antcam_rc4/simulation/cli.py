"""Command-line simulation demo.

Run from the project environment:

    antcam-sim demo --out simulation_demo.json

or:

    python -m antcam_rc4.simulation.cli demo
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from antcam_rc4.simulation.demo import build_demo_timeline, demo_jobs, demo_session
from antcam_rc4.simulation.local_smooth import SmoothMeshSnapshot
from antcam_rc4.simulation.runner import simulate


def run_demo(
    *,
    demo_key: str = "pocket",
    base_cell_mm: float = 10.0,
    min_cell_mm: float = 0.5,
    layer_height_mm: float = 2.0,
    tool_diameter_mm: float | None = 4.0,
    stepover_mm: float = 2.0,
    floor_z: float = 6.0,
) -> tuple[dict[str, Any], Any]:
    stock, settings, backend, tool, moves = demo_session(
        demo_key=demo_key,
        tool_diameter_mm=tool_diameter_mm,
        base_cell_mm=base_cell_mm,
        min_cell_mm=min_cell_mm,
        layer_height_mm=layer_height_mm,
        stepover_mm=stepover_mm,
        floor_z=floor_z,
    )
    result = simulate(backend, moves, tool, target_z_mm=floor_z)
    report = {
        "backend": result.backend_name,
        "demo": demo_key,
        "stock": {
            "min_x": stock.min_x,
            "min_y": stock.min_y,
            "max_x": stock.max_x,
            "max_y": stock.max_y,
            "top_z": stock.top_z,
            "bottom_z": stock.bottom_z,
        },
        "settings": settings.to_dict(),
        "tool": {"kind": tool.kind, "diameter_mm": tool.diameter_mm},
        "moves": len(moves),
        "cut_length_mm": result.cut_length_mm,
        "removed_volume_mm3": result.removal.removed_volume_mm3,
        "rest_excess_mm3": result.rest_state.excess_volume_mm3,
        "engagement": {
            "sample_count": result.engagement.sample_count,
            "avg_radial_fraction": result.engagement.avg_radial_fraction,
            "max_radial_fraction": result.engagement.max_radial_fraction,
            "avg_axial_engagement_mm": result.engagement.avg_axial_engagement_mm,
        },
        "collisions": [issue.to_dict() for issue in result.collisions],
        "fingerprint": result.fingerprint,
        "columns": int(getattr(result.snapshot, "element_count", 0)),
        "snapshot": result.snapshot.to_dict() if hasattr(result.snapshot, "to_dict") else {},
        "warnings": list(result.warnings),
    }
    return report, result


def _render(result: Any, path: Path) -> bool:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.collections import PolyCollection
        from matplotlib.patches import Rectangle
    except Exception as exc:  # pragma: no cover - optional visual dependency
        print(f"PNG skipped: {exc}")
        return False

    snapshot = result.snapshot
    stock = snapshot.bounds
    fig, ax = plt.subplots(1, 1, figsize=(9, 6))
    if isinstance(snapshot, SmoothMeshSnapshot):
        polygons: list[list[tuple[float, float]]] = []
        colors: list[str] = []
        for column in snapshot.columns:
            polygons.append(list(column.polygon.exterior.coords)[:-1])
            if column.kind == "cut" or column.top_z_min < stock.top_z - 1e-6:
                colors.append("#f4a261")
            else:
                colors.append("#9ecae1")
        if polygons:
            ax.add_collection(
                PolyCollection(polygons, facecolors=colors, edgecolors="none", linewidths=0.0)
            )
        ax.set_title(
            "AntCAM RC4 - smooth_columns simulation demo\n"
            f"columns {snapshot.element_count} | volume {snapshot.volume_mm3:.1f} mm3"
        )
    else:
        layers = snapshot.layers
        if not layers:
            plt.close(fig)
            return False
        # Legacy layered snapshot: show the top layer footprint.
        layer = layers[-1]
        polygons = [list(prism.base) for prism in layer.prisms]
        if polygons:
            colors = ["#f4a261" if prism.kind.value == "tri" else "#9ecae1" for prism in layer.prisms]
            ax.add_collection(
                PolyCollection(polygons, facecolors=colors, edgecolors="#4a5568", linewidths=0.25)
            )
        ax.set_title(
            "AntCAM RC4 - PrismMesh simulation demo\n"
            f"layer {layer.z0:.2f}-{layer.z1:.2f} mm | prisms {len(layer.prisms)}"
        )
    ax.add_patch(
        Rectangle(
            (stock.min_x, stock.min_y),
            stock.width_x,
            stock.width_y,
            fill=False,
            edgecolor="#111111",
            linewidth=1.2,
        )
    )
    ax.set_xlim(stock.min_x - 1, stock.max_x + 1)
    ax.set_ylim(stock.min_y - 1, stock.max_y + 1)
    ax.set_aspect("equal")
    ax.set_xlabel("X [mm]")
    ax.set_ylabel("Y [mm]")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AntCAM simulation demo")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="run a pocket machining simulation")
    demo.add_argument("--out", type=Path, default=Path("simulation_demo.json"))
    demo.add_argument("--png", type=Path, default=Path("simulation_demo.png"))
    demo.add_argument("--no-png", action="store_true")
    demo.add_argument("--base-cell", type=float, default=10.0)
    demo.add_argument("--min-cell", type=float, default=0.5)
    demo.add_argument("--layer-height", type=float, default=2.0)
    demo.add_argument("--tool-diameter", type=float, default=4.0)
    demo.add_argument("--stepover", type=float, default=2.0)
    demo.add_argument("--floor", type=float, default=6.0)
    demo.add_argument(
        "--demo",
        choices=[job.key for job in demo_jobs()],
        default="pocket",
        help="simulation demo job",
    )
    demo.add_argument("--viewer", action="store_true", help="open the 3D playback window")
    demo.add_argument("--wireframe", action="store_true", help="show prism wireframe in the viewer")
    args = parser.parse_args(argv)
    if args.command != "demo":
        parser.error("unsupported command")
    report, result = run_demo(
        demo_key=args.demo,
        base_cell_mm=args.base_cell,
        min_cell_mm=args.min_cell,
        layer_height_mm=args.layer_height,
        tool_diameter_mm=args.tool_diameter if args.demo == "pocket" else None,
        stepover_mm=args.stepover,
        floor_z=args.floor,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"\nreport: {args.out}")
    if not args.no_png:
        if _render(result, args.png):
            print(f"preview: {args.png}")
    if args.viewer:
        from antcam_rc4.ui.simulation_viewer import run_viewer

        timeline, viewer_tool = build_demo_timeline(
            demo_key=args.demo,
            tool_diameter_mm=args.tool_diameter if args.demo == "pocket" else None,
            base_cell_mm=args.base_cell,
            min_cell_mm=args.min_cell,
            layer_height_mm=args.layer_height,
            stepover_mm=args.stepover,
            floor_z=args.floor,
        )
        return run_viewer(timeline, viewer_tool, wireframe=args.wireframe)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
