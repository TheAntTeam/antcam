"""CAM tab: generate the path, group it, and look at it around the part (planner v0, plan step 5.6).

Layout follows the STEP tab, where the part is on the left and its description on the right: here the part
is on the left *with the toolpath drawn around it*, and the operations are on the right — and it is the
same `MeshViewer` the STEP tab uses, so the grid, the axis triad at the origin and the colours are the same
picture instead of a second renderer that almost looks like it.

The plan is generated automatically when a STEP is imported (unless the user turns that off), and can be
regenerated explicitly at any time: it is automatic so the tab is never empty, explicit because the user is
told that it happened and can ask for it again. Operations can be grouped by kind of work or by the tool
that performs them, because that is how a machinist reads a job: all the drilling, all the pockets, or
everything Ø6.

Selecting an operation only rebuilds the path vertices (a fraction of a millisecond) and re-uploads one
line buffer: the plan is *not* pushed into the simulation here — the Simulation tab loads it when it is
shown, which is what keeps a click instant.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from antcam_rc4 import preferences
from antcam_rc4.planner import Job, PlanKind, plan_part
from antcam_rc4.simulation.contracts import Move
from antcam_rc4.ui.viewer import MeshViewer

__all__ = [
    "COLORS",
    "GROUPINGS",
    "RAPID_COLOR",
    "OperationGroup",
    "ToolpathPanel",
    "build_toolpath_lines",
    "drill_mark",
    "group_operations",
    "operation_lines",
]

Color = tuple[float, float, float, float]

#: Colour per operation kind: the same colour in the tree, in the 3D view and in the simulation tab.
COLORS: dict[PlanKind, Color] = {
    PlanKind.ROUGHING: (0.72, 0.55, 0.95, 1.0),
    PlanKind.HOLE: (0.30, 0.80, 0.45, 1.0),
    PlanKind.FINISHING: (0.95, 0.85, 0.30, 1.0),
    PlanKind.POCKET: (0.98, 0.62, 0.20, 1.0),
    PlanKind.CONTOUR: (0.35, 0.62, 0.98, 1.0),
}
FALLBACK_COLOR: Color = (0.90, 0.90, 0.90, 1.0)

#: Parts of a path that are not cutting: faint, so they do not compete with the cut.
RAPID_COLOR: Color = (0.45, 0.45, 0.50, 1.0)
DIM_FACTOR = 0.30

#: How the operations are grouped in the tree: by kind of work, by tool, or one flat list.
GROUPINGS: tuple[tuple[str, str], ...] = (
    ("work", "Tipo di lavoro"),
    ("tool", "Utensile"),
    ("none", "Nessuno"),
)

Color = tuple[float, float, float, float]


def _dim(color: Color, factor: float) -> Color:
    return (color[0] * factor, color[1] * factor, color[2] * factor, color[3])


def drill_mark(moves: tuple[Move, ...], diameter_mm: float, color: Color, *, segments: int = 48) -> np.ndarray:
    """A circle on the surface where a drill enters.

    A drill cycle is one vertical line: invisible from above, which is how the view is read. CAM software
    draws the hole instead, and so do we — the circle is the drill's diameter, in the operation's colour.
    """
    if not moves or diameter_mm <= 0.0:
        return np.empty((0, 7), dtype=np.float32)
    entry = max(moves, key=lambda move: move.start[2])
    centre = (entry.start[0], entry.start[1], entry.start[2])
    radius = 0.5 * diameter_mm
    angles = np.linspace(0.0, 2.0 * np.pi, segments + 1, dtype=np.float32)
    ring = np.stack(
        (centre[0] + radius * np.cos(angles), centre[1] + radius * np.sin(angles), np.full_like(angles, centre[2])),
        axis=1,
    ).astype(np.float32)
    positions = np.empty((segments * 2, 3), dtype=np.float32)
    positions[0::2] = ring[:-1]
    positions[1::2] = ring[1:]
    colors = np.empty((segments * 2, 3), dtype=np.float32)
    colors[:] = color[:3]
    alphas = np.full((segments * 2, 1), color[3], dtype=np.float32)
    return np.concatenate((positions, colors, alphas), axis=1)


def operation_lines(moves: tuple[Move, ...], color: Color, *, include_rapids: bool = True) -> np.ndarray:
    """Vertices of one operation: ``(2n, 7)`` rows of ``(x, y, z, r, g, b, a)``, two per segment.

    Cutting moves take the operation's colour, links stay faint: the same rule the tree shows, so the 3D
    view and the list cannot disagree.
    """
    if not moves:
        return np.empty((0, 7), dtype=np.float32)
    cutting = np.fromiter((move.is_cutting for move in moves), dtype=bool, count=len(moves))
    keep = np.ones(len(moves), dtype=bool) if include_rapids else cutting
    chosen = [move for move, kept in zip(moves, keep, strict=True) if kept]
    if not chosen:
        return np.empty((0, 7), dtype=np.float32)
    is_cut = np.fromiter((move.is_cutting for move in chosen), dtype=bool, count=len(chosen))
    rgba = np.empty((len(chosen), 4), dtype=np.float32)
    rgba[:] = color
    rgba[~is_cut] = RAPID_COLOR
    positions = np.empty((len(chosen) * 2, 3), dtype=np.float32)
    positions[0::2] = np.asarray([move.start for move in chosen], dtype=np.float32)
    positions[1::2] = np.asarray([move.end for move in chosen], dtype=np.float32)
    colors = np.repeat(rgba[:, :3], 2, axis=0)
    alphas = np.repeat(rgba[:, 3], 2)[:, None]
    return np.concatenate((positions, colors, alphas), axis=1)


def build_toolpath_lines(
    job: Job,
    *,
    active: frozenset[int] | None = None,
    show_dimmed: bool = True,
    hidden: frozenset[int] = frozenset(),
) -> np.ndarray:
    """The path as viewer vertices.

    ``active`` is the set of operations on stage: they keep their colour and their links, the others fade
    and lose theirs. ``None`` means everything is on stage. ``hidden`` are the operations the user switched
    off in the tree: they are not drawn at all, which is how a busy job becomes readable.
    """
    blocks: list[np.ndarray] = []
    for index, operation in enumerate(job.operations):
        if index in hidden:
            continue
        color = COLORS.get(operation.kind, FALLBACK_COLOR)
        on_stage = active is None or index in active
        if not on_stage:
            if not show_dimmed:
                continue
            color = _dim(color, DIM_FACTOR)
        block = operation_lines(operation.moves, color, include_rapids=on_stage)
        if operation.tool.kind == "drill":
            # The drill cycle is a vertical line: mark the hole instead, or the operation disappears.
            mark = drill_mark(operation.moves, operation.tool.diameter_mm, color)
            block = mark if not len(block) else np.concatenate((block, mark), axis=0)
        if len(block):
            blocks.append(block)
    if not blocks:
        return np.empty((0, 7), dtype=np.float32)
    return np.concatenate(blocks, axis=0)


@dataclass(frozen=True, slots=True)
class OperationGroup:
    """Operations that a machinist reads as one thing: same kind of work, or same tool."""

    key: str
    label: str
    indices: tuple[int, ...]
    color: Color


def group_operations(job: Job, how: str) -> tuple[OperationGroup, ...]:
    """Group the operations by kind of work (``work``), by tool (``tool``), or not at all."""
    order: list[str] = []
    buckets: dict[str, list[int]] = {}
    for index, operation in enumerate(job.operations):
        if how == "tool":
            key = f"{operation.tool.kind}:{operation.tool.diameter_mm:g}"
        elif how == "none":
            key = f"op:{index}"
        else:
            key = operation.kind.value
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(index)
    groups: list[OperationGroup] = []
    for key in order:
        indices = tuple(buckets[key])
        first = job.operations[indices[0]]
        color = COLORS.get(first.kind, FALLBACK_COLOR)
        if how == "tool":
            label = f"{first.tool.kind} Ø{first.tool.diameter_mm:g} mm · {first.tool.tool_id}"
        elif how == "none":
            label = f"{indices[0] + 1}. {first.kind.value} Ø{first.tool.diameter_mm:g} mm"
        else:
            label = first.kind.value
            if len({job.operations[index].tool.diameter_mm for index in indices}) == 1:
                label += f" · Ø{first.tool.diameter_mm:g} mm"
        groups.append(OperationGroup(key=key, label=label, indices=indices, color=color))
    return tuple(groups)


def _format_length(mm: float) -> str:
    return f"{mm:.0f}" if abs(mm) >= 10 else f"{mm:.1f}"


class ToolpathPanel(QWidget):
    """The CAM tab: plan, group the operations, see the path on the part."""

    #: A plan is ready (the window hands it to the Simulation tab when that tab is shown).
    job_ready = Signal(object)
    #: The user picked one operation (``index``) in the tree.
    operation_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._analysis = None
        self._job: Job | None = None
        self._selected: int | None = None
        self._active: frozenset[int] | None = None
        self._hidden: frozenset[int] = frozenset()
        self._rebuilding = False
        self._groups: tuple[OperationGroup, ...] = ()

        # ---------------------------------------------------------------- re-plan and its switch
        self._plan_button = QPushButton("Rigenera", self)
        self._plan_button.setEnabled(False)
        self._plan_button.setToolTip("Rigenera il percorso dalle feature riconosciute")
        self._plan_button.clicked.connect(lambda: self.plan())
        self._auto_box = QCheckBox("Automatico all'import", self)
        self._auto_box.setToolTip("Genera il percorso appena importi un STEP")
        self._auto_box.setChecked(bool(preferences.load().auto_plan))
        self._auto_box.toggled.connect(self._on_auto_toggled)
        self._on_top_box = QCheckBox("Path sopra il pezzo", self)
        self._on_top_box.setToolTip("Disegna il percorso attraverso il pezzo: senza, il pezzo lo nasconde")
        self._on_top_box.setChecked(True)
        self._on_top_box.toggled.connect(lambda checked: self._viewer.set_path_on_top(checked))

        # ---------------------------------------------------------------- description of the job
        self._summary = QLabel("Apri un STEP: il percorso viene generato qui, con le operazioni raggruppate.", self)
        self._summary.setWordWrap(True)
        self._grouping = QComboBox(self)
        for _key, label in GROUPINGS:
            self._grouping.addItem(f"Raggruppa per {label.lower()}", _key)
        self._grouping.setCurrentIndex(0)
        self._grouping.currentIndexChanged.connect(lambda _index: self._rebuild_tree())
        self._show_all = QPushButton("Mostra tutti", self)
        self._show_all.setToolTip("Riaccende tutti i percorsi spenti dall'albero")
        self._show_all.clicked.connect(self.show_all_operations)

        self._tree = QTreeWidget(self)
        self._tree.setColumnCount(3)
        self._tree.setHeaderLabels(["operazione", "mosse", "mm"])
        self._tree.setRootIsDecorated(True)
        self._tree.setUniformRowHeights(True)
        self._tree.header().setStretchLastSection(False)
        self._tree.header().setSectionResizeMode(0, self._tree.header().ResizeMode.Stretch)
        self._tree.setColumnWidth(1, 56)
        self._tree.setColumnWidth(2, 52)
        self._tree.itemSelectionChanged.connect(self._on_selection)
        self._tree.itemChanged.connect(self._on_item_changed)

        self._details = QLabel(self)
        self._details.setWordWrap(True)
        self._details.setTextFormat(Qt.TextFormat.PlainText)
        self._details.setMinimumHeight(64)
        _small_font(self._details)
        self._decisions = QPlainTextEdit(self)
        self._decisions.setReadOnly(True)
        self._decisions.setMinimumHeight(90)
        self._decisions.setPlaceholderText("Feature saltate e perché")
        _small_font(self._decisions)

        # ---------------------------------------------------------------- layout: part left, job right
        # Same widget as the STEP tab (grid, axis triad, camera): the part must not change look per tab.
        self._viewer = MeshViewer(self)
        self._viewer.set_path_on_top(True)
        info = QWidget(self)
        info.setMinimumWidth(300)
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(6, 6, 6, 6)
        info_layout.setSpacing(6)
        buttons = QHBoxLayout()
        buttons.addWidget(self._plan_button, 1)
        info_layout.addLayout(buttons)
        info_layout.addWidget(self._auto_box)
        info_layout.addWidget(self._on_top_box)
        info_layout.addWidget(self._summary)
        grouping_row = QHBoxLayout()
        grouping_row.addWidget(self._grouping, 1)
        grouping_row.addWidget(self._show_all)
        info_layout.addLayout(grouping_row)
        info_layout.addWidget(self._tree, 1)
        info_layout.addWidget(self._details)
        info_layout.addWidget(QLabel("Decisioni del piano", info))
        info_layout.addWidget(self._decisions)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self._viewer)
        splitter.addWidget(info)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([900, 380])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

    # ------------------------------------------------------------------ input

    def set_analysis(self, analysis) -> None:
        """The part that was imported; plans it right away when the automatic plan is on."""
        self._analysis = analysis
        self._job = None
        self._selected = None
        self._active = None
        self._groups = ()
        self._tree.clear()
        self._decisions.clear()
        self._details.clear()
        self._plan_button.setEnabled(analysis is not None)
        if analysis is None:
            self._viewer.set_model(None)
            self._viewer.set_overlay_lines(None)
            self._summary.setText("Apri un STEP: il percorso viene generato qui, con le operazioni raggruppate.")
            return
        # The same model object the STEP tab shows: same bodies, same edges, same grid.
        self._viewer.set_model(analysis.model)
        self._viewer.set_overlay_lines(None)
        self._summary.setText(f"{analysis.model.path.name} · {analysis.feature_count} feature riconosciute")
        if self._auto_box.isChecked():
            self.plan()
        else:
            self._summary.setText(f"{self._summary.text()} · premi Rigenera")

    def plan(self) -> Job | None:
        """Plan the loaded part and show the result. The same call the CLI tool makes."""
        if self._analysis is None:
            self._summary.setText("Nessun STEP caricato: apri un file e riprova")
            return None
        from PySide6.QtWidgets import QApplication

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            job = plan_part(self._analysis, part_name=self._analysis.model.path.stem)
        except Exception as exc:  # noqa: BLE001 - the panel shows the failure instead of crashing
            self._summary.setText(f"Pianificazione fallita: {type(exc).__name__}: {exc}")
            return None
        finally:
            QApplication.restoreOverrideCursor()
        self._job = job
        self._selected = None
        self._active = None
        self._rebuild_tree()
        self._decisions.setPlainText("\n".join(job.decisions))
        skipped = sum(1 for line in job.decisions if "skipped" in line or "no strategy" in line)
        self._summary.setText(
            f"{job.part} · {len(job.operations)} operazioni · {len(job.moves)} mosse · "
            f"{sum(op.length_mm for op in job.operations):.0f} mm di taglio"
            + (f" · {skipped} feature saltate" if skipped else "")
        )
        if job.operations:
            self._select_operation(0, emit=False)
            self._viewer.fit_view()
        else:
            self._refresh_overlay(fit=True)
        self.job_ready.emit(job)
        return job

    def _on_auto_toggled(self, enabled: bool) -> None:
        preferences.set_auto_plan(bool(enabled))

    # ------------------------------------------------------------------ tree

    def _grouping_key(self) -> str:
        data = self._grouping.currentData()
        return str(data) if data else "work"

    def _rebuild_tree(self) -> None:
        """Rebuild the operation tree, keeping the selection when the operation still exists."""
        keep = self._selected
        self._rebuilding = True
        self._tree.blockSignals(True)
        self._tree.clear()
        job = self._job
        if job is None:
            self._tree.blockSignals(False)
            return
        self._groups = group_operations(job, self._grouping_key())
        grouped = self._grouping_key() != "none"
        for group in self._groups:
            parent = None
            if grouped:
                parent = QTreeWidgetItem(self._tree)
                parent.setText(0, group.label)
                parent.setText(1, str(sum(len(job.operations[i].moves) for i in group.indices)))
                parent.setText(2, _format_length(sum(job.operations[i].length_mm for i in group.indices)))
                parent.setData(0, Qt.ItemDataRole.UserRole, list(group.indices))
                parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                shown = any(index not in self._hidden for index in group.indices)
                parent.setCheckState(0, Qt.CheckState.Checked if shown else Qt.CheckState.Unchecked)
                _tint(parent, group.color, bold=True)
            for index in group.indices:
                operation = job.operations[index]
                item = QTreeWidgetItem(self._tree) if parent is None else QTreeWidgetItem(parent)
                item.setText(0, f"{index + 1}. {operation.kind.value} Ø{operation.tool.diameter_mm:g} mm")
                item.setText(1, str(len(operation.moves)))
                item.setText(2, _format_length(operation.length_mm))
                item.setData(0, Qt.ItemDataRole.UserRole, [index])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Unchecked if index in self._hidden else Qt.CheckState.Checked)
                _tint(item, COLORS.get(operation.kind, FALLBACK_COLOR))
        if grouped:
            self._tree.expandAll()
        self._tree.blockSignals(False)
        self._rebuilding = False
        if keep is not None and keep < len(job.operations):
            self._select_operation(keep, emit=False)

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """The checkbox is the visibility switch; a group switches all its operations at once."""
        if self._rebuilding or column != 0 or self._job is None:
            return
        indices = item.data(0, Qt.ItemDataRole.UserRole) or []
        shown = item.checkState(0) == Qt.CheckState.Checked
        hidden = set(self._hidden)
        for index in indices:
            if shown:
                hidden.discard(int(index))
            else:
                hidden.add(int(index))
        if hidden == self._hidden:
            return
        self._hidden = frozenset(hidden)
        self._rebuilding = True
        self._tree.blockSignals(True)
        self._refresh_check_states()
        self._tree.blockSignals(False)
        self._rebuilding = False
        self._refresh_overlay()

    def _refresh_check_states(self) -> None:
        for item in _walk(self._tree):
            indices = item.data(0, Qt.ItemDataRole.UserRole) or []
            if not indices:
                continue
            shown = any(int(index) not in self._hidden for index in indices)
            item.setCheckState(0, Qt.CheckState.Checked if shown else Qt.CheckState.Unchecked)

    def show_all_operations(self) -> None:
        """Switch every operation back on: one click after a session of hiding."""
        if not self._hidden:
            return
        self._hidden = frozenset()
        self._rebuilding = True
        self._tree.blockSignals(True)
        self._refresh_check_states()
        self._tree.blockSignals(False)
        self._rebuilding = False
        self._refresh_overlay()

    @property
    def hidden_operations(self) -> frozenset[int]:
        return self._hidden

    def _on_selection(self) -> None:
        items = self._tree.selectedItems()
        if not items or self._job is None:
            return
        indices = items[0].data(0, Qt.ItemDataRole.UserRole) or []
        if not indices:
            return
        self._active = frozenset(int(index) for index in indices)
        self._selected = next(iter(self._active)) if len(self._active) == 1 else None
        self._show_details()
        # Only the path vertices and one line buffer: a click must not pay for a plan or a simulation.
        self._refresh_overlay()
        if self._selected is not None:
            self.operation_changed.emit(self._selected)

    def _show_details(self) -> None:
        job = self._job
        if job is None or not self._active:
            self._details.clear()
            return
        indices = sorted(self._active)
        if len(indices) == 1:
            operation = job.operations[indices[0]]
            tool = operation.tool
            lines = [
                f"{operation.kind.value} Ø{tool.diameter_mm:g} mm · prof. {operation.depth_mm:.2f} mm",
                f"{len(operation.moves)} mosse · {operation.length_mm:.0f} mm di taglio",
                f"{tool.rpm:.0f} rpm · {tool.feed_mm_min:.0f} mm/min (fonte: {tool.source})",
                f"utensile {tool.tool_id} ({tool.kind}) · feature {operation.feature_id}",
            ]
            if operation.notes:
                lines.append("note: " + "; ".join(operation.notes))
            self._details.setText("\n".join(lines))
            return
        operations = [job.operations[index] for index in indices]
        tools = sorted({f"Ø{operation.tool.diameter_mm:g}" for operation in operations})
        self._details.setText(
            f"{len(operations)} operazioni · {sum(len(op.moves) for op in operations)} mosse · "
            f"{sum(op.length_mm for op in operations):.0f} mm di taglio\n"
            f"utensili: {', '.join(tools)} · tipi: "
            f"{', '.join(sorted({op.kind.value for op in operations}))}"
        )

    # ------------------------------------------------------------------ view

    def _refresh_overlay(self, *, fit: bool = False) -> None:
        job = self._job
        if job is None:
            self._viewer.set_overlay_lines(None)
            return
        self._viewer.set_overlay_lines(build_toolpath_lines(job, active=self._active, hidden=self._hidden))
        if fit:
            self._viewer.fit_view()

    # ------------------------------------------------------------------ accessors (tests, window)

    @property
    def job(self) -> Job | None:
        return self._job

    @property
    def viewer(self) -> MeshViewer:
        return self._viewer

    @property
    def tree(self) -> QTreeWidget:
        return self._tree

    @property
    def grouping_combo(self) -> QComboBox:
        return self._grouping

    @property
    def auto_plan_checkbox(self) -> QCheckBox:
        return self._auto_box

    @property
    def path_on_top_checkbox(self) -> QCheckBox:
        return self._on_top_box

    @property
    def groups(self) -> tuple[OperationGroup, ...]:
        return self._groups

    @property
    def decisions_text(self) -> str:
        return self._decisions.toPlainText()

    @property
    def details_text(self) -> str:
        return self._details.text()

    @property
    def summary_text(self) -> str:
        return self._summary.text()

    @property
    def selected_operation(self) -> int | None:
        return self._selected

    @property
    def active_operations(self) -> frozenset[int] | None:
        return self._active

    @property
    def overlay(self) -> np.ndarray:
        """The path vertices currently drawn (tests check colours and dimming on these)."""
        return self._viewer._overlay_lines  # noqa: SLF001 - read-only view of what was uploaded

    def select_operation(self, index: int, *, emit: bool = True) -> None:
        """Select one operation in the tree."""
        if self._job is None or not 0 <= index < len(self._job.operations):
            return
        self._select_operation(index, emit=emit)

    def _select_operation(self, index: int, *, emit: bool) -> None:
        # The operation's own row wins over the group that contains it (a group holds several indices).
        candidates = sorted(_walk(self._tree), key=lambda item: len(item.data(0, Qt.ItemDataRole.UserRole) or []))
        for item in candidates:
            indices = item.data(0, Qt.ItemDataRole.UserRole) or []
            if index in indices:
                previous = self._tree.blockSignals(True)
                self._tree.setCurrentItem(item)
                self._tree.blockSignals(previous)
                self._active = frozenset(int(i) for i in indices)
                self._selected = index if len(self._active) == 1 else None
                self._show_details()
                self._refresh_overlay()
                if emit and self._selected is not None:
                    self.operation_changed.emit(self._selected)
                return


def _small_font(widget: QWidget) -> None:
    font = QFont(widget.font())
    font.setPointSizeF(max(8.0, font.pointSizeF() - 1.0))
    widget.setFont(font)


def _walk(tree: QTreeWidget):
    for position in range(tree.topLevelItemCount()):
        parent = tree.topLevelItem(position)
        yield parent
        for child in range(parent.childCount()):
            yield parent.child(child)


def _tint(item: QTreeWidgetItem, color: Color, *, bold: bool = False) -> None:
    qcolor = QColor.fromRgbF(*color[:3])
    for column in range(item.columnCount()):
        item.setForeground(column, qcolor)
    if bold:
        font = QFont()
        font.setBold(True)
        item.setFont(0, font)
