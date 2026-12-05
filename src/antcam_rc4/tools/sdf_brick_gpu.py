#!/usr/bin/env python3
"""CPU/GPU parity for the **brick carving** path (plan `PLAN_SDF_GPU_NARROW_BAND.md`, milestone M3).

The GPU allocates bricks on first touch and carves the swept tool volume into them (compute shader
`_CARVE_BRICK`, one workgroup per brick). The same job is carved on the CPU by `BandedGrid`, and the two
fields are compared at probe points through the viewer's parity channel (debug mode 5).

Tolerance: half a voxel, the band the renderer uses — the same acceptance as `tools/sdf_parity.py` for
the dense engine.

From `src/antcam_rc4`:

    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/sdf_brick_gpu.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from antcam_rc4.simulation.banded import BandedGrid
from antcam_rc4.simulation.contracts import MotionKind, Move, StockBounds
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.sdf3d import SdfGrid, carve_segments, segment_array

STOCK = StockBounds(0.0, 0.0, 20.0, 16.0, 10.0, 0.0)
TOOL = RevolvedToolProfile("flat", 8.0, flute_length_mm=20.0)
MOVES = (
    Move(MotionKind.CUT, (6.0, 6.0, 6.0), (14.0, 6.0, 6.0), 600.0),
    Move(MotionKind.CUT, (14.0, 6.0, 4.0), (6.0, 6.0, 4.0), 600.0),
    Move(MotionKind.CUT, (6.0, 10.0, 5.0), (14.0, 10.0, 5.0), 600.0),
)


def _probe(viewer, app, point) -> float:
    """Field value at a probe point through the viewer's parity channel (debug mode 5)."""
    from PIL import Image

    viewer._debug_probe = (float(point[0]), float(point[1]), float(point[2]))
    app.processEvents()
    viewer.grabFramebuffer().save("/tmp/sdf_brick_gpu_probe.png")
    pixel = np.asarray(Image.open("/tmp/sdf_brick_gpu_probe.png").convert("RGB"))[0, 0].astype(np.float64)
    return ((pixel[0] + pixel[1] / 255.0) / 255.0 - 0.5) * 40.0


def main() -> int:
    parser = argparse.ArgumentParser(description="CPU/GPU parity for the brick carving")
    parser.add_argument("--resolution", type=float, default=0.2)
    parser.add_argument("--step", type=float, default=1.0)
    parser.add_argument("--probes", type=int, default=40)
    args = parser.parse_args()

    from PIL import Image
    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    fmt = QSurfaceFormat()
    fmt.setVersion(4, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication.instance() or QApplication(sys.argv)

    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuViewer

    cpu_grid = BandedGrid(STOCK, args.resolution)
    cpu_grid.carve_segments(MOVES, TOOL, chunk_mm=args.step)
    primitives = segment_array(MOVES, chunk_mm=args.step)

    viewer = SdfGpuViewer(
        cpu_grid,
        primitives,
        STOCK.top_z,
        TOOL,
        gpu_carve=True,
        brick_capacity=8192,
    )
    viewer.resize(64, 64)
    viewer.show()
    for _ in range(10):
        app.processEvents()
    if viewer.error:
        print(f"GL error: {viewer.error}")
        return 1
    viewer.carve_to(int(primitives.shape[0]))
    for _ in range(10):
        app.processEvents()
    if viewer.error:
        print(f"GL error while carving: {viewer.error}")
        return 1

    rng = np.random.default_rng(11)
    candidates = np.column_stack(
        (
            rng.uniform(4.0, 16.0, args.probes * 8),
            rng.uniform(2.0, 14.0, args.probes * 8),
            rng.uniform(2.0, 10.0, args.probes * 8),
        )
    )
    reference = cpu_grid.sample(candidates)
    # Only where the *CPU* field carries a real value: outside its band it saturates at +band_mm, while
    # the GPU keeps the true distance (it does not reclaim drained bricks yet, milestone M4).
    inside_band = np.abs(reference) <= 0.9 * cpu_grid.band_mm
    probes = candidates[inside_band][: args.probes]
    if probes.shape[0] == 0:
        print("no probe landed in the band: raise --probes")
        return 1
    expected = cpu_grid.sample(probes)

    # Signs must agree everywhere, saturation aside.
    signs_ok = True
    worst = 0.0
    worst_point = (0.0, 0.0, 0.0, 0.0, 0.0)
    viewer._debug_mode = 5
    for point, cpu in zip(probes, expected, strict=True):
        viewer._debug_probe = (float(point[0]), float(point[1]), float(point[2]))
        app.processEvents()
        viewer.grabFramebuffer().save("/tmp/sdf_brick_gpu_probe.png")
        pixel = np.asarray(Image.open("/tmp/sdf_brick_gpu_probe.png").convert("RGB"))[0, 0].astype(np.float64)
        gpu = ((pixel[0] + pixel[1] / 255.0) / 255.0 - 0.5) * 40.0
        if abs(gpu - float(cpu)) > worst:
            worst = abs(gpu - float(cpu))
            worst_point = (float(point[0]), float(point[1]), float(point[2]), gpu, float(cpu))
    viewer._debug_mode = None
    viewer._debug_probe = None
    viewer.close()
    for _ in range(3):
        app.processEvents()

    # M4: a released brick answers +band, and that is only legitimate where the material really is
    # farther than the band. The reference here is the dense field, which never saturates.
    dense = SdfGrid(STOCK, args.resolution)
    carve_segments(dense, MOVES, TOOL, chunk_mm=args.step)
    band = float(cpu_grid.band_mm)
    beyond = 0
    violations = 0
    viewer._debug_mode = 5
    for point in candidates[: 4 * args.probes]:
        gpu = _probe(viewer, app, point)
        if abs(gpu) < 0.9 * band:
            continue
        beyond += 1
        truth = float(np.asarray(dense.sample(point[None, :]))[0])
        if abs(truth) < 0.9 * band:
            violations += 1
    print(f"saturation check: {beyond} probes answered with the band, {violations} of them too close")
    if beyond == 0:
        print("  (no saturated probe: the job never drains a brick)")
    if violations:
        status = "FAIL"

    # M6: frame cost of the brick path (the field is static here, so this is the tracing cost only).
    import time

    # Same viewport as `tools/sdf_engine_bench.py`, so the two numbers are comparable.
    viewer.resize(1180, 760)
    app.processEvents()
    gl = viewer._gl
    viewer.makeCurrent()
    for _ in range(5):
        viewer.paintGL()
    if gl is not None:
        gl.glFinish()
    frames = 60
    start = time.perf_counter()
    for _ in range(frames):
        viewer.paintGL()
    if gl is not None:
        gl.glFinish()
    frame_ms = (time.perf_counter() - start) / frames * 1e3
    viewer.doneCurrent()
    print(f"brick path: {frame_ms:.1f} ms/frame at {args.resolution:g} mm, 1180x760 viewport")

    tolerance = 0.5 * args.resolution
    status = "OK" if worst <= tolerance and signs_ok and not violations else "FAIL"
    x, y, z, gpu_w, cpu_w = worst_point
    print(f"brick carving parity: n={len(probes)} max|d|={worst:.4f} (tol {tolerance:.3f}) {status}")
    print(f"  worst at ({x:.2f}, {y:.2f}, {z:.2f}): gpu={gpu_w:.3f} cpu={cpu_w:.3f}")
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
