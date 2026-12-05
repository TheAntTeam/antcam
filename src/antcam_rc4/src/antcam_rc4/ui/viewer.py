"""OpenGL viewer for imported parts: flat-shaded B-rep display mesh, B-rep edges, face highlight."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QMatrix4x4, QMouseEvent, QOpenGLContext, QWheelEvent
from PySide6.QtOpenGL import (
    QOpenGLBuffer,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLVertexArrayObject,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from antcam_rc4.geometry import PartModel, flat_triangle_data
from antcam_rc4.ui.camera import OrbitCamera

__all__ = ["MeshViewer"]

# PySide6 >= 6.11 no longer exposes all GL_* constants on QOpenGLFunctions.
GL_FLOAT = 0x1406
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
GL_POLYGON_OFFSET_FILL = 0x8037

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
    if (!gl_FrontFacing) {
        n = -n;
    }
    vec3 light = normalize(-u_light_dir);
    float diffuse = max(dot(n, light), 0.0);
    float ambient = 0.30;
    vec3 color = v_color * (ambient + 0.82 * diffuse);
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

void main() {
    frag_color = v_color;
}
"""

_PALETTE: tuple[tuple[float, float, float], ...] = (
    (0.62, 0.72, 0.84),
    (0.82, 0.66, 0.46),
    (0.55, 0.78, 0.62),
    (0.80, 0.58, 0.66),
    (0.66, 0.62, 0.84),
    (0.48, 0.74, 0.80),
)
_HIGHLIGHT = (1.00, 0.62, 0.18)
_EDGE_COLOR = (0.04, 0.05, 0.07, 0.85)

Highlight = dict[int, frozenset[int]]
"""Body index -> B-rep face indices to highlight."""


class MeshViewer(QOpenGLWidget):
    """Draw one imported part with flat shading, B-rep edges, a grid and an axis triad.

    Faces can be highlighted by B-rep face index (``set_highlight``): every display triangle
    carries its face through ``PartBody.tri_face``.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(480, 360)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

        self._camera = OrbitCamera()
        self._model: PartModel | None = None
        self._highlight: Highlight = {}
        self._gl = None
        self._ready = False
        self._gl_error: str | None = None

        self._mesh_program: QOpenGLShaderProgram | None = None
        self._line_program: QOpenGLShaderProgram | None = None
        self._mesh_vao: QOpenGLVertexArrayObject | None = None
        self._mesh_vbo: QOpenGLBuffer | None = None
        self._line_vao: QOpenGLVertexArrayObject | None = None
        self._line_vbo: QOpenGLBuffer | None = None
        self._mesh_vertex_count = 0
        self._line_vertex_count = 0
        # Extra lines drawn with the part and nothing else: the toolpath in the CAM tab. Rows are
        # (x, y, z, r, g, b, a), two rows per segment, the same layout as the part's own lines.
        self._overlay_lines = np.empty((0, 7), dtype=np.float32)
        self._overlay_bbox: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
        # A toolpath that runs below the top face is hidden by the part exactly like in the machine: on top
        # of the part it reads as a path, and that is the default in CAM software.
        self._path_on_top = True
        self._part_line_vertex_count = 0

        self._last_mouse = None
        self._drag_mode: str | None = None

    # ------------------------------------------------------------------ model
    @property
    def model(self) -> PartModel | None:
        return self._model

    @property
    def highlight(self) -> Highlight:
        return dict(self._highlight)

    def set_model(self, model: PartModel | None) -> None:
        """Replace the displayed model and refit the camera."""
        self._model = model
        self._highlight = {}
        if self._ready:
            self._upload_model()
        if model is not None and model.bodies:
            self.fit_view()
        else:
            self.update()

    def set_highlight(self, highlight: Highlight | None) -> None:
        """Highlight B-rep faces (``{body_index: face_indices}``); ``None`` clears it."""
        self._highlight = {body: frozenset(faces) for body, faces in (highlight or {}).items() if faces}
        if self._ready and self._model is not None:
            self.makeCurrent()
            self._upload_mesh()
            self.doneCurrent()
        self.update()

    def set_overlay_lines(self, data: np.ndarray | None) -> None:
        """Draw extra lines on top of the part (the toolpath); ``None`` removes them.

        The caller passes vertices, not a list of segments, so a path of thousands of moves costs one
        upload and no per-move Python object.
        """
        if data is None or len(data) == 0:
            self._overlay_lines = np.empty((0, 7), dtype=np.float32)
            self._overlay_bbox = None
        else:
            self._overlay_lines = np.ascontiguousarray(data, dtype=np.float32)
            points = self._overlay_lines[:, :3]
            low, high = points.min(axis=0), points.max(axis=0)
            self._overlay_bbox = (
                (float(low[0]), float(low[1]), float(low[2])),
                (float(high[0]), float(high[1]), float(high[2])),
            )
        if self._ready:
            self.makeCurrent()
            self._upload_lines()
            self.doneCurrent()
        self.update()

    @property
    def path_on_top(self) -> bool:
        return self._path_on_top

    def set_path_on_top(self, enabled: bool) -> None:
        """Draw the overlay through the part (``True``) or let the part hide it, as cut (``False``)."""
        self._path_on_top = bool(enabled)
        self.update()

    @property
    def line_counts(self) -> tuple[int, int]:
        """Vertices of the part's own lines and of everything drawn: a test reads the split."""
        return self._part_line_vertex_count, self._line_vertex_count

    @property
    def overlay_bounds(self) -> tuple[tuple[float, float, float], tuple[float, float, float]] | None:
        return self._overlay_bbox

    def clear(self) -> None:
        """Remove the current model and show an empty viewport."""
        self._model = None
        self._highlight = {}
        self._mesh_vertex_count = 0
        self._line_vertex_count = 0
        self._overlay_lines = np.empty((0, 7), dtype=np.float32)
        self._overlay_bbox = None
        self.update()

    def fit_view(self) -> None:
        """Frame the current model, together with the overlay when there is one."""
        if self._model is None or not self._model.bodies:
            return
        low = np.asarray(self._model.bbox_min, dtype=np.float64)
        high = np.asarray(self._model.bbox_max, dtype=np.float64)
        if self._overlay_bbox is not None:
            low = np.minimum(low, np.asarray(self._overlay_bbox[0], dtype=np.float64))
            high = np.maximum(high, np.asarray(self._overlay_bbox[1], dtype=np.float64))
        aspect = self.width() / max(self.height(), 1)
        self._camera.fit(
            (float(low[0]), float(low[1]), float(low[2])),
            (float(high[0]), float(high[1]), float(high[2])),
            aspect,
        )
        self.update()

    def reset_view(self) -> None:
        """Restore the default isometric angle and refit."""
        self._camera.yaw_deg = -45.0
        self._camera.pitch_deg = 28.0
        self.fit_view()

    # ------------------------------------------------------------------ GL
    def initializeGL(self) -> None:
        context = QOpenGLContext.currentContext()
        self._gl = context.functions() if context is not None else None
        try:
            self._mesh_program = self._compile(_MESH_VERTEX, _MESH_FRAGMENT, solid=True)
            self._line_program = self._compile(_LINE_VERTEX, _LINE_FRAGMENT, solid=False)
            self._create_buffers()
        except Exception as exc:  # noqa: BLE001 - show a readable error, never crash the app
            self._gl_error = f"{type(exc).__name__}: {exc}"
            self._ready = False
            return

        if self._gl is not None:
            self._gl.glEnable(GL_DEPTH_TEST)
            self._gl.glEnable(GL_MULTISAMPLE)
            try:
                self._gl.glEnable(GL_LINE_SMOOTH)
            except Exception:  # noqa: BLE001 - optional on some drivers
                pass
        self._ready = True
        self._upload_model()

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

    def _create_buffers(self) -> None:
        self._mesh_vao = QOpenGLVertexArrayObject()
        self._mesh_vao.create()
        self._mesh_vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self._mesh_vbo.create()

        self._line_vao = QOpenGLVertexArrayObject()
        self._line_vao.create()
        self._line_vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self._line_vbo.create()

    def _upload_model(self) -> None:
        if not self._ready or self._model is None:
            return
        self._upload_mesh()
        self._upload_lines()

    def _upload_lines(self) -> None:
        """The model's own lines (edges, grid, triad) and then the overlay: one draw call."""
        if not self._ready or self._model is None:
            return
        line_data = self._line_vertex_data(self._model)
        self._part_line_vertex_count = len(line_data)
        if len(self._overlay_lines):
            line_data = np.concatenate((line_data, self._overlay_lines), axis=0)
        self._line_vertex_count = len(line_data)
        self._upload(self._line_vao, self._line_vbo, self._line_program, line_data, stride=7, solid=False)

    def _upload_mesh(self) -> None:
        if self._model is None:
            return
        mesh_data = self._mesh_vertex_data(self._model, self._highlight)
        self._mesh_vertex_count = len(mesh_data)
        self._upload(self._mesh_vao, self._mesh_vbo, self._mesh_program, mesh_data, stride=9, solid=True)

    def _upload(
        self,
        vao: QOpenGLVertexArrayObject | None,
        vbo: QOpenGLBuffer | None,
        program: QOpenGLShaderProgram | None,
        data: np.ndarray,
        *,
        stride: int,
        solid: bool,
    ) -> None:
        if vao is None or vbo is None or program is None:
            return
        vao.bind()
        vbo.bind()
        vbo.allocate(data.tobytes(), data.nbytes)
        program.bind()
        if solid:
            program.enableAttributeArray(0)
            program.setAttributeBuffer(0, GL_FLOAT, 0, 3, stride * 4)
            program.enableAttributeArray(1)
            program.setAttributeBuffer(1, GL_FLOAT, 3 * 4, 3, stride * 4)
            program.enableAttributeArray(2)
            program.setAttributeBuffer(2, GL_FLOAT, 6 * 4, 3, stride * 4)
        else:
            program.enableAttributeArray(0)
            program.setAttributeBuffer(0, GL_FLOAT, 0, 3, stride * 4)
            program.enableAttributeArray(1)
            program.setAttributeBuffer(1, GL_FLOAT, 3 * 4, 4, stride * 4)
        program.release()
        vbo.release()
        vao.release()

    @staticmethod
    def _mesh_vertex_data(model: PartModel, highlight: Highlight | None = None) -> np.ndarray:
        blocks: list[np.ndarray] = []
        for index, body in enumerate(model.bodies):
            positions, normals = flat_triangle_data(body)
            if positions.size == 0:
                continue
            base = body.color or _PALETTE[index % len(_PALETTE)]
            triangle_colors = np.tile(np.asarray(base, dtype=np.float32), (body.triangle_count, 1))
            faces = (highlight or {}).get(index)
            if faces:
                selected = np.isin(body.tri_face, np.fromiter(faces, dtype=np.int64))
                triangle_colors[selected] = _HIGHLIGHT
            colors = np.repeat(triangle_colors, 3, axis=0)
            blocks.append(np.concatenate((positions, normals, colors), axis=1))
        if not blocks:
            return np.empty((0, 9), dtype=np.float32)
        return np.concatenate(blocks, axis=0).astype(np.float32, copy=False)

    @staticmethod
    def _line_vertex_data(model: PartModel) -> np.ndarray:
        if not model.bodies:
            return np.empty((0, 7), dtype=np.float32)

        min_x, min_y, min_z = model.bbox_min
        max_x, max_y, max_z = model.bbox_max
        width = max(max_x - min_x, 1e-6)
        length = max(max_y - min_y, 1e-6)
        diagonal = max(model.diagonal_mm, 1e-6)
        step = _nice_step(diagonal / 18.0)

        rows: list[tuple[float, float, float, float, float, float, float]] = []

        def line(
            x1: float,
            y1: float,
            z1: float,
            x2: float,
            y2: float,
            z2: float,
            color: tuple[float, float, float, float],
        ) -> None:
            rows.append((x1, y1, z1, *color))
            rows.append((x2, y2, z2, *color))

        # B-rep edges as polylines.
        for body in model.bodies:
            for polyline in body.edges:
                if len(polyline) < 2:
                    continue
                for start, end in zip(polyline[:-1], polyline[1:], strict=True):
                    line(
                        float(start[0]), float(start[1]), float(start[2]),
                        float(end[0]), float(end[1]), float(end[2]),
                        _EDGE_COLOR,
                    )  # fmt: skip

        # Ground grid on the stock/part bottom plane.
        grid_color = (0.35, 0.38, 0.44, 0.75)
        grid_x0 = math.floor(min_x / step) * step
        grid_x1 = math.ceil(max_x / step) * step
        grid_y0 = math.floor(min_y / step) * step
        grid_y1 = math.ceil(max_y / step) * step
        x = grid_x0
        while x <= grid_x1 + step * 0.5:
            line(x, grid_y0, min_z, x, grid_y1, min_z, grid_color)
            x += step
        y = grid_y0
        while y <= grid_y1 + step * 0.5:
            line(grid_x0, y, min_z, grid_x1, y, min_z, grid_color)
            y += step

        # Axis triad at the minimum corner.
        axis_length = max(diagonal * 0.18, 5.0)
        line(min_x, min_y, min_z, min_x + axis_length, min_y, min_z, (0.92, 0.32, 0.32, 1.0))
        line(min_x, min_y, min_z, min_x, min_y + axis_length, min_z, (0.34, 0.82, 0.42, 1.0))
        line(min_x, min_y, min_z, min_x, min_y, min_z + axis_length, (0.36, 0.56, 0.96, 1.0))

        data = np.asarray(rows, dtype=np.float32)
        del width, length, max_z  # computed for readability only
        return data

    def paintGL(self) -> None:
        if self._gl is not None:
            self._gl.glClearColor(0.055, 0.060, 0.075, 1.0)
            self._gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
            self._gl.glViewport(0, 0, self.width(), self.height())
            self._gl.glEnable(GL_DEPTH_TEST)

        if not self._ready or self._gl is None:
            return

        aspect = self.width() / max(self.height(), 1)
        mvp = self._camera.view_projection(aspect)

        if self._mesh_vertex_count > 0 and self._mesh_program is not None and self._mesh_vao is not None:
            self._mesh_program.bind()
            self._set_matrix(self._mesh_program, "u_view_projection", mvp)
            self._set_vector(self._mesh_program, "u_light_dir", (-0.45, -0.65, -1.0))
            self._mesh_vao.bind()
            # Push filled triangles back so B-rep edges drawn on top do not z-fight.
            self._gl.glEnable(GL_POLYGON_OFFSET_FILL)
            self._gl.glPolygonOffset(1.0, 1.0)
            self._gl.glDrawArrays(GL_TRIANGLES, 0, self._mesh_vertex_count)
            self._gl.glDisable(GL_POLYGON_OFFSET_FILL)
            self._mesh_vao.release()
            self._mesh_program.release()

        if self._line_vertex_count > 0 and self._line_program is not None and self._line_vao is not None:
            self._gl.glEnable(GL_BLEND)
            self._gl.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
            self._gl.glDepthMask(False)
            self._line_program.bind()
            self._set_matrix(self._line_program, "u_view_projection", mvp)
            self._line_vao.bind()
            # The part's own lines (edges, grid, triad) respect the part; the overlay does not, so a path
            # that runs below the top face is still visible where it actually goes.
            self._gl.glDrawArrays(GL_LINES, 0, self._part_line_vertex_count)
            overlay_count = self._line_vertex_count - self._part_line_vertex_count
            if overlay_count > 0:
                if self._path_on_top:
                    self._gl.glDisable(GL_DEPTH_TEST)
                self._gl.glDrawArrays(GL_LINES, self._part_line_vertex_count, overlay_count)
                if self._path_on_top:
                    self._gl.glEnable(GL_DEPTH_TEST)
            self._line_vao.release()
            self._line_program.release()
            self._gl.glDepthMask(True)
            self._gl.glDisable(GL_BLEND)

    def resizeGL(self, width: int, height: int) -> None:
        if self._gl is not None:
            self._gl.glViewport(0, 0, width, height)
        if self._model is not None:
            aspect = width / max(height, 1)
            self._camera.fit(self._model.bbox_min, self._model.bbox_max, aspect)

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

    # ------------------------------------------------------------------ input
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
        factor = 0.9 if event.angleDelta().y() > 0 else 1.1
        self._camera.zoom(factor)
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        del event
        self.fit_view()

    def keyPressEvent(self, event) -> None:  # noqa: ANN001 - Qt override
        if event.key() == Qt.Key.Key_F:
            self.fit_view()
        elif event.key() == Qt.Key.Key_R:
            self.reset_view()
        else:
            super().keyPressEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(960, 720)


def _nice_step(raw: float) -> float:
    """Round a grid spacing to 1/2/5 * 10^n."""
    if raw <= 0:
        return 1.0
    exponent = math.floor(math.log10(raw))
    fraction = raw / (10.0**exponent)
    if fraction <= 1.0:
        nice = 1.0
    elif fraction <= 2.0:
        nice = 2.0
    elif fraction <= 5.0:
        nice = 5.0
    else:
        nice = 10.0
    return nice * (10.0**exponent)
