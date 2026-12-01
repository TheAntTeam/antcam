"""Main window for the RC4 STEP viewer."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QSplitter,
    QStackedLayout,
    QTabWidget,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from antcam_rc4.step_import import StepModel, import_step
from antcam_rc4.ui.simulation_viewer import SimulationPanel
from antcam_rc4.ui.viewer import MeshViewer

__all__ = ["MainWindow"]

_STEP_SUFFIXES = {".step", ".stp"}


class StepLoadWorker(QObject):
    """Import one STEP file off the GUI thread."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, path: Path) -> None:
        super().__init__()
        self._path = path

    @Slot()
    def run(self) -> None:
        try:
            model = import_step(self._path)
        except Exception as exc:  # noqa: BLE001 - surfaced as a dialog
            self.failed.emit(str(exc))
            return
        self.finished.emit(model)


class MainWindow(QMainWindow):
    """Open a STEP file, tessellate it and show it in the 3D viewport."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("AntCAM RC4 — STEP viewer")
        self.resize(1280, 820)
        self.setAcceptDrops(True)

        self._last_dir = Path.home()
        self._model: StepModel | None = None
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

        self._simulation_page = SimulationPanel(self)
        self._tabs = QTabWidget(self)
        self._tabs.addTab(splitter, "STEP")
        self._tabs.addTab(self._simulation_page, "Simulation")
        self.setCentralWidget(self._tabs)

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
        self._triangles_value = self._value_label()
        self._vertices_value = self._value_label()
        self._size_value = self._value_label()
        self._bbox_value = self._value_label()
        self._time_value = self._value_label()
        self._warnings_value = self._value_label()
        self._info_form.addRow("File", self._file_value)
        self._info_form.addRow("Bodies", self._bodies_value)
        self._info_form.addRow("Faces", self._faces_value)
        self._info_form.addRow("Triangles", self._triangles_value)
        self._info_form.addRow("Vertices", self._vertices_value)
        self._info_form.addRow("Size", self._size_value)
        self._info_form.addRow("Bounds", self._bbox_value)
        self._info_form.addRow("Import", self._time_value)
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
        self._set_busy(True)
        self._status.setText(f"Importing {path.name}…")

        thread = QThread(self)
        worker = StepLoadWorker(path)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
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

    @Slot(object)
    def _on_loaded(self, model: StepModel) -> None:
        self._model = model
        self._tabs.setCurrentIndex(0)
        self._viewer.set_model(model)
        self._stack.setCurrentWidget(self._viewer)
        self._update_info(model)
        self._status.setText(
            f"Loaded {model.path.name} — {model.triangle_count:,} triangles in {model.import_seconds:.2f}s"
        )
        self.setWindowTitle(f"AntCAM RC4 — {model.path.name}")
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
        self._progress.setVisible(busy)
        self._open_action.setEnabled(not busy)
        self._close_action.setEnabled(not busy)
        self._fit_action.setEnabled(not busy)
        self._reset_action.setEnabled(not busy)

    def _on_close_model(self) -> None:
        self._model = None
        self._viewer.clear()
        self._stack.setCurrentWidget(self._placeholder)
        self._reset_info()
        self._status.setText("Ready — open a STEP file")
        self.setWindowTitle("AntCAM RC4 — STEP viewer")

    def _update_info(self, model: StepModel) -> None:
        self._file_value.setText(str(model.path))
        self._bodies_value.setText(str(len(model.bodies)))
        self._faces_value.setText(f"{model.face_count:,}")
        self._triangles_value.setText(f"{model.triangle_count:,}")
        self._vertices_value.setText(f"{model.vertex_count:,}")
        sx, sy, sz = model.size_mm
        self._size_value.setText(f"{sx:.2f} × {sy:.2f} × {sz:.2f} mm")
        self._bbox_value.setText(
            f"({model.bbox_min[0]:.2f}, {model.bbox_min[1]:.2f}, {model.bbox_min[2]:.2f}) → "
            f"({model.bbox_max[0]:.2f}, {model.bbox_max[1]:.2f}, {model.bbox_max[2]:.2f})"
        )
        self._time_value.setText(
            f"{model.import_seconds:.2f}s  (tolerance {model.tolerance_mm:g} mm, "
            f"angle {model.angular_deflection_deg:g}°)"
        )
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
            self._warnings_value,
        ):
            label.setText("—")
        self._body_tree.clear()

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
    def _show_simulation(self) -> None:
        self._tabs.setCurrentWidget(self._simulation_page)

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
