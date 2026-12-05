"""Main window: STEP import through the kernel, feature list, 3D viewport, simulation tab."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFormLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QSplitter,
    QStackedLayout,
    QStackedWidget,
    QTabWidget,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
    QVBoxLayout,
    QWidget,
)

from antcam_rc4 import preferences
from antcam_rc4.features.describe import KIND_LABELS, feature_summary
from antcam_rc4.features.models import FeatureKind, MachiningFeature
from antcam_rc4.geometry import STEP_SUFFIXES, PartModel
from antcam_rc4.part import PartAnalysis, analyze_part
from antcam_rc4.ui.sdf_gpu_viewer import SdfGpuPanel
from antcam_rc4.ui.toolpath_viewer import ToolpathPanel
from antcam_rc4.ui.viewer import MeshViewer

__all__ = ["MainWindow"]

_STEP_SUFFIXES = STEP_SUFFIXES
_FEATURE_ROLE = Qt.ItemDataRole.UserRole
# Kinds listed first in the feature tree; planar faces and contours are many and less interesting.
_KIND_ORDER = (
    FeatureKind.HOLE,
    FeatureKind.POCKET,
    FeatureKind.SLOT,
    FeatureKind.BOSS,
    FeatureKind.CHAMFER,
    FeatureKind.FILLET,
    FeatureKind.FREEFORM,
    FeatureKind.CONTOUR,
    FeatureKind.FACE_PLANAR,
)


class StepLoadWorker(QObject):
    """Import one STEP file and recognize its features off the GUI thread."""

    progress = Signal(str, int, int)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, path: Path) -> None:
        super().__init__()
        self._path = path

    @Slot()
    def run(self) -> None:
        try:
            result = analyze_part(self._path, progress=self.progress.emit)
        except Exception as exc:  # noqa: BLE001 - surfaced as a dialog
            self.failed.emit(str(exc))
            return
        self.finished.emit(result)


class MainWindow(QMainWindow):
    """Open a STEP file, tessellate it and show it in the 3D viewport."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("AntCAM RC4 — STEP viewer")
        self.resize(1280, 820)
        self.setAcceptDrops(True)

        # Reopen the file dialog where the last STEP came from, even after a restart.
        self._last_dir = preferences.load().last_step_dir or Path.home()
        self._model: PartModel | None = None
        self._result: PartAnalysis | None = None
        self._thread: QThread | None = None
        self._worker: StepLoadWorker | None = None

        self._viewer = MeshViewer(self)
        self._placeholder = QLabel(
            "Open a STEP file to start\n\nFile → Open STEP…   (Ctrl+O)\nor drop a .step / .stp file here",
            self,
        )
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setObjectName("placeholder")

        self._stack = QStackedLayout()
        self._stack.addWidget(self._placeholder)
        self._stack.addWidget(self._viewer)
        self._stack.setCurrentWidget(self._placeholder)

        viewport_page = QWidget(self)
        viewport_layout = QVBoxLayout(viewport_page)
        viewport_layout.setContentsMargins(0, 0, 0, 0)
        viewport_layout.addLayout(self._stack)

        info_page = self._build_info_page()
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(viewport_page)
        splitter.addWidget(info_page)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([940, 340])

        # The tab *is* `antcam-sdf-gpu`: same engine, same defaults (compute carving on the GPU,
        # translucent cutter, holder collision trace). Not a second, mesh-based playback.
        #
        # It has no scene of its own: demos are gone from the product. Until a plan exists the tab shows
        # an empty state, and the panel is built the first time a job arrives.
        self._simulation_page: SdfGpuPanel | None = None
        self._simulation_stack = QStackedWidget(self)
        self._simulation_empty = QLabel(
            "Nessun percorso da simulare.\nGenera il piano nel tab CAM: le operazioni arriveranno qui.",
            self,
        )
        self._simulation_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._simulation_stack.addWidget(self._simulation_empty)
        # The CAM tab generates the path and shows it around the part; the Simulation tab plays it.
        self._toolpath_page = ToolpathPanel(self)
        self._toolpath_page.job_ready.connect(self._on_job_ready)
        self._toolpath_page.operation_changed.connect(self._on_operation_changed)
        self._tabs = QTabWidget(self)
        self._tabs.addTab(splitter, "STEP")
        self._tabs.addTab(self._toolpath_page, "CAM")
        self._tabs.addTab(self._simulation_stack, "Simulation")
        self._tabs.currentChanged.connect(self._on_tab_changed)
        self.setCentralWidget(self._tabs)
        # Loading a job into the simulation rebuilds its grid: do it when the tab is shown, never on a click
        # in the CAM tab (where selecting an operation must stay instant).
        self._pending_job: tuple[object, int] | None = None

        self._status = QLabel("Ready — open a STEP file", self)
        self.statusBar().addWidget(self._status, 1)
        self._progress = QProgressBar(self)
        self._progress.setRange(0, 0)
        self._progress.setFixedWidth(160)
        self._progress.setVisible(False)
        self.statusBar().addPermanentWidget(self._progress)

        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._set_busy(False)

    # ------------------------------------------------------------------ UI
    def _build_info_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)

        title = QLabel("STEP model", page)
        title.setObjectName("panelTitle")
        layout.addWidget(title)

        self._info_form = QFormLayout()
        self._info_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self._file_value = self._value_label()
        self._bodies_value = self._value_label()
        self._faces_value = self._value_label()
        self._edges_value = self._value_label()
        self._triangles_value = self._value_label()
        self._vertices_value = self._value_label()
        self._size_value = self._value_label()
        self._bbox_value = self._value_label()
        self._time_value = self._value_label()
        self._schema_value = self._value_label()
        self._warnings_value = self._value_label()
        self._info_form.addRow("File", self._file_value)
        self._info_form.addRow("Bodies", self._bodies_value)
        self._info_form.addRow("Faces", self._faces_value)
        self._info_form.addRow("Edges", self._edges_value)
        self._info_form.addRow("Triangles", self._triangles_value)
        self._info_form.addRow("Vertices", self._vertices_value)
        self._info_form.addRow("Size", self._size_value)
        self._info_form.addRow("Bounds", self._bbox_value)
        self._info_form.addRow("Import", self._time_value)
        self._info_form.addRow("Schema", self._schema_value)
        self._info_form.addRow("Warnings", self._warnings_value)
        layout.addLayout(self._info_form)

        self._body_tree = QTreeWidget(page)
        self._body_tree.setHeaderLabels(["Body", "Faces", "Triangles", "Vertices"])
        self._body_tree.setRootIsDecorated(False)
        self._body_tree.setAlternatingRowColors(True)
        self._body_tree.setUniformRowHeights(True)
        header = self._body_tree.header()
        header.setStretchLastSection(False)
        header.resizeSection(0, 150)
        header.resizeSection(1, 56)
        header.resizeSection(2, 72)
        header.resizeSection(3, 72)
        layout.addWidget(self._body_tree, 1)

        features_title = QLabel("Features", page)
        features_title.setObjectName("panelTitle")
        layout.addWidget(features_title)
        self._feature_tree = QTreeWidget(page)
        self._feature_tree.setHeaderLabels(["Feature", "Conf."])
        self._feature_tree.setAlternatingRowColors(True)
        self._feature_tree.setUniformRowHeights(True)
        feature_header = self._feature_tree.header()
        feature_header.setStretchLastSection(False)
        feature_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        feature_header.resizeSection(1, 48)
        self._feature_tree.itemSelectionChanged.connect(self._on_feature_selection)
        layout.addWidget(self._feature_tree, 2)

        hint = QLabel(
            "Controls: drag sinistro orbita · drag centrale/destro pan · rotella zoom · F fit · R reset",
            page,
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return page

    @staticmethod
    def _value_label() -> QLabel:
        label = QLabel("—")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    def _build_actions(self) -> None:
        self._open_action = QAction("&Open STEP…", self)
        self._open_action.setShortcut(QKeySequence.StandardKey.Open)
        self._open_action.triggered.connect(self._on_open)

        self._close_action = QAction("&Close model", self)
        self._close_action.triggered.connect(self._on_close_model)

        self._fit_action = QAction("&Fit view", self)
        self._fit_action.setShortcut("F")
        self._fit_action.triggered.connect(self._viewer.fit_view)

        self._reset_action = QAction("&Reset view", self)
        self._reset_action.setShortcut("R")
        self._reset_action.triggered.connect(self._viewer.reset_view)

        self._quit_action = QAction("E&xit", self)
        self._quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        self._quit_action.triggered.connect(self.close)

        self._help_action = QAction("&Controls", self)
        self._help_action.triggered.connect(self._show_help)

        self._simulation_action = QAction("&Simulation demo", self)
        self._simulation_action.triggered.connect(self._show_simulation)

        self._plan_action = QAction("&Pianifica", self)
        self._plan_action.setShortcut(QKeySequence("Ctrl+P"))
        self._plan_action.setToolTip("Genera il percorso dalle feature riconosciute e mettilo in simulazione")
        self._plan_action.setEnabled(False)
        self._plan_action.triggered.connect(self._plan)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self._open_action)
        file_menu.addAction(self._close_action)
        file_menu.addSeparator()
        file_menu.addAction(self._quit_action)

        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(self._fit_action)
        view_menu.addAction(self._reset_action)
        view_menu.addSeparator()
        view_menu.addAction(self._simulation_action)

        cam_menu = self.menuBar().addMenu("&CAM")
        cam_menu.addAction(self._plan_action)

        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(self._help_action)

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Main", self)
        toolbar.setMovable(False)
        toolbar.addAction(self._open_action)
        toolbar.addAction(self._close_action)
        toolbar.addSeparator()
        toolbar.addAction(self._fit_action)
        toolbar.addAction(self._reset_action)
        toolbar.addSeparator()
        toolbar.addAction(self._plan_action)
        toolbar.addAction(self._simulation_action)
        self.addToolBar(toolbar)

    # ------------------------------------------------------------------ loading
    def _on_open(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open STEP file",
            str(self._last_dir),
            "STEP files (*.step *.stp);;All files (*)",
        )
        if path:
            self.load_path(Path(path))

    def load_path(self, path: Path) -> None:
        """Validate ``path`` and start a background STEP import."""
        path = Path(path)
        if path.suffix.lower() not in _STEP_SUFFIXES:
            QMessageBox.warning(self, "Unsupported file", f"Not a STEP file:\n{path}")
            return
        if self._thread is not None:
            self._status.setText("An import is already running — wait for it to finish")
            return
        if not path.is_file():
            QMessageBox.warning(self, "File not found", str(path))
            return

        self._last_dir = path.parent
        preferences.remember_step_dir(self._last_dir)
        self._set_busy(True)
        self._status.setText(f"Importing {path.name}…")

        thread = QThread(self)
        worker = StepLoadWorker(path)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_loaded)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_thread_finished)
        self._thread = thread
        self._worker = worker
        thread.start()

    @Slot(str, int, int)
    def _on_progress(self, stage: str, done: int, total: int) -> None:
        if total > 0:
            self._progress.setRange(0, total)
            self._progress.setValue(done)
        label = "Reading" if stage == "read" else "Tessellating"
        self._status.setText(f"{label}… {done}/{total}" if total else f"{label}…")

    @Slot(object)
    def _on_loaded(self, result: PartAnalysis) -> None:
        model = result.model
        self._model = model
        self._result = result
        self._tabs.setCurrentIndex(0)
        self._viewer.set_model(model)
        self._stack.setCurrentWidget(self._viewer)
        self._update_info(model)
        self._update_features(result)
        self._status.setText(
            f"Loaded {model.path.name} — {model.triangle_count:,} triangles in {model.import_seconds:.2f}s, "
            f"{result.feature_count} features in {result.feature_seconds:.2f}s"
        )
        self.setWindowTitle(f"AntCAM RC4 — {model.path.name}")
        self._pending_job = None
        self._toolpath_page.set_analysis(result)
        self._plan_action.setEnabled(True)
        self._plan_action.setToolTip(f"Genera il percorso di {model.path.name} e mettilo in simulazione")
        self._viewer.setFocus()

    @Slot(str)
    def _on_failed(self, message: str) -> None:
        self._status.setText("STEP import failed")
        QMessageBox.critical(self, "STEP import failed", message)

    @Slot()
    def _on_thread_finished(self) -> None:
        self._thread = None
        self._worker = None
        self._set_busy(False)
        if self._model is None:
            self._status.setText("Ready — open a STEP file")

    def _set_busy(self, busy: bool) -> None:
        self._progress.setRange(0, 0)
        self._progress.setVisible(busy)
        self._open_action.setEnabled(not busy)
        self._close_action.setEnabled(not busy)
        self._fit_action.setEnabled(not busy)
        self._reset_action.setEnabled(not busy)

    def _on_close_model(self) -> None:
        self._model = None
        self._result = None
        self._pending_job = None
        self._toolpath_page.set_analysis(None)
        self._plan_action.setEnabled(False)
        self._result = None
        self._viewer.clear()
        self._stack.setCurrentWidget(self._placeholder)
        self._reset_info()
        self._status.setText("Ready — open a STEP file")
        self.setWindowTitle("AntCAM RC4 — STEP viewer")

    def _update_info(self, model: PartModel) -> None:
        self._file_value.setText(str(model.path))
        self._bodies_value.setText(str(len(model.bodies)))
        self._faces_value.setText(f"{model.face_count:,}")
        self._edges_value.setText(f"{model.edge_count:,}")
        self._triangles_value.setText(f"{model.triangle_count:,}")
        self._vertices_value.setText(f"{model.vertex_count:,}")
        sx, sy, sz = model.size_mm
        self._size_value.setText(f"{sx:.2f} × {sy:.2f} × {sz:.2f} mm")
        self._bbox_value.setText(
            f"({model.bbox_min[0]:.2f}, {model.bbox_min[1]:.2f}, {model.bbox_min[2]:.2f}) → "
            f"({model.bbox_max[0]:.2f}, {model.bbox_max[1]:.2f}, {model.bbox_max[2]:.2f})"
        )
        self._time_value.setText(
            f"read {model.read_seconds:.2f}s + mesh {model.mesh_seconds:.2f}s  "
            f"(tolerance {model.tolerance_mm:g} mm, angle {model.angle_deg:g}°)"
        )
        self._schema_value.setText(" · ".join(part for part in (model.schema, model.system) if part) or "—")
        self._warnings_value.setText("\n".join(model.warnings) if model.warnings else "none")

        self._body_tree.clear()
        for body in model.bodies:
            item = QTreeWidgetItem(
                [
                    body.name,
                    f"{body.face_count:,}",
                    f"{body.triangle_count:,}",
                    f"{body.vertex_count:,}",
                ]
            )
            self._body_tree.addTopLevelItem(item)

    def _reset_info(self) -> None:
        for label in (
            self._file_value,
            self._bodies_value,
            self._faces_value,
            self._triangles_value,
            self._vertices_value,
            self._size_value,
            self._bbox_value,
            self._time_value,
            self._schema_value,
            self._edges_value,
            self._warnings_value,
        ):
            label.setText("—")
        self._body_tree.clear()
        self._feature_tree.clear()

    # ------------------------------------------------------------------ features
    def _update_features(self, result: PartAnalysis) -> None:
        self._feature_tree.clear()
        if result.feature_warnings:
            current = self._warnings_value.text()
            extra = "\n".join(result.feature_warnings)
            self._warnings_value.setText(extra if current in {"", "none", "—"} else f"{current}\n{extra}")
        multi_body = len(result.model.bodies) > 1
        for body, graph in zip(result.model.bodies, result.graphs, strict=True):
            if graph is None:
                continue
            body_item: QTreeWidgetItem | None = None
            if multi_body:
                body_item = QTreeWidgetItem([f"{body.name} ({len(graph.features)})", ""])
                self._feature_tree.addTopLevelItem(body_item)
            for kind in _KIND_ORDER:
                features = graph.by_kind(kind)
                if not features:
                    continue
                group = QTreeWidgetItem([f"{KIND_LABELS[kind]} ({len(features)})", ""])
                group.setData(0, _FEATURE_ROLE, (body.index, _faces_of(features)))
                if body_item is None:
                    self._feature_tree.addTopLevelItem(group)
                else:
                    body_item.addChild(group)
                for feature in features:
                    item = QTreeWidgetItem([feature_summary(feature), f"{feature.confidence:.2f}"])
                    item.setData(0, _FEATURE_ROLE, (body.index, frozenset(feature.face_indices)))
                    item.setToolTip(0, "\n".join((feature.id, *feature.evidence, *feature.warnings)))
                    group.addChild(item)
                group.setExpanded(kind not in {FeatureKind.CONTOUR, FeatureKind.FACE_PLANAR})
            if body_item is not None:
                body_item.setExpanded(True)

    @Slot()
    def _on_feature_selection(self) -> None:
        highlight: dict[int, set[int]] = {}
        for item in self._feature_tree.selectedItems():
            data = item.data(0, _FEATURE_ROLE)
            if not data:
                continue
            body_index, faces = data
            highlight.setdefault(body_index, set()).update(faces)
        self._viewer.set_highlight({body: frozenset(faces) for body, faces in highlight.items()})

    def feature_items(self) -> list[QTreeWidgetItem]:
        """All feature rows (leaves) of the feature tree, for tests and automation."""
        items: list[QTreeWidgetItem] = []
        iterator = QTreeWidgetItemIterator(self._feature_tree)
        while iterator.value():
            item = iterator.value()
            if item.childCount() == 0 and item.data(0, _FEATURE_ROLE):
                items.append(item)
            iterator += 1
        return items

    # ------------------------------------------------------------------ drag & drop
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if any(self._is_step_url(url.toLocalFile()) for url in event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            path = Path(url.toLocalFile())
            if path.suffix.lower() in _STEP_SUFFIXES:
                event.acceptProposedAction()
                self.load_path(path)
                return
        event.ignore()

    @staticmethod
    def _is_step_url(path: str) -> bool:
        return Path(path).suffix.lower() in _STEP_SUFFIXES

    # ------------------------------------------------------------------ misc
    def _plan(self) -> None:
        """Generate the path in the CAM tab; the Simulation tab gets the same job."""
        if self._result is None or self._model is None:
            self._status.setText("Carica un STEP prima di pianificare")
            return
        self._tabs.setCurrentWidget(self._toolpath_page)
        job = self._toolpath_page.plan()
        if job is None:
            self._status.setText("Pianificazione non riuscita: vedi il messaggio nel tab CAM")
            return
        if not job.operations:
            self._status.setText("Nessuna operazione pianificabile: vedi le decisioni nel tab CAM")
            return
        self._status.setText(self._toolpath_page.summary_text)

    def _on_job_ready(self, job) -> None:
        """The plan produced a job: the Simulation tab plays it, operation by operation."""
        if not job.operations:
            return
        self._pending_job = (job, -1)
        if self._tabs.currentWidget() is self._simulation_stack:
            self._flush_pending_job()

    def _on_operation_changed(self, index: int) -> None:
        """Only remember the choice: the simulation pays for it when the tab is actually shown."""
        job = self._toolpath_page.job
        if job is None or not job.operations:
            return
        self._pending_job = (job, index)
        if self._tabs.currentWidget() is self._simulation_stack:
            self._flush_pending_job()
        else:
            self._status.setText(f"Operazione {index + 1} selezionata — apri Simulation per giocarla")

    def _on_tab_changed(self, index: int) -> None:
        if self._tabs.widget(index) is self._simulation_stack:
            self._flush_pending_job()

    def _ensure_simulation_page(self, job) -> SdfGpuPanel:
        """Build the GPU panel on first use: the product never opens with a demo scene loaded."""
        if self._simulation_page is None:
            self._simulation_page = SdfGpuPanel.from_job(job, parent=self)
            self._simulation_stack.addWidget(self._simulation_page)
            self._simulation_stack.setCurrentWidget(self._simulation_page)
        return self._simulation_page

    def _flush_pending_job(self) -> None:
        """Hand the remembered job to the simulation tab, once, with the wait cursor showing."""
        pending, self._pending_job = self._pending_job, None
        if pending is None:
            return
        job, index = pending
        page = self._ensure_simulation_page(job)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            # -1 means "the whole job": play the operations in plan order, one tool each.
            page.load_job(job, int(index))
        finally:
            QApplication.restoreOverrideCursor()
        self._status.setText(page.status_text)

    def _show_simulation(self) -> None:
        self._tabs.setCurrentWidget(self._simulation_stack)

    def _show_help(self) -> None:
        QMessageBox.information(
            self,
            "Controls",
            "Open STEP: Ctrl+O or drag & drop\n"
            "Orbit: left drag\n"
            "Pan: middle or right drag\n"
            "Zoom: mouse wheel\n"
            "Fit: F\n"
            "Reset view: R",
        )

    def closeEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait(2000)
        super().closeEvent(event)


def _faces_of(features: tuple[MachiningFeature, ...]) -> frozenset[int]:
    return frozenset(face for feature in features for face in feature.face_indices)
