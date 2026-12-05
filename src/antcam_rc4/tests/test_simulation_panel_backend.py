"""The playback backend of the product, and the two silent failures it used to hide.

ADR-003: the `sdf` backend is the only one that can answer gouges, undercuts and assembly
interference, so it is what the product's simulation panel plays. `demo_session` used to fall into
`smooth_columns` for *any* unknown backend name, which made a request for the SDF engine play a 2.5D
view instead — the same numbers, a different simulation.
"""

from __future__ import annotations

import pytest

from antcam_rc4.simulation.backends.sdf import SdfBackend
from antcam_rc4.simulation.demo import build_demo_timeline, demo_session
from antcam_rc4.simulation.render import snapshot_to_mesh


def test_demo_session_builds_the_sdf_backend() -> None:
    stock, settings, backend, tool, moves = demo_session(demo_key="pocket", backend_name="sdf", min_cell_mm=0.5)
    assert isinstance(backend, SdfBackend)
    assert settings.resolution_mm == pytest.approx(0.5)
    assert moves and tool.diameter_mm > 0
    # What the timeline needs and the backend used to lack.
    assert backend.volume_mm3() > 0.0


@pytest.mark.parametrize("name", ["", "sdf3d", "smooth_column"])
def test_unknown_backend_names_are_refused(name: str) -> None:
    with pytest.raises(ValueError, match="unknown backend"):
        demo_session(demo_key="pocket", backend_name=name)


def test_sdf_timeline_plays_real_geometry() -> None:
    """The panel path end to end: timeline on the SDF engine, snapshots that mesh."""
    timeline, tool = build_demo_timeline(demo_key="pocket", backend_name="sdf", min_cell_mm=0.5)
    assert len(timeline.frames) > 10
    assert timeline.frames[-1].volume_mm3 < timeline.frames[0].volume_mm3
    mesh = snapshot_to_mesh(timeline.frames[-1].snapshot)
    assert mesh.triangle_count > 0
    assert tool.diameter_mm > 0


def test_product_simulation_tab_is_the_gpu_engine() -> None:
    """Decisione utente: the product's Simulation tab *is* `antcam-sdf-gpu`, not a second playback."""
    from antcam_rc4.ui import main_window, sdf_gpu_viewer

    source = main_window.__file__ or ""
    text = open(source, encoding="utf-8").read()
    assert "SdfGpuPanel.from_job" in text, "the tab has to embed the GPU panel, built from a plan"
    assert "from_demo" not in text, "demos are gone from the product"
    assert "SimulationPanel" not in text, "the mesh-based timeline panel must not be the product tab"
    # Same engine as the demo.
    assert sdf_gpu_viewer.SdfGpuPanel is not None
    panel = sdf_gpu_viewer.SdfGpuPanel.from_demo("pocket")
    assert isinstance(panel.viewer, sdf_gpu_viewer.SdfGpuViewer)
    assert panel.tool_action.isCheckable(), "the translucent cutter toggle is part of the engine"
