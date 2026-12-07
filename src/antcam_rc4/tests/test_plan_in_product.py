"""The product generates the path and simulates *it*: planner -> panel, end to end.

Two actions in `antcam-rc4`: open a STEP (features recognised) and **Pianifica**, which turns the plan
into the scene of the Simulation tab — one operation at a time, each with its own tool, with the numbers
the simulator reports for those exact moves. G-code stays the last step of the chain.
"""

from __future__ import annotations

from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data" / "step"


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(scope="module")
def flange_job():
    from antcam_rc4.part import analyze_part
    from antcam_rc4.planner import plan_part

    return plan_part(analyze_part(DATA / "flange.step"), part_name="flange")


def test_panel_plays_a_planned_job_operation_by_operation(qt_app, flange_job) -> None:
    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel

    panel = SdfGpuPanel.from_job(flange_job)
    assert panel.job is flange_job
    # First entry is the whole job, then one entry per operation: no demo to pick from.
    assert panel.operation_combo.count() == len(flange_job.operations) + 1
    assert panel.operation_combo.itemText(0).startswith("Tutto il job")
    assert panel.title.startswith("flange")

    # The operation on screen is the first one, with its own tool and its own moves.
    assert panel.viewer.total_stamps > 0
    assert panel.viewer._grid.bounds == flange_job.stock  # noqa: SLF001 - the engine's geometry

    # Switching operation switches tool and path (combo row 0 is the whole job).
    contour_index = next(
        index for index, operation in enumerate(flange_job.operations) if operation.kind.value == "contour"
    )
    panel.operation_combo.setCurrentIndex(contour_index + 1)
    assert f"Ø{flange_job.operations[contour_index].tool.diameter_mm:g}" in panel.operation_combo.itemText(
        contour_index + 1
    )


def test_the_status_reports_the_simulation_of_those_moves(qt_app, flange_job) -> None:
    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel

    panel = SdfGpuPanel.from_job(flange_job)
    status = panel.status_text
    assert "simulato" in status and "collisioni" in status


def test_product_has_the_plan_action_wired_to_the_panel() -> None:
    """The window cannot be built headless (kernel viewport), so the wiring is checked in the source."""
    from antcam_rc4.ui import main_window

    source = Path(main_window.__file__).read_text(encoding="utf-8")
    assert "_plan_action" in source and "Pianifica" in source
    assert "_toolpath_page.plan()" in source, "the action delegates the plan to the CAM tab"
    assert "page.load_job(job" in source, "the job has to become the simulation scene"
    assert "_ensure_simulation_page" in source, "the GPU panel is built on first use, not from a demo"


def test_switching_entity_keeps_the_machined_stock(qt_app, flange_job) -> None:
    """The removed material does not come back when the user looks at another operation.

    Selecting operation ``k`` rebuilds the stock and replays ``0..k-1``: the panel carves them (each with
    its own tool) before showing the one on stage.
    """
    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel

    panel = SdfGpuPanel.from_job(flange_job, resolution_mm=1.0)
    viewer = panel.viewer
    calls: list[tuple[str, object]] = []
    viewer.carve_to = lambda target: calls.append(("carve", int(target)))  # type: ignore[method-assign]
    viewer.set_tool = lambda tool, primitives: calls.append(("tool", tool))  # type: ignore[method-assign]
    viewer.set_scene = lambda *args, **kwargs: calls.append(("scene", args[0] if args else None))  # type: ignore[method-assign]

    # Look at the fourth operation: the three before it must be machined first, in order.
    panel.operation_combo.setCurrentIndex(4)
    # Every block of the operations before the chosen one, in plan order.
    expected = [stage.count for stage in panel._stages if stage.operation_index < 3]  # noqa: SLF001
    carved = [value for kind, value in calls if kind == "carve"]
    assert carved == expected, "the prefix is carved, so the stock keeps what earlier operations removed"
    assert [kind for kind, _ in calls].count("tool") >= 2, "each replayed operation uses its own tool"
    # The slider covers the operation on stage, and the status says the stock is cumulative.
    assert panel._slider.maximum() == panel._total  # noqa: SLF001 - the blocks of the operation on stage
    assert "applicate" in panel.status_text or "stamps" in panel.status_text


def test_a_tool_change_does_not_refill_the_stock(qt_app) -> None:
    """The engine must swap the cutter, not rebuild the workpiece: that was the reset the user saw."""
    from antcam_rc4.ui import sdf_gpu_viewer

    source = Path(sdf_gpu_viewer.__file__).read_text(encoding="utf-8")
    start_of_uploads = source.index("    def _apply_pending_uploads(self)")
    uploads = source[start_of_uploads : source.index("\n    def ", start_of_uploads + 10)]
    start = uploads.index("self._pending_tool:")
    end = uploads.index("self._pending_scene:")
    tool_block = uploads[start:end]
    assert "_init_sdf" not in tool_block, "changing the tool must not re-initialise the SDF field"
    assert "_upload_stamps" in tool_block, "the new path still has to be uploaded"


def test_the_entity_selector_is_its_own_visible_row(qt_app, flange_job) -> None:
    """A dropdown buried in the toolbar was not obvious: the selector has its own labelled row."""

    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel

    panel = SdfGpuPanel.from_job(flange_job, resolution_mm=1.0)
    combo = panel.operation_combo
    # No `show()`: the panel is not the subject of this test, and asking for a GL context here would make
    # the check depend on the platform's context budget. "Not hidden" is what the panel guarantees.
    assert not combo.isHidden(), "the selector must be shown as soon as a job is loaded"
    assert combo.count() == len(flange_job.operations) + 1
    # Its parent is the panel itself (a layout row), not the toolbar with the playback actions.
    assert combo.parent() is panel
    assert combo.minimumWidth() >= 280


def test_a_carve_never_uses_the_stamps_of_the_wrong_tool(qt_app) -> None:
    """Carving before the new stamps are uploaded carves the previous path and then loses the counter.

    The queue is therefore applied *with the old stamps in place*, inside `set_tool`, before the swap:
    one context switch per operation, which is what keeps the playback light.
    """
    from antcam_rc4.ui import sdf_gpu_viewer

    source = Path(sdf_gpu_viewer.__file__).read_text(encoding="utf-8")
    start = source.index("    def set_tool(self, tool")
    set_tool = source[start : source.index("\n    def ", start + 10)]
    carve = set_tool.index("_apply_pending_carve()")
    swap = set_tool.index("self._primitives = np.ascontiguousarray")
    assert carve < swap, "the queued carve belongs to the cutter that is still mounted"

    start_of_paint = source.index("    def paintGL(self)")
    paint = source[start_of_paint : source.index("\n    def ", start_of_paint + 10)]
    assert "_apply_pending_uploads()" in paint, "a panel built before the context still gets its scene"


def test_a_jump_through_the_job_completes_the_operations_it_skips(qt_app, flange_job) -> None:
    """Dragging the slider over three operations must carve them, not jump over them.

    Each operation leaves the stock the next one finds: skipping the carve leaves holes and profiles
    half machined, which is what the simulation used to show.
    """
    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel

    panel = SdfGpuPanel.from_job(flange_job, resolution_mm=1.0)
    viewer = panel.viewer
    carved: list[int] = []
    viewer.set_tool = lambda tool, primitives: None  # type: ignore[method-assign]
    viewer.flush_carve = lambda: None  # type: ignore[method-assign]
    viewer.carve_to = lambda target: carved.append(int(target))  # type: ignore[method-assign]

    counts = [stage.count for stage in panel._stages]  # noqa: SLF001
    # Jump straight to the end of the third operation.
    panel._carve_job_to(counts[0] + counts[1] + counts[2])  # noqa: SLF001
    assert carved[:3] == counts[:3], "the skipped operations are carved in full, in order"
    assert sum(carved) == counts[0] + counts[1] + counts[2]


def test_the_viewer_can_flush_a_queued_carve(qt_app) -> None:
    """`flush_carve` exists and is called around every cutter change: the queue cannot be dropped."""
    from antcam_rc4.ui import sdf_gpu_viewer

    source = Path(sdf_gpu_viewer.__file__).read_text(encoding="utf-8")
    assert "def _apply_pending_carve(self)" in source
    jump = source[source.index("    def _carve_job_to(self") : source.index("    def _job_verdict(self)")]
    # The hot path does no extra uploads: the switch happens inline inside `set_tool`, once per operation.
    assert "flush_carve()" not in jump
    start_of_tool = source.index("    def set_tool(self, tool")
    set_tool = source[start_of_tool : source.index("\n    def ", start_of_tool + 10)]
    assert "_apply_pending_carve()" in set_tool, "the previous stage is finished before the stamps change"
    assert "makeCurrent()" in set_tool, "one context switch per operation, not per tick"


def test_playback_carves_each_stamp_once(qt_app, flange_job) -> None:
    """The cost of a frame must be the stamps it adds, not the whole prefix.

    Re-walking from the first operation on every tick re-uploads its stamps (which resets the counter)
    and re-carves everything before the current one: the job got slower the further it played. This pins
    the incremental walk.
    """
    from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel

    panel = SdfGpuPanel.from_job(flange_job, resolution_mm=1.0)
    viewer = panel.viewer
    carved = 0
    viewer.set_tool = lambda tool, primitives: None  # type: ignore[method-assign]
    viewer.carve_to = lambda target: None  # type: ignore[method-assign]

    def counting(target: int) -> None:
        nonlocal carved
        carved += 1

    viewer.carve_to = counting  # type: ignore[method-assign]
    total = panel._total  # noqa: SLF001
    step = max(1, total // 40)
    position = 0
    calls = 0
    while position < total:
        position = min(total, position + step)
        before = carved
        panel._carve_job_to(position)  # noqa: SLF001
        calls += carved - before
    # One carve per frame (plus at most one per stage boundary — an operation may be split because the
    # primitive texture cannot be taller than the driver allows), never a replay of the prefix.
    assert calls <= 40 + len(panel._stages)  # noqa: SLF001
    assert panel._position == total  # noqa: SLF001


def test_a_long_operation_is_split_before_it_overflows_the_stamp_texture(qt_app, flange_job) -> None:
    """The primitive texture has one row per stamp and the driver caps its height: 19 934 did not upload.

    The engine failed silently, so the simulation showed only the shortest operation. An operation with too
    many stamps becomes several consecutive stages with the same cutter.
    """
    from antcam_rc4.ui.sdf_gpu_viewer import MAX_STAMPS_PER_UPLOAD, _job_stages

    stages = _job_stages(flange_job, chunk_mm=1.0)
    assert len(stages) > len(flange_job.operations), "the longest operation had to be split"
    assert max(stage.count for stage in stages) <= MAX_STAMPS_PER_UPLOAD
    assert MAX_STAMPS_PER_UPLOAD <= 8000, "well under GL_MAX_TEXTURE_SIZE"
    # Every operation is still represented, in order, and the roughing is not a single giant upload.
    covered = sorted({stage.operation_index for stage in stages})
    assert covered == list(range(len(flange_job.operations)))
    assert sum(stage.count for stage in stages) > 0


def test_selecting_one_operation_plays_only_its_blocks(qt_app, flange_job) -> None:
    """The split must hold for a single operation too: that view re-derives nothing from its moves."""
    from antcam_rc4.ui.sdf_gpu_viewer import MAX_STAMPS_PER_UPLOAD, SdfGpuPanel

    panel = SdfGpuPanel.from_job(flange_job, resolution_mm=1.0)
    whole = panel._total  # noqa: SLF001
    assert whole == sum(stage.count for stage in panel._stages)  # noqa: SLF001
    for position in range(len(flange_job.operations)):
        panel.operation_combo.setCurrentIndex(position + 1)  # row 0 is the whole job
        blocks = [stage for stage in panel._stages if stage.operation_index == position]  # noqa: SLF001
        assert panel._view_stages == blocks  # noqa: SLF001
        assert panel._total == sum(block.count for block in blocks)  # noqa: SLF001
        assert all(block.count <= MAX_STAMPS_PER_UPLOAD for block in blocks)
    assert whole > panel._total, "the whole job is more than its last operation"
