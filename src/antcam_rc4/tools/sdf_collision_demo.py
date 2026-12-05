#!/usr/bin/env python3
"""Shank/holder collision demo on the GPU SDF view (plan step C1).

Same scene as `antcam-sdf-gpu --demo collision`, but standalone and with the assembly pinned at the
worst colliding move instead of following the machining. The holder comes from
`simulation.demo.collision_demo()`, so the demo and `tests/test_holder.py` share one geometry.

What you look at is the *workpiece*: the patch of surface the shank or the holder would gouge is
painted red; the part of the assembly that would be inside the stock is not drawn, so the trace stays
visible, while the part in the air stays translucent blue.

Needs a display with OpenGL 4.3+. From `src/antcam_rc4`:

    .venv/bin/python tools/sdf_collision_demo.py
    .venv/bin/python tools/sdf_collision_demo.py --holder 20      # a narrower holder
    .venv/bin/python tools/sdf_collision_demo.py --snapshot /tmp/x.png
"""

from __future__ import annotations

import argparse
import sys

from antcam_rc4.simulation.demo import collision_demo, collision_demo_check
from antcam_rc4.simulation.holder import HolderProfile
from antcam_rc4.simulation.sdf3d import SdfGrid, segment_array


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AntCAM SDF shank/holder collision demo")
    parser.add_argument("--holder", type=float, default=None, help="holder diameter (mm)")
    parser.add_argument("--resolution", type=float, default=0.25, help="grid for the view (mm)")
    parser.add_argument("--snapshot", type=str, default=None, help="render one frame to this PNG and exit")
    args = parser.parse_args(argv)

    demo = collision_demo()
    holder = demo.holder
    if args.holder is not None:
        holder = HolderProfile(
            flute_length_mm=demo.holder.flute_length_mm,
            stickout_mm=demo.holder.stickout_mm,
            shank_diameter_mm=demo.holder.shank_diameter_mm,
            holder_diameter_mm=args.holder,
        )

    check = collision_demo_check(demo)
    print(f"{demo.name}, portautensile Ø{holder.holder_diameter_mm:g} mm", flush=True)
    print(f"  {check.samples} campioni, {len(check.collisions)} movimenti in collisione", flush=True)
    if check.worst is not None:
        print(f"  {check.worst.to_issue().message} (move {check.worst.move_index})", flush=True)
    else:
        print("  nessuna collisione: niente è disegnato in rosso", flush=True)

    from PySide6.QtGui import QGuiApplication, QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    fmt = QSurfaceFormat()
    fmt.setVersion(4, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication.instance() or QApplication(sys.argv)

    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuViewer

    grid = SdfGrid(demo.stock, args.resolution)
    primitives = segment_array(demo.moves, chunk_mm=1.0)
    viewer = SdfGpuViewer(grid, primitives, demo.stock.top_z, demo.tool)
    viewer.setWindowTitle(f"AntCAM RC4 — {demo.name}")
    viewer.setMinimumSize(0, 0)
    viewer.resize(1180, 760)
    viewer.show()
    for _ in range(8):
        app.processEvents()
    if viewer.error:
        print(f"GL error: {viewer.error}", flush=True)
        return 1
    viewer.makeCurrent()
    viewer._init_sdf()
    for start in range(0, int(primitives.shape[0]), 256):
        viewer._carve_range(start, min(256, int(primitives.shape[0]) - start))
    gl = viewer._gl
    if gl is not None:
        gl.glFinish()
    viewer.doneCurrent()
    viewer._applied = int(primitives.shape[0])
    worst = check.worst
    if worst is not None:
        viewer.set_assembly(demo.moves[worst.move_index].start, holder)
    viewer.fit_view()
    for _ in range(4):
        app.processEvents()

    if args.snapshot:
        viewer.grabFramebuffer().save(args.snapshot)
        print(f"snapshot: {args.snapshot}", flush=True)
        return 0

    screen = QGuiApplication.primaryScreen()
    if screen is not None:
        # Top-left of the primary screen, so it does not sit on top of `antcam-sdf-gpu` when both
        # demos are open at the same time.
        area = screen.availableGeometry()
        viewer.move(area.left() + 24, area.top() + 24)
    viewer.raise_()
    viewer.activateWindow()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
