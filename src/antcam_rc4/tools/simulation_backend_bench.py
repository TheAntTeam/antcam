#!/usr/bin/env python3
"""Compare the registered material-simulation backends on the same jobs (input to ADR-002).

For every job and backend it measures setup and run time, removed volume and its error against
an independent reference, element count, peak Python/numpy memory and determinism. The UI
timeline (playback frames) is timed separately.

References: the flat pocket uses the exact swept area (Shapely union of the swept discs at high
resolution) × depth; the other jobs use a heightfield at 0.02 mm (converged reference).

    uv run python tools/simulation_backend_bench.py --out docs/reports/simulation/BACKEND_BENCH.md
"""

from __future__ import annotations

import argparse
import math
import time
import tracemalloc
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from shapely.geometry import LineString
from shapely.ops import unary_union

from antcam_rc4.simulation.backends.heightfield import HeightfieldBackend, HeightfieldSettings
from antcam_rc4.simulation.contracts import MotionKind, Move, SimulationBackend, StockBounds
from antcam_rc4.simulation.demo import demo_graph, demo_moves
from antcam_rc4.simulation.experimental.feature_mesh import FeatureMeshSettings
from antcam_rc4.simulation.experimental.prism_mesh import PrismMeshBackend
from antcam_rc4.simulation.experimental.smooth_columns import SmoothColumnsBackend, SmoothColumnsSettings
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.runner import simulate
from antcam_rc4.simulation.timeline import SimulationTimeline

STOCK = StockBounds(0.0, 0.0, 60.0, 40.0, 10.0, 0.0)
SLOW_S = 20.0


def _fmt(value: float, digits: int) -> str:
    return "n.m." if math.isnan(value) else f"{value:.{digits}f}"


@dataclass(frozen=True)
class Job:
    key: str
    description: str
    tool: RevolvedToolProfile
    moves: tuple[Move, ...]
    exact_volume_mm3: float | None = None


def _jobs() -> list[Job]:
    flat = RevolvedToolProfile("flat", 3.175, center_cutting=True, plunge_capable=True)
    pocket = tuple(demo_moves("pocket"))
    swept = unary_union([LineString([m.start[:2], m.end[:2]]).buffer(flat.radius_mm, quad_segs=512) for m in pocket])
    ramp = (
        Move(MotionKind.CUT, (10.0, 20.0, 10.0), (40.0, 20.0, 7.0), 600.0),
        Move(MotionKind.CUT, (40.0, 20.0, 7.0), (40.0, 30.0, 7.0), 600.0),
    )
    drill = RevolvedToolProfile("drill", 3.0, center_cutting=True, plunge_capable=True)
    holes = tuple(
        Move(MotionKind.PLUNGE, (x, y, 10.0), (x, y, 4.0), 200.0) for x in (15.0, 30.0, 45.0) for y in (12.0, 28.0)
    )
    return [
        Job("pocket", "raster pocket, flat Ø3.175, 4 mm deep", flat, pocket, swept.area * (STOCK.top_z - 6.0)),
        Job(
            "vbit",
            "star engraving, V-bit 30°, 3.5 mm deep",
            RevolvedToolProfile("vbit", 6.0, v_angle_deg=30.0),
            tuple(demo_moves("vbit")),
        ),  # fmt: skip
        Job(
            "ball",
            "parallel passes, ball Ø12, varying depth",
            RevolvedToolProfile("ball", 12.0),
            tuple(demo_moves("ball")),
        ),  # fmt: skip
        Job("ramp", "3D ramp 10→7 mm then flat pass, flat Ø3.175", flat, ramp),
        Job("drill", "6 plunges 6 mm deep, drill Ø3 118°", drill, holes),
    ]


Factory = Callable[[Job], SimulationBackend]


def _heightfield(resolution: float) -> Factory:
    return lambda job: HeightfieldBackend(STOCK, HeightfieldSettings(resolution_mm=resolution))


def _smooth(job: Job) -> SimulationBackend:
    settings = SmoothColumnsSettings(base_cell_mm=10.0, fine_cell_mm=0.5, fine_margin_mm=0.5)
    return SmoothColumnsBackend.from_moves(STOCK, job.moves, job.tool, settings)


def _prism(job: Job) -> SimulationBackend:
    graph = demo_graph("pocket" if job.key == "pocket" else "none")
    settings = FeatureMeshSettings(base_cell_mm=10.0, min_cell_mm=0.5, layer_height_mm=0.5)
    return PrismMeshBackend.from_feature_graph(graph, STOCK, settings, moves=job.moves, tool=job.tool)


BACKENDS: dict[str, Factory] = {
    "heightfield 0.25": _heightfield(0.25),
    "heightfield 0.10": _heightfield(0.10),
    "smooth_columns": _smooth,
    "prism_mesh": _prism,
}


def _elements(backend: SimulationBackend) -> int:
    if isinstance(backend, HeightfieldBackend):
        return backend.shape[0] * backend.shape[1]
    if isinstance(backend, SmoothColumnsBackend):
        return len(backend.columns)
    if isinstance(backend, PrismMeshBackend):
        return sum(len(layer.prisms) for layer in backend.layers)
    return 0


def _reference(job: Job) -> float:
    if job.exact_volume_mm3 is not None:
        return job.exact_volume_mm3
    backend = HeightfieldBackend(STOCK, HeightfieldSettings(resolution_mm=0.02, max_cells=10_000_000))
    return simulate(backend, job.moves, job.tool, collect_engagement=False).removal.removed_volume_mm3


def _run(factory: Factory, job: Job) -> dict[str, float | int | str]:
    started = time.perf_counter()
    backend = factory(job)
    setup = time.perf_counter() - started
    started = time.perf_counter()
    result = simulate(backend, job.moves, job.tool)
    run = time.perf_counter() - started
    return {
        "setup_s": setup,
        "run_s": run,
        "removed": result.removal.removed_volume_mm3,
        "elements": _elements(backend),
        "fingerprint": result.fingerprint,
        "collisions": len(result.collisions),
    }


def _peak_mb(factory: Factory, job: Job) -> float:
    tracemalloc.start()
    backend = factory(job)
    simulate(backend, job.moves, job.tool)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return peak / 1e6


def _timeline_s(factory: Factory, job: Job) -> tuple[float, int]:
    backend = factory(job)
    started = time.perf_counter()
    timeline = SimulationTimeline.build(backend, job.moves, job.tool, step_mm=2.0)
    return time.perf_counter() - started, len(timeline.frames)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--skip", nargs="*", default=(), help="backend names to skip")
    parser.add_argument(
        "--full-slow",
        action="store_true",
        help="also measure memory, determinism and timeline for slow backends (prism_mesh: hours)",
    )
    args = parser.parse_args()

    lines = [
        f"Stock {STOCK.width_x:g}×{STOCK.width_y:g}×{STOCK.height_z:g} mm. Tempi in secondi; errore volume "
        "rispetto al riferimento; memoria = picco Python/numpy (tracemalloc); timeline = playback a passo 2 mm.",
        "",
        "| Job | Backend | Setup s | Run s | Volume mm³ | Errore | Elementi | Picco MB | Timeline s (frame) "
        "| Deterministico |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for job in _jobs():
        reference = _reference(job)
        lines.append(f"| **{job.key}** | riferimento | | | {reference:,.1f} | | | | | |")
        for name, factory in BACKENDS.items():
            if name in args.skip:
                continue
            try:
                first = _run(factory, job)
                slow = float(first["setup_s"]) + float(first["run_s"]) > SLOW_S and not args.full_slow
                second = first if slow else _run(factory, job)
                peak = math.nan if slow else _peak_mb(factory, job)
                timeline, frames = (math.nan, 0) if slow else _timeline_s(factory, job)
            except Exception as exc:  # noqa: BLE001 - reported in the table
                lines.append(f"| {job.key} | {name} | errore: {type(exc).__name__}: {exc} |||||||||")
                continue
            removed = float(first["removed"])
            error = (removed - reference) / reference * 100.0 if reference else math.nan
            deterministic = "sì" if first["fingerprint"] == second["fingerprint"] else "**no**"
            if slow:
                deterministic = "n.m."
            lines.append(
                f"| {job.key} | {name} | {first['setup_s']:.3f} | {first['run_s']:.3f} | {removed:,.1f} | "
                f"{error:+.2f}% | {int(first['elements']):,} | {_fmt(peak, 1)} | {_fmt(timeline, 2)} ({frames}) "
                f"| {deterministic} |"
            )
        print(f"{job.key}: done", flush=True)
    lines.append("")
    lines.append(
        f"n.m. = non misurato: il backend supera {SLOW_S:g} s per una singola simulazione; memoria, determinismo e "
        "timeline richiedono `--full-slow`."
    )
    text = "\n".join(lines) + "\n"
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
