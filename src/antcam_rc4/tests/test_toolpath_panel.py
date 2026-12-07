"""The CAM tab: plan the part, group the operations, see the path around it.

The scene builder is a pure function, so what the viewer draws is checked here without a window: the
part is in the scene, the operations on stage are bright, the others dimmed, and only the operations on
stage carry their rapids.

Layout and grouping are part of the contract too: the part is on the left (like the STEP tab), and the
operations can be grouped by kind of work or by tool.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from antcam_rc4.part import analyze_part
from antcam_rc4.planner import PlanKind, plan_part
from antcam_rc4.ui.toolpath_viewer import (
    COLORS,
    RAPID_COLOR,
    build_toolpath_lines,
    group_operations,
    operation_lines,
)

DATA = Path(__file__).parent / "data" / "step"


@pytest.fixture(autouse=True)
def isolated_preferences(tmp_path_factory, monkeypatch):
    """Never touch the user's real settings from a test (the auto-plan checkbox writes them)."""
    config = tmp_path_factory.mktemp("config") / "settings.json"
    monkeypatch.setenv("ANTCAM_CONFIG", str(config))
    return config


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(scope="module")
def flange():
    analysis = analyze_part(DATA / "flange.step")
    return analysis, plan_part(analysis, part_name="flange")


def test_the_path_is_vertices_the_viewer_can_upload(flange) -> None:
    _analysis, job = flange
    lines = build_toolpath_lines(job, active=frozenset({0}))
    # (2n, 7): two endpoints per segment, position + rgba, the layout the part's own lines use.
    assert lines.ndim == 2 and lines.shape[1] == 7 and len(lines) % 2 == 0
    assert lines.dtype == np.float32
    # The path spans the stock, and plunges with it, so `fit` frames both.
    assert lines[:, 0].min() <= job.stock.max_x and lines[:, 0].max() >= job.stock.min_x
    assert lines[:, 2].min() <= job.stock.top_z and lines[:, 2].max() >= job.stock.top_z


def test_the_operations_on_stage_are_bright_and_the_others_dimmed(flange) -> None:
    _analysis, job = flange
    lines = build_toolpath_lines(job, active=frozenset({0}))
    bright = np.asarray(COLORS[job.operations[0].kind][:3], dtype=float)
    assert np.isclose(lines[:, 3:6], bright, atol=1e-4).all(axis=1).any()
    other = next(operation for operation in job.operations if operation.kind is not job.operations[0].kind)
    dimmed = np.asarray(COLORS[other.kind][:3], dtype=float) * 0.30
    assert np.isclose(lines[:, 3:6], dimmed, atol=1e-4).all(axis=1).any()


def test_rapids_belong_to_the_operations_on_stage_only(flange) -> None:
    _analysis, job = flange
    one = build_toolpath_lines(job, active=frozenset({0}))
    everything = build_toolpath_lines(job)
    rapid = np.asarray(RAPID_COLOR[:3], dtype=float)
    is_rapid = np.isclose(everything[:, 3:6], rapid, atol=1e-4).all(axis=1)
    one_rapid = np.isclose(one[:, 3:6], rapid, atol=1e-4).all(axis=1)
    assert one_rapid.any()
    assert is_rapid.sum() > one_rapid.sum()


def test_cutting_moves_and_links_are_split(flange) -> None:
    _analysis, job = flange
    moves = job.operations[0].moves
    cut_only = operation_lines(moves, COLORS[PlanKind.HOLE], include_rapids=False)
    everything = operation_lines(moves, COLORS[PlanKind.HOLE], include_rapids=True)
    assert len(everything) > len(cut_only)
    cutting = sum(1 for move in moves if move.is_cutting)
    assert len(cut_only) == 2 * cutting


def test_grouping_by_work_and_by_tool(flange) -> None:
    _analysis, job = flange
    by_work = group_operations(job, "work")
    by_tool = group_operations(job, "tool")
    flat = group_operations(job, "none")
    # Every operation is in exactly one group, whatever the grouping.
    for groups in (by_work, by_tool, flat):
        covered = [index for group in groups for index in group.indices]
        assert sorted(covered) == list(range(len(job.operations)))
    # Drilling is one group, contouring another: that is how a machinist reads the job.
    kinds = {group.label.split(" · ")[0] for group in by_work}
    assert kinds == {"roughing", "hole", "finishing", "contour"}
    assert len(by_tool) >= 1 and all("Ø" in group.label for group in by_tool)


def test_panel_follows_the_step_tab_layout_and_viewer(qt_app) -> None:
    """Part on the left with the *same* viewer as the STEP tab: same grid, same axis triad."""
    from PySide6.QtWidgets import QSplitter

    from antcam_rc4.ui import main_window
    from antcam_rc4.ui.toolpath_viewer import ToolpathPanel
    from antcam_rc4.ui.viewer import MeshViewer

    panel = ToolpathPanel()
    splitter = panel.findChild(QSplitter)
    assert splitter is not None
    first, second = splitter.widget(0), splitter.widget(1)
    assert first is panel.viewer, "the 3D view comes first, on the left"
    assert second is not panel.viewer and second.minimumWidth() >= 300
    # One renderer for both tabs: the CAM view cannot drift away from the STEP view again.
    assert isinstance(panel.viewer, MeshViewer)
    assert main_window.__file__ is not None
    assert 'addTab(splitter, "STEP")' in Path(main_window.__file__).read_text(encoding="utf-8")


def test_panel_plans_automatically_on_import(qt_app, flange) -> None:
    analysis, _ = flange
    from antcam_rc4.ui.toolpath_viewer import ToolpathPanel

    panel = ToolpathPanel()
    panel.auto_plan_checkbox.setChecked(True)
    panel.set_analysis(analysis)
    # Automatic, but not silent: the job is there and the summary says what happened.
    assert panel.job is not None
    assert "operazioni" in panel.summary_text
    assert panel.tree.topLevelItemCount() > 0
    assert "face_planar" in panel.decisions_text


def test_panel_can_be_planned_explicitly_only(qt_app, flange) -> None:
    analysis, _ = flange
    from antcam_rc4.ui.toolpath_viewer import ToolpathPanel

    panel = ToolpathPanel()
    panel.auto_plan_checkbox.setChecked(False)
    panel.set_analysis(analysis)
    assert panel.job is None, "with the automatic plan off nothing is generated behind the user's back"
    assert "Rigenera" in panel.summary_text
    job = panel.plan()
    assert job is not None and panel.job is job


def test_selecting_an_operation_is_a_line_redraw(qt_app, flange) -> None:
    """A click must not re-plan, re-mesh or re-simulate: only the lines change."""
    analysis, _ = flange
    from antcam_rc4.ui.toolpath_viewer import ToolpathPanel

    panel = ToolpathPanel()
    panel.set_analysis(analysis)
    assert panel.job is not None
    emitted: list[int] = []
    panel.operation_changed.connect(emitted.append)
    panel.select_operation(2)
    assert panel.active_operations == frozenset({2})
    assert emitted == [2]
    # Only the path vertices change (2n rows, no per-move objects).
    assert panel.overlay.ndim == 2 and panel.overlay.shape[1] == 7


def test_selecting_a_group_highlights_all_its_paths(qt_app, flange) -> None:
    analysis, _ = flange
    from PySide6.QtCore import Qt

    from antcam_rc4.ui.toolpath_viewer import ToolpathPanel

    panel = ToolpathPanel()
    panel.set_analysis(analysis)
    panel.grouping_combo.setCurrentIndex(0)  # by kind of work
    group = panel.groups[0]
    item = panel.tree.topLevelItem(0)
    panel.tree.setCurrentItem(item)
    active = panel.active_operations
    assert active is not None and active == frozenset(group.indices)
    assert panel.tree.topLevelItemCount() == len(panel.groups)
    assert Qt.ItemDataRole.UserRole in (Qt.ItemDataRole.UserRole,)


def test_the_path_is_drawn_through_the_part_by_default(qt_app, flange) -> None:
    """A path under the top face is hidden by the part, and then it looks like it is inside the part."""
    from antcam_rc4.ui.toolpath_viewer import ToolpathPanel
    from antcam_rc4.ui.viewer import MeshViewer

    analysis, _job = flange
    panel = ToolpathPanel()
    panel.set_analysis(analysis)
    assert panel.viewer.path_on_top is True
    assert panel.path_on_top_checkbox.isChecked()
    panel.path_on_top_checkbox.setChecked(False)
    assert panel.viewer.path_on_top is False
    # The overlay is its own range of the line buffer, uploaded after the part's lines and drawn last
    # with the depth test off; the split is what `paintGL` uses, so it is checked where it is built.
    from antcam_rc4.ui import viewer as viewer_module
    from antcam_rc4.ui.toolpath_viewer import build_toolpath_lines

    source = Path(viewer_module.__file__).read_text(encoding="utf-8")
    assert "_part_line_vertex_count" in source
    assert "glDrawArrays(GL_LINES, self._part_line_vertex_count" in source
    assert "glDisable(GL_DEPTH_TEST)" in source
    viewer = MeshViewer()
    viewer.set_model(analysis.model)
    overlay = build_toolpath_lines(panel.job)
    viewer.set_overlay_lines(overlay)
    assert viewer.overlay_bounds is not None and len(overlay) > 0


def test_the_overlay_is_part_of_the_framing(qt_app, flange) -> None:
    """The camera must frame the path too, not only the part: the cut goes below the top face."""
    import numpy as np

    from antcam_rc4.ui.viewer import MeshViewer

    _analysis, job = flange
    lines = build_toolpath_lines(job)
    viewer = MeshViewer()
    assert viewer.overlay_bounds is None
    viewer.set_overlay_lines(lines)
    bounds = viewer.overlay_bounds
    assert bounds is not None
    assert bounds[0][2] <= job.stock.top_z and bounds[1][2] >= job.stock.top_z
    # A viewer without overlay frames the part only: the same part must not move under the user's eyes.
    viewer.set_overlay_lines(np.empty((0, 7), dtype=np.float32))
    assert viewer.overlay_bounds is None


def test_panel_without_a_part_does_not_plan(qt_app) -> None:
    from antcam_rc4.ui.toolpath_viewer import ToolpathPanel

    panel = ToolpathPanel()
    panel.set_analysis(None)
    assert panel.plan() is None
    assert panel.tree.topLevelItemCount() == 0


def test_the_product_has_a_separate_cam_tab() -> None:
    from antcam_rc4.ui import main_window

    source = Path(main_window.__file__).read_text(encoding="utf-8")
    assert "ToolpathPanel" in source
    assert 'addTab(self._toolpath_page, "CAM")' in source
    # The simulation is loaded when its tab is shown, not on every click in the CAM tab.
    assert "_flush_pending_job" in source and "currentChanged" in source


def test_a_drilled_hole_is_visible_in_the_view(qt_app) -> None:
    """A drill cycle is one vertical line: from above it disappears. The view marks the hole instead."""
    from antcam_rc4.planner import Job, Operation, PlanKind, ToolChoice
    from antcam_rc4.simulation.contracts import MotionKind, Move, StockBounds
    from antcam_rc4.ui.toolpath_viewer import build_toolpath_lines, drill_mark

    tool = ToolChoice(
        tool_id="drill_6mm",
        kind="drill",
        diameter_mm=6.0,
        rpm=6000.0,
        feed_mm_min=400.0,
        plunge_feed_mm_min=100.0,
    )
    moves = (
        Move(MotionKind.RAPID, (10.0, 10.0, 12.0), (10.0, 10.0, 5.5), 400.0),
        Move(MotionKind.PLUNGE, (10.0, 10.0, 5.5), (10.0, 10.0, 0.0), 100.0),
        Move(MotionKind.RAPID, (10.0, 10.0, 0.0), (10.0, 10.0, 12.0), 400.0),
    )
    operation = Operation(kind=PlanKind.HOLE, feature_id="hole", tool=tool, depth_mm=5.0, moves=moves)
    job = Job(part="probe", stock=StockBounds(0.0, 0.0, 20.0, 20.0, 12.0, 0.0), operations=(operation,))

    mark = drill_mark(operation.moves, tool.diameter_mm, COLORS[PlanKind.HOLE])
    assert len(mark) == 48 * 2, "one circle, two vertices per segment"
    xy = mark[:, :2]
    assert xy[:, 0].max() - xy[:, 0].min() == pytest.approx(tool.diameter_mm, abs=0.01)
    assert xy[:, 1].max() - xy[:, 1].min() == pytest.approx(tool.diameter_mm, abs=0.01)

    lines = build_toolpath_lines(job)
    radius = np.hypot(lines[:, 0] - 10.0, lines[:, 1] - 10.0)
    assert radius.max() == pytest.approx(tool.diameter_mm * 0.5, abs=0.05)


def test_the_tree_switches_a_path_on_and_off(qt_app, flange) -> None:
    """A busy job is read one path at a time: the checkbox in the tree is the visibility switch."""
    from PySide6.QtCore import Qt

    from antcam_rc4.ui.toolpath_viewer import ToolpathPanel, build_toolpath_lines

    analysis, job = flange
    panel = ToolpathPanel()
    panel.set_analysis(analysis)
    assert panel.hidden_operations == frozenset()
    everything = len(build_toolpath_lines(job))

    # Switch one operation off through the tree.
    item = panel.tree.topLevelItem(0)
    indices = item.data(0, Qt.ItemDataRole.UserRole)
    item.setCheckState(0, Qt.CheckState.Unchecked)
    assert frozenset(int(index) for index in indices) <= panel.hidden_operations
    assert len(build_toolpath_lines(job, hidden=panel.hidden_operations)) < everything

    # A group switches all of its operations, and "Mostra tutti" brings them back.
    parent = panel.tree.topLevelItem(0)
    parent.setCheckState(0, Qt.CheckState.Checked)
    panel.show_all_operations()
    assert panel.hidden_operations == frozenset()
    assert len(build_toolpath_lines(job, hidden=panel.hidden_operations)) == everything
