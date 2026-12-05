"""The product's simulation panel is the GPU engine, with the demo's defaults.

The panel used to be a mesh-based timeline (marching cubes, opaque tool, wireframe toggle): the same
scene read by a second engine, which is exactly what the product must not do. `SdfGpuPanel` wraps
`SdfGpuViewer` — compute carving, per-pixel tracing, translucent cutter — and `SdfGpuWindow` is only a
window around it, so `antcam-sdf-gpu` and the product's tab cannot diverge.
"""

from __future__ import annotations

import pytest

from antcam_rc4.simulation.demo import collision_demo, demo_jobs, scene_for_demo


@pytest.fixture(scope="module")
def qt_app():
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def test_panel_uses_the_gpu_viewer_and_the_demo_scene(qt_app) -> None:
    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel, SdfGpuViewer

    panel = SdfGpuPanel.from_demo("pocket")
    assert isinstance(panel.viewer, SdfGpuViewer), "the panel has to be the GPU engine"
    assert panel.viewer.applied_stamps == 0
    # Same scene the demo builds: the stock of the catalogue job, not some other grid.
    scene = scene_for_demo("pocket")
    bounds = panel.viewer._grid.bounds  # noqa: SLF001 - the engine's own geometry
    assert (bounds.max_x, bounds.max_y, bounds.top_z) == (scene.stock.max_x, scene.stock.max_y, scene.stock.top_z)
    assert panel.tool_action.isCheckable()


def test_panel_switches_demo_and_tracks_the_holder(qt_app) -> None:
    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel

    panel = SdfGpuPanel.from_demo(demo_jobs()[0].key)
    collision = collision_demo()
    for _ in range(2):
        panel.set_demo(collision.key)
        assert panel.viewer._tracked is not None, "the collision demo tracks the holder"
        assert panel.viewer._grid.bounds == collision.stock
        job = demo_jobs()[0].key
        panel.set_demo(job)
        assert panel.viewer._tracked is None
        assert panel.viewer._grid.bounds != collision.stock
    assert panel.title.startswith("AntCAM RC4")


def test_window_is_only_a_window_around_the_panel(qt_app) -> None:
    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel, SdfGpuWindow

    panel = SdfGpuPanel.from_demo("pocket")
    window = SdfGpuWindow(panel)
    assert window.centralWidget() is panel
    assert window._viewer is panel.viewer  # noqa: SLF001 - the demo tool reads it
    window.select_demo(demo_jobs()[1].key)
    assert window.windowTitle() == panel.title
    del window


def test_panel_has_no_wireframe_or_opaque_tool_options(qt_app) -> None:
    """Those belonged to the mesh-based playback: the GPU engine draws the cutter translucent."""
    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel

    panel = SdfGpuPanel.from_demo("pocket")
    assert not hasattr(panel, "_wire_check")
    assert panel.tool_action.toolTip().lower().startswith("mostra il corpo utensile in trasparenza")
    del panel
