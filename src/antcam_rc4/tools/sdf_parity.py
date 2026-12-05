#!/usr/bin/env python3
"""CPU/GPU parity check for the SDF tool profiles (plan step A, acceptance A4.1).

Builds one stamp per tool kind on a small grid, carves it on the GPU and samples the resulting
field at a set of probe points (debug mode 5 encodes the field as 16-bit fixed point in one pixel),
comparing it with the CPU reference ``simulation.sdf3d.tool_sdf``.

Needs a display (OpenGL 4.3+): run from ``src/antcam_rc4``:

    .venv/bin/python tools/sdf_parity.py
"""

from __future__ import annotations

import sys

import numpy as np

from antcam_rc4.simulation.contracts import StockBounds
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.sdf3d import SdfGrid, box_sdf, tool_sdf

TOOLS = [
    RevolvedToolProfile("flat", 6.0),
    RevolvedToolProfile("ball", 6.0),
    RevolvedToolProfile("bull", 6.0, corner_radius_mm=1.5),
    RevolvedToolProfile("vbit", 6.0, v_angle_deg=60.0),
    RevolvedToolProfile("drill", 6.0, drill_point_angle_deg=118.0),
]

STOCK = StockBounds(0.0, 0.0, 20.0, 20.0, 10.0, 0.0)
TIP_Z = 7.0
RESOLUTION = 0.15


def main() -> int:
    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    fmt = QSurfaceFormat()
    fmt.setVersion(4, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)

    app = QApplication.instance() or QApplication(sys.argv)

    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuViewer

    rng = np.random.default_rng(0)
    failures = 0
    for tool in TOOLS:
        grid = SdfGrid(STOCK, RESOLUTION)
        segment = np.array([[10.0, 10.0, 10.0, 10.0, TIP_Z]], dtype=np.float32)
        viewer = SdfGpuViewer(grid, segment, STOCK.top_z, tool)
        viewer.resize(64, 64)
        viewer.show()
        for _ in range(10):
            app.processEvents()
        viewer.carve_to(1)
        for _ in range(10):
            app.processEvents()
        if viewer.error:
            print(f"{tool.kind}: GL error {viewer.error}")
            return 1

        # The grid stores an exact field near the surface (that is what the renderer and the
        # verification read) and only a bound deep inside, so parity is checked in the narrow band.
        candidates = np.column_stack(
            (
                10.0 + rng.uniform(-4.0, 4.0, 400),
                10.0 + rng.uniform(-4.0, 4.0, 400),
                rng.uniform(TIP_Z - 0.5, STOCK.top_z + 0.5, 400),
            )
        )
        probes = []
        for point in candidates:
            a = np.array([point[0]])
            b = np.array([point[1]])
            c = np.array([point[2]])
            reference = max(
                float(box_sdf(a, b, c, STOCK)[0]),
                -float(tool_sdf(a, b, c, tool, 10.0, 10.0, TIP_Z, STOCK.top_z)[0]),
            )
            if abs(reference) <= 1.5 * RESOLUTION:
                probes.append(point)
        probes = np.array(probes[:48])
        worst = 0.0
        worst_point = (0.0, 0.0, 0.0, 0.0, 0.0)
        viewer._debug_mode = 5
        for point in probes:
            viewer._debug_probe = (float(point[0]), float(point[1]), float(point[2]))
            app.processEvents()
            viewer.grabFramebuffer().save("/tmp/sdf_parity_probe.png")
            from PIL import Image

            pixel = np.asarray(Image.open("/tmp/sdf_parity_probe.png").convert("RGB"))[0, 0].astype(np.float64)
            encoded = pixel[0] + pixel[1] / 255.0
            gpu = (encoded / 255.0 - 0.5) * 40.0
            # Reference: the carved material field, exactly as the compute shader accumulates it.
            px = np.array([point[0]])
            py = np.array([point[1]])
            pz = np.array([point[2]])
            stock_field = box_sdf(px, py, pz, STOCK)
            cut = tool_sdf(px, py, pz, tool, 10.0, 10.0, TIP_Z, STOCK.top_z)
            cpu = float(max(stock_field[0], -cut[0]))
            if abs(gpu - cpu) > worst:
                worst = abs(gpu - cpu)
                worst_point = (point[0], point[1], point[2], gpu, cpu)
        viewer._debug_probe = None
        viewer._debug_mode = None
        viewer.close()
        for _ in range(3):
            app.processEvents()
        tolerance = 0.5 * RESOLUTION  # half a voxel: the band the renderer actually uses
        status = "OK" if worst < tolerance else "FAIL"
        if worst >= tolerance:
            failures += 1
        x, y, z, gpu_w, cpu_w = worst_point
        print(
            f"{tool.kind:6s}: n={len(probes):2d} max|d|={worst:.5f} (tol {tolerance:.3f}) {status} "
            f"worst=({x:.2f},{y:.2f},{z:.2f}) gpu={gpu_w:.3f} cpu={cpu_w:.3f}"
        )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
