#!/usr/bin/env python3
"""CPU/GPU parity for the **brick** path (plan `PLAN_SDF_GPU_NARROW_BAND.md`, milestone M2).

The narrow band is packed into an atlas on the CPU (`simulation/brick_atlas.py`) and uploaded to the
GPU, where the fragment shader reads it through the `u_brick` branch of `cell_sdf`. This tool asks the
GPU for the field at a set of probe points (debug mode 5 of the viewer encodes the value in 16-bit fixed
point, as `tools/sdf_parity.py` does for the dense engine) and compares it with `BrickAtlas.sample`,
which is the reference the shader was translated from.

Tolerance: the debug encode only resolves `40 / 255 ≈ 0,16 mm` per step, so the default `--tolerance`
is 0,2 mm — it measures the *translation*, not the field's accuracy (that is `tests/test_banded.py`).

From `src/antcam_rc4`:

    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/sdf_brick_parity.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from antcam_rc4.simulation.banded import BAND, BandedGrid
from antcam_rc4.simulation.brick_atlas import build_atlas
from antcam_rc4.simulation.contracts import MotionKind, Move, StockBounds
from antcam_rc4.simulation.profiles import RevolvedToolProfile

STOCK = StockBounds(0.0, 0.0, 20.0, 16.0, 10.0, 0.0)
TOOL = RevolvedToolProfile("flat", 8.0, flute_length_mm=20.0)
MOVES = (
    Move(MotionKind.CUT, (6.0, 6.0, 6.0), (14.0, 6.0, 6.0), 600.0),
    Move(MotionKind.CUT, (14.0, 6.0, 4.0), (6.0, 6.0, 4.0), 600.0),
    Move(MotionKind.CUT, (6.0, 10.0, 5.0), (14.0, 10.0, 5.0), 600.0),
)


def _decode(pixel: np.ndarray) -> float:
    """Undo `encode_dist` of the viewer: two channels, 16-bit fixed point over ±20 mm."""
    encoded = float(pixel[0]) + float(pixel[1]) / 255.0
    return (encoded / 255.0 - 0.5) * 40.0


def main() -> int:
    parser = argparse.ArgumentParser(description="CPU/GPU parity for the narrow-band brick path")
    parser.add_argument("--resolution", type=float, default=0.2)
    parser.add_argument("--probes", type=int, default=40)
    parser.add_argument("--tolerance", type=float, default=0.2)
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

    grid = BandedGrid(STOCK, args.resolution)
    grid.carve_segments(MOVES, TOOL, chunk_mm=1.0)
    atlas = build_atlas(grid)
    band = int(np.count_nonzero(grid.state.reshape(-1) == BAND))
    print(
        f"grid {grid.nx}x{grid.ny}x{grid.nz} at {grid.resolution_mm:g} mm, {band} band bricks, "
        f"atlas {atlas.allocated_bytes / 1e6:.2f} MB (dense {atlas.dense_bytes / 1e6:.0f} MB)"
    )

    viewer = SdfGpuViewer(grid, np.zeros((0, 5), dtype=np.float32), STOCK.top_z, TOOL, atlas=atlas)
    viewer.resize(64, 64)
    viewer.show()
    for _ in range(10):
        app.processEvents()
    if viewer.error:
        print(f"GL error: {viewer.error}")
        return 1

    rng = np.random.default_rng(7)
    candidates = np.column_stack(
        (
            rng.uniform(4.0, 16.0, args.probes * 6),
            rng.uniform(2.0, 14.0, args.probes * 6),
            rng.uniform(2.0, 10.0, args.probes * 6),
        )
    )
    reference = atlas.sample(candidates)
    # Probe where the band has real values (a saturated air brick would make the test trivial).
    probes = candidates[np.abs(reference) <= 1.5 * grid.band_mm][: args.probes]
    if probes.shape[0] == 0:
        print("no probe landed in the band: raise --probes")
        return 1
    expected = atlas.sample(probes)

    worst = 0.0
    worst_point = (0.0, 0.0, 0.0, 0.0, 0.0)
    viewer._debug_mode = 5
    for point, cpu in zip(probes, expected, strict=True):
        viewer._debug_probe = (float(point[0]), float(point[1]), float(point[2]))
        app.processEvents()
        viewer.grabFramebuffer().save("/tmp/sdf_brick_parity_probe.png")
        pixel = np.asarray(Image.open("/tmp/sdf_brick_parity_probe.png").convert("RGB"))[0, 0].astype(np.float64)
        gpu = _decode(pixel)
        if abs(gpu - float(cpu)) > worst:
            worst = abs(gpu - float(cpu))
            worst_point = (float(point[0]), float(point[1]), float(point[2]), gpu, float(cpu))
    viewer._debug_probe = None
    viewer._debug_mode = None
    viewer.close()
    for _ in range(3):
        app.processEvents()

    status = "OK" if worst <= args.tolerance else "FAIL"
    print(f"brick parity: n={len(probes)} max|d|={worst:.4f} mm (tol {args.tolerance:.2f}) {status}")
    x, y, z, gpu_w, cpu_w = worst_point
    print(f"  worst at ({x:.2f}, {y:.2f}, {z:.2f}): gpu={gpu_w:.3f} cpu={cpu_w:.3f}")
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
