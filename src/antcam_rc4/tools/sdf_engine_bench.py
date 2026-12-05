#!/usr/bin/env python3
"""Quantitative evaluation of the GPU SDF engine (plan step B, `PLAN_SDF_NEXT.md` §2).

Produces `docs/reports/simulation/SDF_ENGINE_BENCH.md` with four groups of measurements, all taken
on the real GPU path (`ui/sdf_gpu_viewer.py`, compute shader carving + per-pixel tracing):

1. **Scaling** — voxels, GPU memory, carving time and frame time at 0.2 / 0.15 / 0.1 / 0.075 mm.
2. **Iso-surface error** — zero level of the carved field vs `simulation/analytic.surface_z`
   (the exact reference for straight constant-Z passes), per tool kind, max and RMS in voxels.
3. **Sphere-tracing cost** — samples per pixel (mean / p95) and hit ratio, from debug mode 7.
4. **Robustness** — zero-length move, single stamp, tool wider than the feature, path re-entering
   the same pocket, stock at the grid edge.

The measurements use two debug modes of the fragment shader that exist for this purpose:
``u_debug == 7`` (iteration counter) and ``u_debug == 8`` (surface height at a batch of columns).
Probe points are addressed per pixel through ``u_probe`` / ``u_probe_du`` / ``u_probe_dv``, so one
64x64 render samples 4096 columns.

Needs a display with OpenGL 4.3+. Run from ``src/antcam_rc4``:

    .venv/bin/python tools/sdf_engine_bench.py
"""

from __future__ import annotations

import argparse
import datetime as dt
import platform
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from antcam_rc4.simulation import MotionKind, Move, RevolvedToolProfile, StockBounds
from antcam_rc4.simulation.analytic import surface_z
from antcam_rc4.simulation.sdf3d import SdfGrid, segment_array

PIXELS = (1180, 760)
RESOLUTIONS = (0.2, 0.15, 0.1, 0.075)
TOOLS = (
    RevolvedToolProfile("flat", 3.175),
    RevolvedToolProfile("ball", 6.0),
    RevolvedToolProfile("bull", 6.0, corner_radius_mm=1.5),
    RevolvedToolProfile("vbit", 6.0, v_angle_deg=60.0),
    RevolvedToolProfile("drill", 6.0, drill_point_angle_deg=118.0),
)
PASS_STOCK = StockBounds(0.0, 0.0, 40.0, 40.0, 10.0, 0.0)
PASS_MOVES = [Move(MotionKind.CUT, (8.0, 20.0, 5.0), (32.0, 20.0, 5.0), 800.0)]
GL_RENDERER, GL_VERSION, GL_VENDOR = 0x1F01, 0x1F02, 0x1F00


# --------------------------------------------------------------------------- measurement helpers
class Harness:
    """Creates viewers on demand and reads values back from the GPU."""

    def __init__(self, app) -> None:
        self._app = app
        self.orientation_checked = False
        self._flip_rows = False

    # -- lifecycle
    def viewer(self, stock, resolution, tool, primitives, *, carve=True):
        from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuViewer

        grid = SdfGrid(stock, resolution)
        viewer = SdfGpuViewer(grid, primitives, stock.top_z, tool)
        # The probe batches resize the widget to the sample count, so drop the 640x480 floor.
        viewer.setMinimumSize(0, 0)
        viewer.resize(*PIXELS)
        viewer.show()
        viewer.fit_view()
        self.pump()
        if viewer.error:
            raise RuntimeError(f"GL init failed: {viewer.error}")
        if carve:
            viewer.makeCurrent()
            viewer._init_sdf()
            total = int(primitives.shape[0])
            for start in range(0, total, 256):
                viewer._carve_range(start, min(256, total - start))
            gl = viewer._gl
            if gl is not None:
                gl.glFinish()
            viewer.doneCurrent()
            viewer._applied = total
        return viewer

    def close(self, viewer) -> None:
        viewer._debug_mode = None
        viewer._debug_probe = None
        viewer._debug_probe_grid = None
        viewer.close()
        self.pump()

    def pump(self, rounds: int = 5) -> None:
        for _ in range(rounds):
            self._app.processEvents()

    # -- timings
    def carve_ms(self, viewer, primitives, reps: int = 3) -> float:
        """Carve the whole primitive list, chunked like `paintGL`, and finish on the GPU."""
        gl = viewer._gl
        total = int(primitives.shape[0])
        viewer.makeCurrent()
        samples = []
        for _ in range(reps):
            viewer._init_sdf()
            gl.glFinish()
            start = time.perf_counter()
            for first in range(0, total, 256):
                viewer._carve_range(first, min(256, total - first))
            gl.glFinish()
            samples.append((time.perf_counter() - start) * 1e3)
        viewer.doneCurrent()
        return statistics.median(samples)

    def frame_ms(self, viewer, reps: int = 60) -> float:
        """Median time of one full-screen trace+shade pass, from the widget's own paint path."""
        gl = viewer._gl
        viewer.makeCurrent()
        for _ in range(5):
            viewer.paintGL()
        gl.glFinish()
        start = time.perf_counter()
        for _ in range(reps):
            viewer.paintGL()
        gl.glFinish()
        elapsed = (time.perf_counter() - start) * 1e3 / reps
        viewer.doneCurrent()
        return elapsed

    # -- readback
    def _raw_pixels(self, viewer) -> np.ndarray:
        """Copy of one frame, rows in image order, bytes in GL channel order (B, G, R, A).

        `grabFramebuffer` returns `Format_ARGB32_Premultiplied`, whose bytes are little-endian
        BGRA: index 0 is blue, 1 green, 2 red. The array is copied: the source buffer belongs to
        the QImage and is freed as soon as this call returns.
        """
        image = viewer.grabFramebuffer()
        if (image.width(), image.height()) != (viewer.width(), viewer.height()):
            raise RuntimeError(
                f"device pixel ratio {viewer.devicePixelRatioF()} is not supported by the probe grid "
                f"({image.width()}x{image.height()} for {viewer.width()}x{viewer.height()})"
            )
        raw = np.frombuffer(image.constBits(), dtype=np.uint8)
        return raw.reshape(image.height(), image.width(), 4).copy()

    def _pixels(self, viewer) -> np.ndarray:
        """One frame with row ``j`` = ``gl_FragCoord.y == j``, whatever the readback order is."""
        pixels = self._raw_pixels(viewer)
        return np.ascontiguousarray(pixels[::-1]) if self._flip_rows else pixels

    def probe_field(self, viewer, origin, steps, columns: int, rows: int) -> np.ndarray:
        """Carved field (mm) on a `columns x rows` batch of probe points (debug mode 5)."""
        viewer.resize(columns, rows)
        viewer._debug_mode = 5
        viewer._debug_probe = tuple(float(v) for v in origin)
        viewer._debug_probe_grid = (
            tuple(float(v) for v in steps[0]),
            tuple(float(v) for v in steps[1]),
        )
        pixels = self._pixels(viewer)
        viewer._debug_mode = None
        encoded = pixels[..., 2].astype(np.float64) + pixels[..., 1] / 255.0
        return (encoded / 255.0 - 0.5) * 40.0

    def probe_surface(self, grid: SdfGrid, viewer, origin, steps, columns: int, rows: int):
        """Top surface z (mm) at a `columns x rows` batch of columns (debug mode 8).

        Returns ``(z, hit)``; ``hit`` is False where no material was found below the probe height.
        """
        viewer.resize(columns, rows)
        viewer._debug_mode = 8
        viewer._debug_probe = tuple(float(v) for v in origin)
        viewer._debug_probe_grid = (
            tuple(float(v) for v in steps[0]),
            tuple(float(v) for v in steps[1]),
        )
        pixels = self._pixels(viewer)
        viewer._debug_mode = None
        frac = pixels[..., 2].astype(np.float64) + pixels[..., 1] / 255.0
        hit = pixels[..., 0] > 127
        lo, hi = grid.bounds.bottom_z, grid.bounds.top_z
        z = lo + (frac / 255.0) * (hi - lo)
        return np.where(hit, z, np.nan), hit

    def check_orientation(self, viewer, grid: SdfGrid) -> str:
        """Set `_flip_rows` so that row ``j`` of a readback is ``gl_FragCoord.y == j``.

        Probes are placed just above the stock floor, away from the other faces: there the material
        field is exactly ``-y``, so the first row of the image is either the first or the last probe
        and the two cases are two orders of magnitude apart.
        """
        columns, rows, step = 4, 16, 0.25
        origin = (
            0.5 * (grid.bounds.min_x + grid.bounds.max_x),
            grid.bounds.min_y + 0.5,
            0.5 * (grid.bounds.bottom_z + grid.bounds.top_z),
        )
        steps = ((0.0, 0.0, 0.0), (0.0, step, 0.0))
        viewer.resize(columns, rows)
        viewer._debug_mode = 5
        viewer._debug_probe = origin
        viewer._debug_probe_grid = steps
        pixels = self._raw_pixels(viewer)
        viewer._debug_mode = None
        encoded = pixels[..., 2].astype(np.float64) + pixels[..., 1] / 255.0
        field = (encoded / 255.0 - 0.5) * 40.0
        lowest = -float(origin[1])
        highest = -float(origin[1] + step * (rows - 1))
        first = float(field[0].mean())
        tolerance = 0.10
        if abs(first - lowest) <= tolerance:
            self._flip_rows = False
            verdict = "righe dal basso (`gl_FragCoord.y`)"
        elif abs(first - highest) <= tolerance:
            self._flip_rows = True
            verdict = "righe dall'alto: flip applicato in lettura"
        else:
            raise RuntimeError(f"unexpected readback orientation: first row field {first:.3f} mm")
        self.orientation_checked = True
        return verdict


# --------------------------------------------------------------------------- cases
@dataclass(frozen=True)
class Measure:
    """One carved state plus the exact surface heights expected at a few points."""

    key: str
    title: str
    stock: StockBounds
    tool: RevolvedToolProfile
    moves: list[Move]
    expected: tuple[tuple[float, float, float], ...]


def _robustness_cases() -> tuple[list[Measure], list[Move]]:
    stock = StockBounds(0.0, 0.0, 20.0, 20.0, 10.0, 0.0)
    probe = RevolvedToolProfile("flat", 3.0)
    ball = RevolvedToolProfile("ball", 6.0)
    wide = RevolvedToolProfile("ball", 12.0)
    raster = [Move(MotionKind.CUT, (4.0, y, 6.0), (16.0, y, 6.0), 800.0) for y in (6.0, 8.0, 10.0, 12.0, 14.0)]
    return [
        Measure(
            "zero_length",
            "mossa a lunghezza zero (scartata) + foratura + passata",
            stock,
            probe,
            [
                Move(MotionKind.CUT, (10.0, 10.0, 7.0), (10.0, 10.0, 7.0), 800.0),
                Move(MotionKind.PLUNGE, (5.0, 5.0, 10.0), (5.0, 5.0, 4.0), 300.0),
                Move(MotionKind.CUT, (2.0, 12.0, 7.0), (8.0, 12.0, 7.0), 800.0),
            ],
            ((5.0, 5.0, 4.0), (4.0, 12.0, 7.0), (10.0, 10.0, 10.0)),
        ),
        Measure(
            "single_stamp",
            "un solo timbro (foratura con ball Ø6)",
            stock,
            ball,
            [Move(MotionKind.PLUNGE, (10.0, 10.0, 10.0), (10.0, 10.0, 6.0), 300.0)],
            ((10.0, 10.0, 6.0), (10.0, 16.0, 10.0)),
        ),
        Measure(
            "wider_tool",
            "utensile più largo della feature (ball Ø12 su tacca 4 mm)",
            stock,
            wide,
            [Move(MotionKind.CUT, (4.0, 10.0, 8.0), (16.0, 10.0, 8.0), 800.0)],
            ((10.0, 10.0, 8.0), (10.0, 12.0, 8.343), (10.0, 17.0, 10.0)),
        ),
        Measure(
            "deep_pocket",
            "tasca più profonda del corpo utensile (bull Ø6 r1.5, 6 mm)",
            stock,
            RevolvedToolProfile("bull", 6.0, corner_radius_mm=1.5),
            [
                Move(MotionKind.CUT, (5.0, 6.0, 4.0), (15.0, 6.0, 4.0), 800.0),
                Move(MotionKind.CUT, (5.0, 8.0, 4.0), (15.0, 8.0, 4.0), 800.0),
                Move(MotionKind.CUT, (5.0, 10.0, 4.0), (15.0, 10.0, 4.0), 800.0),
                Move(MotionKind.CUT, (5.0, 12.0, 4.0), (15.0, 12.0, 4.0), 800.0),
                Move(MotionKind.CUT, (5.0, 14.0, 4.0), (15.0, 14.0, 4.0), 800.0),
            ],
            ((10.0, 6.0, 4.0), (10.0, 10.0, 4.0), (10.0, 16.0, 4.086), (2.0, 2.0, 10.0)),
        ),
        Measure(
            "edge_stock",
            "percorso sul bordo della griglia",
            stock,
            probe,
            [
                Move(MotionKind.CUT, (0.4, 0.4, 6.0), (19.6, 0.4, 6.0), 800.0),
                Move(MotionKind.CUT, (0.4, 0.4, 6.0), (0.4, 19.6, 6.0), 800.0),
            ],
            ((10.0, 0.4, 6.0), (0.4, 10.0, 6.0), (19.6, 19.6, 10.0)),
        ),
    ], raster


# --------------------------------------------------------------------------- sections
def section_scaling(harness: Harness, report: list[str]) -> dict[str, float]:
    from antcam_rc4.simulation.demo import demo_session

    stock, _, _, tool, moves = demo_session(demo_key="pocket", backend_name="heightfield")
    primitives = segment_array(moves, chunk_mm=1.0)
    report += [
        "## 1. Scalabilità",
        "",
        f"Tasca `pocket` (utensile {tool.kind} Ø{tool.diameter_mm:g} mm, {len(primitives)} primitive), "
        f"finestra {PIXELS[0]}×{PIXELS[1]}, stessa inquadratura per tutte le risoluzioni.",
        "",
        "| Risoluzione | Voxel | Memoria GPU | Carving | Frame | Frame (Mpixel/s) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    summary: dict[str, float] = {}
    for resolution in RESOLUTIONS:
        viewer = harness.viewer(stock, resolution, tool, primitives)
        grid = viewer._grid
        voxels = int(grid.nx) * int(grid.ny) * int(grid.nz)
        bytes_gpu = voxels * 4
        carve = harness.carve_ms(viewer, primitives)
        frame = harness.frame_ms(viewer)
        summary[f"{resolution}"] = carve
        report.append(
            f"| {resolution:.3f} mm | {voxels / 1e6:.1f} M | {bytes_gpu / 1e6:.0f} MB | "
            f"{carve:.1f} ms | {frame:.2f} ms | {(PIXELS[0] * PIXELS[1] / 1e6) / (frame / 1e3):.0f} |"
        )
        harness.close(viewer)
    report.append("")
    return summary


def section_error(harness: Harness, report: list[str]) -> None:
    report += [
        "## 2. Errore dell'iso-superficie vs riferimento analitico",
        "",
        "Passata singola a Z costante (`y = 20`, `x` 8 → 32 mm, punta a 5 mm) su stock "
        f"{PASS_STOCK.width_x:g}×{PASS_STOCK.width_y:g}×{PASS_STOCK.height_z:g} mm: tasca da 5 mm, "
        "più profonda del corpo di ball/bull/drill, così una superficie che 'chiude' la tasca "
        "viene misurata come errore. Riferimento esatto `simulation/analytic.surface_z`, 96×96 "
        "colonne (passo 0,42 mm) sulla superficie lavorata.",
        "",
        "| Tipo | Risoluzione | Colonne | max | RMS | max (voxel) | RMS (voxel) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    columns = 96
    step = PASS_STOCK.width_x / columns
    for resolution in (0.15, 0.075):
        primitives = segment_array(PASS_MOVES, chunk_mm=1.0)
        for tool in TOOLS:
            viewer = harness.viewer(PASS_STOCK, resolution, tool, primitives)
            grid = viewer._grid
            origin = (4.0, 4.0, PASS_STOCK.top_z + grid.margin_mm * 0.5)
            z, hit = harness.probe_surface(grid, viewer, origin, ((step, 0.0, 0.0), (0.0, step, 0.0)), columns, columns)
            xs = origin[0] + step * np.arange(columns)[None, :]
            ys = origin[1] + step * np.arange(columns)[:, None]
            want = surface_z(np.broadcast_to(xs, z.shape), np.broadcast_to(ys, z.shape), PASS_MOVES, tool, top_z=10.0)
            cut = want < PASS_STOCK.top_z - 1e-9
            valid = hit & cut & np.isfinite(z)
            error = np.where(valid, z - want, np.nan)
            values = error[np.isfinite(error)]
            peak = float(np.abs(values).max()) if values.size else float("nan")
            rms = float(np.sqrt((values**2).mean())) if values.size else float("nan")
            report.append(
                f"| {tool.kind} | {resolution:.3f} mm | {values.size} | {peak * 1e3:.1f} µm | "
                f"{rms * 1e3:.1f} µm | {peak / resolution:.2f} | {rms / resolution:.2f} |"
            )
            harness.close(viewer)
    report.append("")


def section_tracing(harness: Harness, report: list[str]) -> None:
    from antcam_rc4.simulation.demo import demo_session

    report += [
        "## 3. Costo dello sphere tracing",
        "",
        "Modalità debug 7: campioni per pixel (media e p95 sui soli pixel che colpiscono la "
        "superficie) e percentuale di pixel con hit, alla risoluzione indicata.",
        "",
        "| Demo | Risoluzione | Primitive | Hit | Campioni medi | p95 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for resolution in (0.15, 0.075):
        for key in ("pocket", "vbit", "ball", "bull", "drill"):
            stock, _, _, tool, moves = demo_session(demo_key=key, backend_name="heightfield")
            primitives = segment_array(moves, chunk_mm=1.0)
            viewer = harness.viewer(stock, resolution, tool, primitives)
            viewer._debug_mode = 7
            pixels = harness._pixels(viewer)
            viewer._debug_mode = None
            steps = pixels[..., 2].astype(np.float64) / 255.0 * 512.0
            hit = pixels[..., 1] > 127
            used = steps[hit]
            if used.size:
                mean = float(used.mean())
                p95 = float(np.percentile(used, 95))
            else:
                mean = p95 = float("nan")
            report.append(
                f"| {key} | {resolution:.3f} mm | {len(primitives)} | {hit.mean() * 1e2:.1f} % | "
                f"{mean:.1f} | {p95:.1f} |"
            )
            harness.close(viewer)
    report.append("")


def section_robustness(harness: Harness, report: list[str], raster: list[Move]) -> None:
    report += [
        "## 4. Robustezza",
        "",
        "Per ogni caso: carve completa a 0,15 mm, poi 64×64 colonne di superficie (passo 0,25 mm) per "
        "contare i buchi del campo, e una sonda per ogni quota attesa. Le quote attese sono calcolate a "
        "mano dal profilo dell'utensile: `analytic.surface_z` non vale qui, modella solo passate a Z "
        "costante (una foratura ha la punta alla fine della mossa, non all'inizio).",
        "",
        "| Caso | Colonne | NaN | (punto) atteso | GPU | esito |",
        "|---|---:|---:|---|---:|---|",
    ]
    cases, _ = _robustness_cases()
    for case in cases:
        primitives = segment_array(case.moves, chunk_mm=1.0)
        viewer = harness.viewer(case.stock, 0.15, case.tool, primitives)
        grid = viewer._grid
        columns = 64
        step = 0.25
        origin = (2.0, 2.0, case.stock.top_z + grid.margin_mm * 0.5)
        z, _hit = harness.probe_surface(grid, viewer, origin, ((step, 0.0, 0.0), (0.0, step, 0.0)), columns, columns)
        nan = int(np.isnan(z).sum())
        tolerance = 2.0 * grid.resolution_mm if case.tool.kind != "flat" else 1.0 * grid.resolution_mm
        worst = 0.0
        detail = []
        for px, py, want in case.expected:
            got, ok_hit = harness.probe_surface(
                grid, viewer, (px, py, case.stock.top_z + grid.margin_mm * 0.5), ((0.0, 0.0, 0.0),) * 2, 1, 1
            )
            value = float(got.ravel()[0])
            error = abs(value - want) if bool(ok_hit.ravel()[0]) else float("inf")
            worst = max(worst, error)
            detail.append(f"({px:g}, {py:g}) {want:.2f} → {value:.3f}")
        ok = nan == 0 and worst <= tolerance
        report.append(
            f"| {case.title} | {columns * columns} | {nan} | {'; '.join(detail)} | "
            f"{worst:.3f} mm (tol {tolerance:.2f}) | {'OK' if ok else 'FAIL'} |"
        )
        harness.close(viewer)

    # Re-entry: machining the same pocket twice must not change the resulting surface.
    stock = StockBounds(0.0, 0.0, 20.0, 20.0, 10.0, 0.0)
    tool = RevolvedToolProfile("flat", 3.0)
    columns = 64
    step = 0.25  # stays inside the stock: outside the grid there is no material to find
    surfaces = []
    for moves in (raster, raster + raster):
        primitives = segment_array(moves, chunk_mm=1.0)
        viewer = harness.viewer(stock, 0.15, tool, primitives)
        grid = viewer._grid
        origin = (2.0, 2.0, stock.top_z + grid.margin_mm * 0.5)
        z, _hit = harness.probe_surface(grid, viewer, origin, ((step, 0.0, 0.0), (0.0, step, 0.0)), columns, columns)
        surfaces.append(z)
        harness.close(viewer)
    delta = float(np.nanmax(np.abs(surfaces[0] - surfaces[1])))
    report.append(
        f"| rientro nella stessa tasca (2 passate vs 1) | {columns * columns} | "
        f"{int(np.isnan(surfaces[0]).sum() + np.isnan(surfaces[1]).sum())} | {delta:.4f} mm | "
        f"{'OK' if delta <= 1e-2 else 'FAIL'} |"
    )
    report.append("")


def environment(harness: Harness, viewer, orientation: str) -> list[str]:
    gl = viewer._gl
    strings = {}
    for name, value in (("vendor", GL_VENDOR), ("renderer", GL_RENDERER), ("version", GL_VERSION)):
        raw = getattr(gl, "glGetString", lambda _code: None)(value)
        strings[name] = raw.decode() if isinstance(raw, (bytes, bytearray)) else str(raw or "n/d")
    return [
        "## 0. Ambiente",
        "",
        "| Voce | Valore |",
        "|---|---|",
        f"| Data | {dt.date.today().isoformat()} |",
        f"| GPU | {strings['renderer']} ({strings['vendor']}) |",
        f"| OpenGL | {strings['version']} |",
        f"| Driver / OS | {platform.platform()} |",
        f"| Finestra | {PIXELS[0]}×{PIXELS[1]} px |",
        f"| Readback delle sonde | {orientation} |",
        "",
    ]


# --------------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AntCAM GPU SDF engine benchmark (plan step B)")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("docs/reports/simulation/SDF_ENGINE_BENCH.md"),
        help="markdown report to write",
    )
    parser.add_argument("--pixels", default="1180x760", help="viewport size for the timings")
    args = parser.parse_args(argv)

    global PIXELS
    width, height = args.pixels.lower().split("x")
    PIXELS = (int(width), int(height))

    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    fmt = QSurfaceFormat()
    fmt.setVersion(4, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)

    app = QApplication.instance() or QApplication(sys.argv)
    harness = Harness(app)
    cases, raster = _robustness_cases()

    # A throwaway viewer for the environment strings and the readback orientation check.
    probe_stock = StockBounds(0.0, 0.0, 20.0, 20.0, 10.0, 0.0)
    primitives = segment_array(raster, chunk_mm=1.0)
    reference = harness.viewer(probe_stock, 0.15, RevolvedToolProfile("flat", 3.0), primitives, carve=False)
    orientation = harness.check_orientation(reference, reference._grid)
    report = environment(harness, reference, orientation)
    harness.close(reference)

    section_scaling(harness, report)
    section_error(harness, report)
    section_tracing(harness, report)
    section_robustness(harness, report, raster)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    text = "# Motore SDF su GPU — valutazione quantitativa\n\n"
    text += (
        "> Generato da `tools/sdf_engine_bench.py` (piano: `docs/PLAN_SDF_NEXT.md` §2). Non modificare a "
        "mano: rilancia lo strumento.\n\n"
    )
    text += "\n".join(report).rstrip() + "\n"
    args.out.write_text(text, encoding="utf-8")
    print(f"report: {args.out} ({len(text)} byte)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
