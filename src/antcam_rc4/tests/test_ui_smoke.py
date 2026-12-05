"""Headless smoke test for the RC4 window construction."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def test_main_window_constructs(qt_app) -> None:  # noqa: ANN001
    from antcam_rc4.ui.main_window import MainWindow

    window = MainWindow()
    try:
        assert "STEP" in window.windowTitle()
        assert window.centralWidget() is not None
        assert window._tabs.count() == 3, "STEP, CAM, Simulation"
        assert [window._tabs.tabText(index) for index in range(window._tabs.count())] == [
            "STEP",
            "CAM",
            "Simulation",
        ]
    finally:
        window.close()


def test_main_window_shows_part_and_features(qt_app) -> None:  # noqa: ANN001
    from pathlib import Path

    from PySide6.QtCore import Qt

    from antcam_rc4.part import analyze_part
    from antcam_rc4.ui.main_window import MainWindow

    analysis = analyze_part(Path(__file__).parent / "data" / "step" / "flange.step")
    window = MainWindow()
    try:
        window._on_loaded(analysis)
        assert window._viewer.model is analysis.model
        assert window._faces_value.text() == str(analysis.model.face_count)
        items = window.feature_items()
        assert len(items) == analysis.feature_count
        hole_item = next(item for item in items if item.text(0).startswith("Ø24.00"))
        hole_item.setSelected(True)
        body_index, faces = hole_item.data(0, Qt.ItemDataRole.UserRole)
        assert window._viewer.highlight == {body_index: faces}
        window._on_close_model()
        assert window.feature_items() == []
        assert window._viewer.highlight == {}
    finally:
        window.close()


def test_standalone_simulation_window_constructs(qt_app) -> None:  # noqa: ANN001
    from antcam_rc4.simulation.demo import build_demo_timeline
    from antcam_rc4.ui.simulation_viewer import SimulationWindow

    timeline, tool = build_demo_timeline(demo_key="pocket", step_mm=10.0)
    window = SimulationWindow(timeline, tool)
    try:
        assert window.centralWidget() is not None
        assert len(timeline.frames) > 1
    finally:
        window.close()
