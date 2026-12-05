"""SDF material view: extract a triangle mesh from the 3D signed-distance grid (marching cubes).

The SDF grid is the material engine (see ``simulation/sdf3d.py``); for rendering we extract a
smooth, closed triangle mesh and draw it with the normal raster pipeline. This avoids the
per-pixel noise of naive sphere tracing while keeping the SDF representation and the continuous
machining playback.
"""

from __future__ import annotations

import sys

import numpy as np
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QMatrix4x4, QMouseEvent, QOpenGLContext, QWheelEvent
from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram, QOpenGLVertexArrayObject
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QSlider, QToolBar
from skimage import measure

from antcam_rc4.simulation.sdf3d import SdfGrid, carve_stages
from antcam_rc4.ui.camera import OrbitCamera

GL_FLOAT = 0x1406
GL_TRIANGLES = 0x0004
GL_DEPTH_TEST = 0x0B71
GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100

_VERTEX = """
#version 330 core
layout(location = 0) in vec3 a_pos;
layout(location = 1) in vec3 a_normal;
layout(location = 2) in vec3 a_color;
uniform mat4 u_mvp;
out vec3 v_normal;
out vec3 v_color;
void main() {
    v_normal = a_normal;
    v_color = a_color;
    gl_Position = u_mvp * vec4(a_pos, 1.0);
}
"""

_FRAGMENT = """
#version 330 core
in vec3 v_normal;
in vec3 v_color;
uniform vec3 u_light_dir;
out vec4 frag_color;
void main() {
    vec3 n = normalize(v_normal);
    if (!gl_FrontFacing) n = -n;
    float diff = max(dot(n, normalize(-u_light_dir)), 0.0);
    vec3 color = v_color * (0.25 + 0.85 * diff);
    frag_color = vec4(pow(color, vec3(1.0 / 2.2)), 1.0);
}
"""

_STOCK = np.array([0.52, 0.67, 0.82], dtype=np.float32)
_CUT = np.array([0.95, 0.62, 0.35], dtype=np.float32)


def extract_mesh(grid: SdfGrid) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Marching cubes on the SDF grid -> (positions, triangles, per-vertex colors)."""
    res = grid.resolution_mm
    verts, faces, _, _ = measure.marching_cubes(
        grid.values, level=0.0, spacing=(res, res, res), method="lewiner"
    )
    verts = verts.astype(np.float32)
    verts[:, 0] += grid.min_corner[0]
    verts[:, 1] += grid.min_corner[1]
    verts[:, 2] += grid.min_corner[2]
    faces = faces.astype(np.uint32)
    # Color per vertex: below the stock top -> cut surface (orange), else stock (blue).
    top = grid.bounds.top_z
    colors = np.where((verts[:, 2] < top - grid.resolution_mm)[:, None], _CUT, _STOCK).astype(np.float32)
    return verts, faces, colors


class SdfMeshViewer(QOpenGLWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(640, 480)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._camera = OrbitCamera()
        self._grid: SdfGrid | None = None
        self._gl = None
        self._ready = False
        self._gl_error: str | None = None
        self._program: QOpenGLShaderProgram | None = None
        self._vao: QOpenGLVertexArrayObject | None = None
        self._vbo: QOpenGLBuffer | None = None
        self._vertex_count = 0
        self._last_mouse = None
        self._drag_mode: str | None = None

    @property
    def error(self) -> str | None:
        return self._gl_error

    def set_grid(self, grid: SdfGrid, *, fit: bool = False) -> None:
        self._grid = grid
        if self._ready:
            self.makeCurrent()
            self._upload_mesh(grid)
            self.doneCurrent()
        if fit:
            self.fit_view()
        self.update()

    def set_values(self, values, *, fit: bool = False) -> None:
        if self._grid is None:
            return
        self._grid.values = values
        if self._ready:
            self.makeCurrent()
            self._upload_mesh(self._grid)
            self.doneCurrent()
        if fit:
            self.fit_view()
        self.update()

    def fit_view(self) -> None:
        if self._grid is None:
            return
        b = self._grid.bounds
        aspect = self.width() / max(self.height(), 1)
        self._camera.fit((b.min_x, b.min_y, b.bottom_z), (b.max_x, b.max_y, b.top_z), aspect)
        self.update()

    def initializeGL(self) -> None:
        context = QOpenGLContext.currentContext()
        self._gl = context.functions() if context is not None else None
        try:
            self._program = self._compile(_VERTEX, _FRAGMENT)
            self._vao = QOpenGLVertexArrayObject()
            self._vao.create()
            self._vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
            self._vbo.create()
        except Exception as exc:  # noqa: BLE001
            self._gl_error = f"{type(exc).__name__}: {exc}"
            self._ready = False
            return
        if self._gl is not None:
            self._gl.glEnable(GL_DEPTH_TEST)
        self._ready = True
        if self._grid is not None:
            self._upload_mesh(self._grid)

    def _compile(self, vertex_source: str, fragment_source: str) -> QOpenGLShaderProgram:
        program = QOpenGLShaderProgram()
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, vertex_source):
            raise RuntimeError(program.log())
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, fragment_source):
            raise RuntimeError(program.log())
        program.bindAttributeLocation("a_pos", 0)
        program.bindAttributeLocation("a_normal", 1)
        program.bindAttributeLocation("a_color", 2)
        if not program.link():
            raise RuntimeError(program.log())
        return program

    def _upload_mesh(self, grid: SdfGrid) -> None:
        verts, faces, colors = extract_mesh(grid)
        # Normal per face (smooth via marching cubes is noisy; use flat face normals for a crisp
        # machined look), expanded to non-indexed vertices for glDrawArrays.
        p = verts[faces].astype(np.float32)  # (F, 3, 3)
        a, b, c = p[:, 0], p[:, 1], p[:, 2]
        fn = np.cross(b - a, c - a)
        fn = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-9)
        positions = p.reshape(-1, 3)
        normals = np.repeat(fn, 3, axis=0)
        colors = colors[faces].reshape(-1, 3)
        data = np.concatenate((positions, normals, colors), axis=1).astype(np.float32)
        self._vertex_count = len(data)
        if self._vao is not None and self._vbo is not None and self._program is not None:
            self._vao.bind()
            self._vbo.bind()
            self._vbo.allocate(data.tobytes(), data.nbytes)
            self._program.bind()
            self._program.enableAttributeArray(0)
            self._program.setAttributeBuffer(0, GL_FLOAT, 0, 3, 9 * 4)
            self._program.enableAttributeArray(1)
            self._program.setAttributeBuffer(1, GL_FLOAT, 3 * 4, 3, 9 * 4)
            self._program.enableAttributeArray(2)
            self._program.setAttributeBuffer(2, GL_FLOAT, 6 * 4, 3, 9 * 4)
            self._program.release()
            self._vbo.release()
            self._vao.release()

    def paintGL(self) -> None:
        gl = self._gl
        if gl is None:
            return
        gl.glClearColor(0.055, 0.060, 0.075, 1.0)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        gl.glViewport(0, 0, self.width(), self.height())
        gl.glEnable(GL_DEPTH_TEST)
        if not self._ready or self._grid is None or self._program is None or self._vao is None:
            return
        aspect = self.width() / max(self.height(), 1)
        mvp = self._camera.view_projection(aspect)
        self._program.bind()
        self._set_matrix("u_mvp", mvp)
        self._set_f3("u_light_dir", -0.45, -0.65, -1.0)
        self._vao.bind()
        gl.glDrawArrays(GL_TRIANGLES, 0, self._vertex_count)
        self._vao.release()
        self._program.release()

    def _set_matrix(self, name: str, value: QMatrix4x4) -> None:
        if self._program is not None:
            loc = self._program.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._program.setUniformValue(loc, value)

    def _set_f3(self, name: str, x: float, y: float, z: float) -> None:
        if self._program is not None:
            loc = self._program.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._program.setUniformValue(loc, float(x), float(y), float(z))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._last_mouse = event.position()
        self._drag_mode = "orbit" if event.button() == Qt.MouseButton.LeftButton else "pan"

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

    def sizeHint(self) -> QSize:
        return QSize(960, 720)


class SdfWindow(QMainWindow):
    def __init__(self, grid: SdfGrid, snapshots: list, parent=None) -> None:
        super().__init__(parent)
        self._grid = grid
        self._snapshots = snapshots
        self._index = 0
        self._viewer = SdfMeshViewer(self)
        self.setCentralWidget(self._viewer)
        self.setWindowTitle("AntCAM RC4 — SDF view")
        self.resize(1180, 760)
        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._tick)
        toolbar = QToolBar("Simulation", self)
        toolbar.setMovable(False)
        self._play_action = QAction("Play", self)
        self._play_action.triggered.connect(self.play)
        reset = QAction("Reset view", self)
        reset.triggered.connect(self._viewer.fit_view)
        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, max(0, len(snapshots) - 1))
        self._slider.valueChanged.connect(self._on_slider)
        toolbar.addAction(self._play_action)
        toolbar.addAction(reset)
        toolbar.addWidget(self._slider)
        self.addToolBar(toolbar)
        self._status = QLabel(self)
        self.statusBar().addWidget(self._status, 1)
        self._viewer.set_grid(grid, fit=True)
        self._show(0)

    def _show(self, index: int) -> None:
        self._index = max(0, min(index, len(self._snapshots) - 1))
        self._viewer.set_values(self._snapshots[self._index])
        self._slider.blockSignals(True)
        self._slider.setValue(self._index)
        self._slider.blockSignals(False)
        self._status.setText(f"stage {self._index + 1}/{len(self._snapshots)}")

    def _on_slider(self, value: int) -> None:
        self._show(value)

    def play(self) -> None:
        if self._index >= len(self._snapshots) - 1:
            self._show(0)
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
        self.pause()
        self._show(0)

    def _tick(self) -> None:
        if self._index >= len(self._snapshots) - 1:
            self.pause()
            return
        self._show(self._index + 1)


def main(argv: list[str] | None = None) -> int:
    import argparse

    from antcam_rc4.simulation.demo import demo_session

    parser = argparse.ArgumentParser(description="AntCAM SDF material view")
    parser.add_argument("--demo", choices=["pocket", "vbit", "ball"], default="pocket")
    parser.add_argument("--resolution", type=float, default=0.4)
    args = parser.parse_args(argv)
    stock, _, _, tool, moves = demo_session(demo_key=args.demo, backend_name="heightfield")
    grid = SdfGrid(stock, args.resolution)
    snapshots = carve_stages(stock, args.resolution, moves, tool, step_mm=1.0, stages=60)
    app = QApplication.instance() or QApplication(sys.argv)
    window = SdfWindow(grid, snapshots)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
