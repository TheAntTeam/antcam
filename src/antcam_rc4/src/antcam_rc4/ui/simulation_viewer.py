"""OpenGL viewer for simulation playback (timeline of material snapshots).

No kernel and no STEP import: it consumes only ``RenderScene`` objects produced by
``antcam_rc4.simulation.render``.
"""

from __future__ import annotations

from collections import OrderedDict

import numpy as np
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QMatrix4x4, QMouseEvent, QOpenGLContext, QWheelEvent
from PySide6.QtOpenGL import (
    QOpenGLBuffer,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLVertexArrayObject,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressDialog,
    QPushButton,
    QSlider,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from antcam_rc4.simulation.demo import build_demo_timeline, demo_job, demo_jobs, demo_tools
from antcam_rc4.simulation.render import RenderMesh, RenderScene, make_scene, material_meshes, vertex_normals
from antcam_rc4.simulation.timeline import SimulationTimeline
from antcam_rc4.ui.camera import OrbitCamera

GL_FLOAT = 0x1406
GL_UNSIGNED_INT = 0x1405
GL_TRIANGLES = 0x0004
GL_LINES = 0x0001
GL_DEPTH_TEST = 0x0B71
GL_BLEND = 0x0BE2
GL_SRC_ALPHA = 0x0302
GL_ONE_MINUS_SRC_ALPHA = 0x0303
GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100
GL_MULTISAMPLE = 0x809D
GL_LINE_SMOOTH = 0x0B20
GL_VENDOR = 0x1F00
GL_RENDERER = 0x1F01

_MESH_VERTEX = """
#version 330 core
layout(location = 0) in vec3 a_position;
layout(location = 1) in vec3 a_normal;
layout(location = 2) in vec3 a_color;
uniform mat4 u_view_projection;
out vec3 v_normal;
out vec3 v_color;
void main() {
    v_normal = a_normal;
    v_color = a_color;
    gl_Position = u_view_projection * vec4(a_position, 1.0);
}
"""

_MESH_FRAGMENT = """
#version 330 core
in vec3 v_normal;
in vec3 v_color;
uniform vec3 u_light_dir;
out vec4 frag_color;
void main() {
    vec3 n = normalize(v_normal);
    if (!gl_FrontFacing) n = -n;
    vec3 light = normalize(-u_light_dir);
    float diffuse = max(dot(n, light), 0.0);
    vec3 color = v_color * (0.30 + 0.82 * diffuse);
    color += vec3(0.06, 0.08, 0.10) * pow(1.0 - abs(n.z), 2.0);
    frag_color = vec4(pow(color, vec3(1.0 / 2.2)), 1.0);
}
"""

_LINE_VERTEX = """
#version 330 core
layout(location = 0) in vec3 a_position;
layout(location = 1) in vec4 a_color;
uniform mat4 u_view_projection;
out vec4 v_color;
void main() {
    v_color = a_color;
    gl_Position = u_view_projection * vec4(a_position, 1.0);
}
"""

_LINE_FRAGMENT = """
#version 330 core
in vec4 v_color;
out vec4 frag_color;
void main() { frag_color = v_color; }
"""


def _flat_vertices(mesh: RenderMesh) -> np.ndarray:
    vertices = mesh.vertices.astype(np.float64, copy=False)
    triangles = mesh.triangles
    if triangles.size == 0:
        return np.empty((0, 9), dtype=np.float32)
    p0 = vertices[triangles[:, 0]]
    p1 = vertices[triangles[:, 1]]
    p2 = vertices[triangles[:, 2]]
    normals = np.cross(p1 - p0, p2 - p0)
    lengths = np.linalg.norm(normals, axis=1)
    valid = lengths > 1e-12
    normals[valid] /= lengths[valid, None]
    normals[~valid] = (0.0, 0.0, 1.0)
    positions = np.stack((p0, p1, p2), axis=1).reshape(-1, 3)
    normal_rows = np.repeat(normals, 3, axis=0)
    # The mesh shader uses RGB; the RenderMesh color is RGBA for line reuse.
    colors = _expanded_colors(mesh, triangles, len(positions))
    return np.concatenate((positions, normal_rows, colors), axis=1).astype(np.float32)


def _expanded_colors(mesh: RenderMesh, triangles: np.ndarray, count: int) -> np.ndarray:
    if mesh.colors is not None and len(mesh.colors) == len(mesh.vertices):
        return mesh.colors[triangles].reshape(-1, 3).astype(np.float32, copy=False)
    return np.tile(np.asarray(mesh.color[:3], dtype=np.float32), (count, 1))


def _build_meshes_with_dialog(parent: QWidget, timeline: SimulationTimeline) -> tuple[tuple[RenderMesh, ...], ...]:
    """Build all playback meshes up front with a modal progress dialog.

    Building them once avoids the previous slow fallback path (a fresh Shapely mesh per frame
    on the UI thread); the modal dialog communicates the one-time cost instead.
    """
    total = len(timeline.frames)
    dialog = QProgressDialog("Preparing simulation frames…", "", 0, total, parent)
    dialog.setWindowTitle("AntCAM")
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    dialog.setMinimumDuration(0)
    dialog.setCancelButton(None)
    dialog.setValue(0)
    meshes: list[tuple[RenderMesh, ...]] = []
    for index, frame in enumerate(timeline.frames):
        meshes.append(material_meshes(frame.snapshot))
        dialog.setValue(index + 1)
    dialog.close()
    return tuple(meshes)


def _mesh_vertices(mesh: RenderMesh) -> np.ndarray:
    """Interleave positions/normals/colors for the shader, keeping provided vertex normals.

    The viewers draw non-indexed (``glDrawArrays``), so the arrays are expanded through
    ``mesh.triangles`` exactly like the flat fallback does.
    """
    if mesh.normals is None or len(mesh.normals) != len(mesh.vertices):
        return _flat_vertices(mesh)
    triangles = mesh.triangles
    positions = mesh.vertices[triangles].reshape(-1, 3).astype(np.float32, copy=False)
    normals = mesh.normals[triangles].reshape(-1, 3).astype(np.float32, copy=False)
    colors = _expanded_colors(mesh, triangles, len(positions))
    return np.concatenate((positions, normals, colors), axis=1).astype(np.float32)


def _mesh_vertices_indexed(mesh: RenderMesh) -> tuple[np.ndarray, np.ndarray]:
    """Compact per-vertex (position, normal, color) rows plus uint32 triangle indices.

    Indexed drawing avoids expanding every triangle's corners on the CPU and uploading them:
    shared vertices are uploaded once, indices reference them.
    """
    vertices = mesh.vertices.astype(np.float32, copy=False)
    count = len(vertices)
    if mesh.normals is not None and len(mesh.normals) == count:
        normals = mesh.normals.astype(np.float32, copy=False)
    else:
        normals = vertex_normals(mesh.vertices, mesh.triangles)
    if mesh.colors is not None and len(mesh.colors) == count:
        colors = mesh.colors.astype(np.float32, copy=False)
    else:
        colors = np.tile(np.asarray(mesh.color[:3], dtype=np.float32), (count, 1))
    interleaved = np.concatenate((vertices, normals, colors), axis=1).astype(np.float32, copy=False)
    indices = mesh.triangles.astype(np.uint32).reshape(-1)
    return interleaved, indices


class _SceneCache:
    """Small LRU cache for precomputed render scenes.

    The GPU draw itself is cheap; rebuilding the Shapely columns and VBO arrays
    every slider tick is not. Cached frames are reused when scrubbing or
    replaying.
    """

    def __init__(self, maxsize: int = 12) -> None:
        self._maxsize = maxsize
        self._items: OrderedDict[tuple[int, bool, bool], RenderScene] = OrderedDict()

    def clear(self) -> None:
        self._items.clear()

    def get(self, key: tuple[int, bool, bool], factory) -> RenderScene:
        scene = self._items.pop(key, None)
        if scene is None:
            scene = factory()
        self._items[key] = scene
        while len(self._items) > self._maxsize:
            self._items.popitem(last=False)
        return scene


class SimulationViewer(QOpenGLWidget):
    """OpenGL viewport for a RenderScene (stock + tool + path)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(640, 480)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self._camera = OrbitCamera()
        self._scene: RenderScene | None = None
        self._gl = None
        self._ready = False
        self._gl_error: str | None = None
        self._mesh_program: QOpenGLShaderProgram | None = None
        self._line_program: QOpenGLShaderProgram | None = None
        self._mesh_vao: QOpenGLVertexArrayObject | None = None
        self._mesh_vbo: QOpenGLBuffer | None = None
        self._mesh_ibo: QOpenGLBuffer | None = None
        self._line_vao: QOpenGLVertexArrayObject | None = None
        self._line_vbo: QOpenGLBuffer | None = None
        self._mesh_vertex_count = 0
        self._mesh_index_count = 0
        self._line_vertex_count = 0
        self._renderer_name = "unknown"
        self._vendor_name = "unknown"
        self._last_mouse = None
        self._drag_mode: str | None = None

    @property
    def error(self) -> str | None:
        return self._gl_error

    @property
    def renderer_name(self) -> str:
        return self._renderer_name

    @property
    def vendor_name(self) -> str:
        return self._vendor_name

    def set_scene(self, scene: RenderScene | None, *, fit: bool = False) -> None:
        self._scene = scene
        if self._ready:
            self._upload_scene()
        if fit and scene is not None:
            self.fit_view()
        self.update()

    def fit_view(self) -> None:
        if self._scene is None:
            return
        aspect = self.width() / max(self.height(), 1)
        self._camera.fit(self._scene.bbox_min, self._scene.bbox_max, aspect)
        self.update()

    def initializeGL(self) -> None:
        context = QOpenGLContext.currentContext()
        self._gl = context.functions() if context is not None else None
        try:
            self._mesh_program = self._compile(_MESH_VERTEX, _MESH_FRAGMENT, solid=True)
            self._line_program = self._compile(_LINE_VERTEX, _LINE_FRAGMENT, solid=False)
            self._mesh_vao = QOpenGLVertexArrayObject()
            self._mesh_vao.create()
            self._mesh_vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
            self._mesh_vbo.create()
            self._mesh_ibo = QOpenGLBuffer(QOpenGLBuffer.Type.IndexBuffer)
            self._mesh_ibo.create()
            self._line_vao = QOpenGLVertexArrayObject()
            self._line_vao.create()
            self._line_vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
            self._line_vbo.create()
        except Exception as exc:  # noqa: BLE001
            self._gl_error = f"{type(exc).__name__}: {exc}"
            self._ready = False
            return
        if self._gl is not None:
            try:
                renderer = self._gl.glGetString(GL_RENDERER)
                vendor = self._gl.glGetString(GL_VENDOR)
                self._renderer_name = (
                    renderer.decode("utf-8", "replace") if isinstance(renderer, (bytes, bytearray)) else str(renderer)
                )
                self._vendor_name = (
                    vendor.decode("utf-8", "replace") if isinstance(vendor, (bytes, bytearray)) else str(vendor)
                )
            except Exception:  # noqa: BLE001
                pass
            self._gl.glEnable(GL_DEPTH_TEST)
            self._gl.glEnable(GL_MULTISAMPLE)
            try:
                self._gl.glEnable(GL_LINE_SMOOTH)
            except Exception:  # noqa: BLE001
                pass
        self._ready = True
        self._upload_scene()

    def _compile(self, vertex_source: str, fragment_source: str, *, solid: bool) -> QOpenGLShaderProgram:
        program = QOpenGLShaderProgram()
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, vertex_source):
            raise RuntimeError(program.log())
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, fragment_source):
            raise RuntimeError(program.log())
        program.bindAttributeLocation("a_position", 0)
        if solid:
            program.bindAttributeLocation("a_normal", 1)
            program.bindAttributeLocation("a_color", 2)
        else:
            program.bindAttributeLocation("a_color", 1)
        if not program.link():
            raise RuntimeError(program.log())
        return program

    def _upload_scene(self) -> None:
        if not self._ready or self._scene is None:
            return
        blocks: list[np.ndarray] = []
        index_blocks: list[np.ndarray] = []
        for mesh in self._scene.meshes:
            interleaved, indices = _mesh_vertices_indexed(mesh)
            if indices.size == 0:
                continue
            offset = sum(len(block) for block in blocks)
            blocks.append(interleaved)
            index_blocks.append(indices + np.uint32(offset))
        mesh_data = np.concatenate(blocks, axis=0) if blocks else np.empty((0, 9), dtype=np.float32)
        index_data = np.concatenate(index_blocks) if index_blocks else np.empty((0,), dtype=np.uint32)
        self._mesh_vertex_count = len(mesh_data)
        self._mesh_index_count = len(index_data)
        if (
            self._mesh_vao is not None
            and self._mesh_vbo is not None
            and self._mesh_ibo is not None
            and self._mesh_program is not None
        ):
            self._mesh_vao.bind()
            self._mesh_vbo.bind()
            self._mesh_vbo.allocate(mesh_data.tobytes(), mesh_data.nbytes)
            self._mesh_ibo.bind()
            self._mesh_ibo.allocate(index_data.tobytes(), index_data.nbytes)
            self._mesh_program.bind()
            self._mesh_program.enableAttributeArray(0)
            self._mesh_program.setAttributeBuffer(0, GL_FLOAT, 0, 3, 9 * 4)
            self._mesh_program.enableAttributeArray(1)
            self._mesh_program.setAttributeBuffer(1, GL_FLOAT, 3 * 4, 3, 9 * 4)
            self._mesh_program.enableAttributeArray(2)
            self._mesh_program.setAttributeBuffer(2, GL_FLOAT, 6 * 4, 3, 9 * 4)
            self._mesh_program.release()
            self._mesh_vao.release()
            self._mesh_vbo.release()
            self._mesh_ibo.release()

        rows: list[tuple[float, float, float, float, float, float, float]] = []
        for line in self._scene.lines:
            rows.append((*line.start, *line.color))
            rows.append((*line.end, *line.color))
        data = np.asarray(rows, dtype=np.float32) if rows else np.empty((0, 7), dtype=np.float32)
        self._line_vertex_count = len(data)
        self._upload(self._line_vao, self._line_vbo, self._line_program, data, stride=7, solid=False)

    def _upload(self, vao, vbo, program, data: np.ndarray, *, stride: int, solid: bool) -> None:
        if vao is None or vbo is None or program is None:
            return
        vao.bind()
        vbo.bind()
        vbo.allocate(data.tobytes(), data.nbytes)
        program.bind()
        program.enableAttributeArray(0)
        program.setAttributeBuffer(0, GL_FLOAT, 0, 3, stride * 4)
        if solid:
            program.enableAttributeArray(1)
            program.setAttributeBuffer(1, GL_FLOAT, 3 * 4, 3, stride * 4)
            program.enableAttributeArray(2)
            program.setAttributeBuffer(2, GL_FLOAT, 6 * 4, 3, stride * 4)
        else:
            program.enableAttributeArray(1)
            program.setAttributeBuffer(1, GL_FLOAT, 3 * 4, 4, stride * 4)
        program.release()
        vbo.release()
        vao.release()

    def paintGL(self) -> None:
        if self._gl is None:
            return
        self._gl.glClearColor(0.055, 0.060, 0.075, 1.0)
        self._gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        self._gl.glViewport(0, 0, self.width(), self.height())
        self._gl.glEnable(GL_DEPTH_TEST)
        if not self._ready:
            return
        aspect = self.width() / max(self.height(), 1)
        mvp = self._camera.view_projection(aspect)
        if self._mesh_index_count and self._mesh_program is not None and self._mesh_vao is not None:
            self._mesh_program.bind()
            self._set_matrix(self._mesh_program, "u_view_projection", mvp)
            self._set_vector(self._mesh_program, "u_light_dir", (-0.45, -0.65, -1.0))
            self._mesh_vao.bind()
            self._gl.glDrawElements(GL_TRIANGLES, self._mesh_index_count, GL_UNSIGNED_INT, 0)
            self._mesh_vao.release()
            self._mesh_program.release()
        if self._line_vertex_count and self._line_program is not None and self._line_vao is not None:
            wireframe = self._scene is not None and self._scene.wireframe
            if wireframe:
                self._gl.glDisable(GL_DEPTH_TEST)
            self._gl.glEnable(GL_BLEND)
            self._gl.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
            self._gl.glDepthMask(False)
            self._line_program.bind()
            self._set_matrix(self._line_program, "u_view_projection", mvp)
            self._line_vao.bind()
            self._gl.glDrawArrays(GL_LINES, 0, self._line_vertex_count)
            self._line_vao.release()
            self._line_program.release()
            self._gl.glDepthMask(True)
            self._gl.glDisable(GL_BLEND)
            if wireframe:
                self._gl.glEnable(GL_DEPTH_TEST)

    def resizeGL(self, width: int, height: int) -> None:
        if self._gl is not None:
            self._gl.glViewport(0, 0, width, height)
        if self._scene is not None:
            self._camera.fit(self._scene.bbox_min, self._scene.bbox_max, width / max(height, 1))

    @staticmethod
    def _set_matrix(program: QOpenGLShaderProgram, name: str, value: QMatrix4x4) -> None:
        location = program.uniformLocation(name.encode("ascii"))
        if location >= 0:
            program.setUniformValue(location, value)

    @staticmethod
    def _set_vector(program: QOpenGLShaderProgram, name: str, value: tuple[float, float, float]) -> None:
        location = program.uniformLocation(name.encode("ascii"))
        if location >= 0:
            program.setUniformValue(location, float(value[0]), float(value[1]), float(value[2]))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._last_mouse = event.position()
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_mode = "orbit"
        elif event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._drag_mode = "pan"
        else:
            self._drag_mode = None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._last_mouse is None or self._drag_mode is None:
            return
        delta = event.position() - self._last_mouse
        self._last_mouse = event.position()
        if self._drag_mode == "orbit":
            self._camera.orbit(delta.x(), delta.y())
        else:
            self._camera.pan(delta.x(), delta.y(), self.width(), self.height())
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        del event
        self._last_mouse = None
        self._drag_mode = None

    def wheelEvent(self, event: QWheelEvent) -> None:
        self._camera.zoom(0.9 if event.angleDelta().y() > 0 else 1.1)
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        del event
        self.fit_view()

    def keyPressEvent(self, event) -> None:  # noqa: ANN001
        if event.key() == Qt.Key.Key_F:
            self.fit_view()
        elif event.key() == Qt.Key.Key_R:
            self._camera.yaw_deg = -45.0
            self._camera.pitch_deg = 28.0
            self.fit_view()
        else:
            super().keyPressEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(960, 720)


class SimulationPanel(QWidget):
    """Embeddable simulation page: viewer, tool chooser and time slider."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._timeline: SimulationTimeline | None = None
        self._tool = None
        self._index = 0
        self._scene_cache = _SceneCache()
        self._syncing_slider = False
        self._playing = False
        self._material_meshes: tuple[tuple[RenderMesh, ...], ...] | None = None

        self._viewer = SimulationViewer(self)
        self._demo_combo = QComboBox(self)
        for job in demo_jobs():
            self._demo_combo.addItem(job.name, job.key)
        self._demo_combo.currentIndexChanged.connect(self._on_demo_changed)
        self._backend_combo = QComboBox(self)
        self._backend_combo.addItem("Smooth columns (view)", "smooth_columns")
        self._backend_combo.addItem("Heightfield (verify)", "heightfield")
        self._backend_combo.currentIndexChanged.connect(self._on_backend_changed)
        self._tool_combo = QComboBox(self)
        for tool in demo_tools():
            self._tool_combo.addItem(
                f"{tool.name}  ·  {tool.kind} Ø{tool.diameter_mm:g} mm",
                tool.key,
            )
        self._tool_combo.currentIndexChanged.connect(self._on_tool_changed)
        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, 0)
        self._slider.valueChanged.connect(self._on_slider)
        self._play_button = QPushButton("Play", self)
        self._play_button.clicked.connect(self.play)
        self._reset_button = QPushButton("Reset", self)
        self._reset_button.clicked.connect(self.reset)
        self._path_check = QCheckBox("Toolpath", self)
        self._path_check.setChecked(True)
        self._path_check.stateChanged.connect(self._refresh_scene)
        self._wire_check = QCheckBox("Wireframe", self)
        self._wire_check.setChecked(False)
        self._wire_check.stateChanged.connect(self._refresh_scene)
        self._status = QLabel(self)
        self._status.setWordWrap(True)

        demo_row = QHBoxLayout()
        demo_row.addWidget(QLabel("Demo", self))
        demo_row.addWidget(self._demo_combo, 3)
        demo_row.addWidget(QLabel("Tool", self))
        demo_row.addWidget(self._tool_combo, 3)
        demo_row.addWidget(QLabel("Backend", self))
        demo_row.addWidget(self._backend_combo, 3)
        controls = QHBoxLayout()
        controls.addWidget(self._play_button)
        controls.addWidget(self._reset_button)
        controls.addWidget(self._path_check)
        controls.addWidget(self._wire_check)
        controls.addWidget(self._slider, 5)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self._viewer, 1)
        layout.addLayout(demo_row)
        layout.addLayout(controls)
        layout.addWidget(self._status)

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._status.setText("Select the Simulation tab to build the demo timeline.")

    def ensure_loaded(self) -> None:
        if self._timeline is None:
            self._load_tool(self._tool_combo.currentData())

    def showEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        super().showEvent(event)
        self.ensure_loaded()

    def _load_tool(self, key: str | None) -> None:
        if not key:
            return
        demo_key = self._demo_combo.currentData() or "pocket"
        backend_name = self._backend_combo.currentData() or "smooth_columns"
        self._timer.stop()
        self._playing = False
        self._play_button.setText("Play")
        self._status.setText(f"Building timeline for {key}…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            timeline, tool = build_demo_timeline(demo_key=demo_key, tool_key=key, backend_name=backend_name)
        finally:
            QApplication.restoreOverrideCursor()
        self._timeline = timeline
        self._tool = tool
        self._scene_cache.clear()
        self._material_meshes = _build_meshes_with_dialog(self, timeline)
        self._slider.setRange(0, max(0, len(timeline.frames) - 1))
        self._show_frame(0, fit=True)

    def _show_frame(self, index: int, *, fit: bool = False) -> None:
        timeline, tool = self._timeline, self._tool
        if timeline is None or tool is None:
            return
        index = max(0, min(index, len(timeline.frames) - 1))
        self._index = index
        frame = timeline.frames[index]
        path_on = self._path_check.isChecked()
        wire_on = self._wire_check.isChecked()

        precomputed = self._material_meshes[index] if self._material_meshes is not None else None

        def factory() -> RenderScene:
            return make_scene(
                frame.snapshot,
                tool,
                frame.tip,
                path_segments=timeline.path_segments if path_on else (),
                wireframe=wire_on,
                precomputed_meshes=precomputed,
            )

        scene = self._scene_cache.get((index, path_on, wire_on), factory)
        self._viewer.set_scene(scene, fit=fit)
        self._syncing_slider = True
        self._slider.setValue(index)
        self._syncing_slider = False
        self._status.setText(
            f"frame {index + 1}/{len(timeline.frames)} · "
            f"{tool.kind} Ø{tool.diameter_mm:g} mm · "
            f"tip ({frame.tip[0]:.1f}, {frame.tip[1]:.1f}, {frame.tip[2]:.1f}) · "
            f"volume {frame.volume_mm3:.0f} mm³"
        )

    def _refresh_scene(self, _state: int = 0) -> None:
        self._show_frame(self._index)

    def _on_demo_changed(self, _index: int) -> None:
        demo_key = self._demo_combo.currentData()
        if not demo_key:
            return
        job = demo_job(demo_key)
        index = self._tool_combo.findData(job.tool_key)
        if index >= 0:
            blocked = self._tool_combo.blockSignals(True)
            self._tool_combo.setCurrentIndex(index)
            self._tool_combo.blockSignals(blocked)
        self._load_tool(self._tool_combo.currentData())

    def _on_backend_changed(self, _index: int) -> None:
        self._load_tool(self._tool_combo.currentData())

    def _on_tool_changed(self, _index: int) -> None:
        self._load_tool(self._tool_combo.currentData())

    def _on_slider(self, value: int) -> None:
        if self._syncing_slider:
            return
        self.pause()
        self._show_frame(value)

    def play(self) -> None:
        self.ensure_loaded()
        if self._timeline is None:
            return
        if self._index >= len(self._timeline.frames) - 1:
            self._show_frame(0)
        self._playing = True
        self._timer.start()
        self._play_button.setText("Pause")

    def pause(self) -> None:
        self._playing = False
        self._timer.stop()
        self._play_button.setText("Play")

    def reset(self) -> None:
        self.pause()
        self._show_frame(0, fit=True)

    def _tick(self) -> None:
        if self._timeline is None:
            return
        if self._index >= len(self._timeline.frames) - 1:
            self.pause()
            return
        self._show_frame(self._index + 1)


class SimulationWindow(QMainWindow):
    """Playback window: play/pause/reset, tool and remaining stock."""

    def __init__(
        self,
        timeline: SimulationTimeline,
        tool,
        parent=None,
        *,
        wireframe: bool = False,
    ) -> None:
        super().__init__(parent)
        self._timeline = timeline
        self._tool = tool
        self._index = 0
        self._scene_cache = _SceneCache()
        self._material_meshes: tuple[tuple[RenderMesh, ...], ...] | None = None
        self._build_meshes(timeline)
        self.setWindowTitle("AntCAM RC4 — simulation")
        self.resize(1180, 760)
        self._viewer = SimulationViewer(self)
        self.setCentralWidget(self._viewer)
        self._timer = QTimer(self)
        self._timer.setInterval(max(16, int(timeline.frame_interval_s * 1000.0)))
        self._timer.timeout.connect(self._tick)
        toolbar = QToolBar("Simulation", self)
        toolbar.setMovable(False)
        self._play_action = QAction("Play", self)
        self._play_action.triggered.connect(self.play)
        self._reset_action = QAction("Reset", self)
        self._reset_action.triggered.connect(self.reset)
        self._wire_check = QCheckBox("Wireframe", self)
        self._wire_check.setChecked(wireframe)
        self._wire_check.stateChanged.connect(self._refresh_scene)
        toolbar.addAction(self._play_action)
        toolbar.addAction(self._reset_action)
        toolbar.addWidget(self._wire_check)
        self.addToolBar(toolbar)
        self._status = QLabel(self)
        self.statusBar().addWidget(self._status, 1)
        self._show_frame(0, fit=True)

    def _build_meshes(self, timeline: SimulationTimeline) -> None:
        self._material_meshes = _build_meshes_with_dialog(self, timeline)

    def _show_frame(self, index: int, *, fit: bool = False) -> None:
        index = max(0, min(index, len(self._timeline.frames) - 1))
        self._index = index
        frame = self._timeline.frames[index]
        wire_on = self._wire_check.isChecked()
        precomputed = self._material_meshes[index] if self._material_meshes is not None else None

        def factory() -> RenderScene:
            return make_scene(
                frame.snapshot,
                self._tool,
                frame.tip,
                path_segments=self._timeline.path_segments,
                wireframe=wire_on,
                precomputed_meshes=precomputed,
            )

        scene = self._scene_cache.get((index, True, wire_on), factory)
        self._viewer.set_scene(scene, fit=fit)
        self._status.setText(
            f"frame {index + 1}/{len(self._timeline.frames)} · "
            f"tip ({frame.tip[0]:.1f}, {frame.tip[1]:.1f}, {frame.tip[2]:.1f}) · "
            f"volume {frame.volume_mm3:.0f} mm³"
        )

    def play(self) -> None:
        if self._index >= len(self._timeline.frames) - 1:
            self._show_frame(0)
        self._timer.start()
        self._play_action.setText("Pause")
        self._play_action.triggered.disconnect()
        self._play_action.triggered.connect(self.pause)

    def pause(self) -> None:
        self._timer.stop()
        self._play_action.setText("Play")
        self._play_action.triggered.disconnect()
        self._play_action.triggered.connect(self.play)

    def reset(self) -> None:
        self._timer.stop()
        self._play_action.setText("Play")
        try:
            self._play_action.triggered.disconnect()
        except RuntimeError:
            pass
        self._play_action.triggered.connect(self.play)
        self._show_frame(0, fit=True)

    def _refresh_scene(self, _state: int = 0) -> None:
        self._show_frame(self._index)

    def _tick(self) -> None:
        if self._index >= len(self._timeline.frames) - 1:
            self.pause()
            return
        self._show_frame(self._index + 1)


def run_viewer(timeline: SimulationTimeline, tool, *, wireframe: bool = False) -> int:
    import sys

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv)
    window = SimulationWindow(timeline, tool, wireframe=wireframe)
    window.show()
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    """``antcam-sim-view``: open the 3D playback of a demo job."""
    import argparse

    parser = argparse.ArgumentParser(description="AntCAM simulation playback (demo jobs)")
    parser.add_argument("--demo", choices=[job.key for job in demo_jobs()], default="pocket")
    parser.add_argument("--tool-diameter", type=float, default=None, help="flat tool diameter (pocket demo)")
    parser.add_argument("--base-cell", type=float, default=10.0)
    parser.add_argument("--min-cell", type=float, default=0.25)
    parser.add_argument("--stepover", type=float, default=2.0)
    parser.add_argument("--floor", type=float, default=6.0)
    parser.add_argument("--wireframe", action="store_true", help="show the simulation mesh wireframe")
    parser.add_argument(
        "--backend",
        choices=["smooth_columns", "heightfield"],
        default="smooth_columns",
        help="material representation: smooth_columns (view) or heightfield (verification)",
    )
    args = parser.parse_args(argv)
    timeline, tool = build_demo_timeline(
        demo_key=args.demo,
        tool_diameter_mm=args.tool_diameter if args.demo == "pocket" else None,
        base_cell_mm=args.base_cell,
        min_cell_mm=args.min_cell,
        stepover_mm=args.stepover,
        floor_z=args.floor,
        backend_name=args.backend,
    )
    return run_viewer(timeline, tool, wireframe=args.wireframe)


__all__ = ["SimulationPanel", "SimulationViewer", "SimulationWindow", "main", "run_viewer"]
