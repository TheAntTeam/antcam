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
        assert window._tabs.count() == 2
        assert window._tabs.tabText(1) == "Simulation"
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
