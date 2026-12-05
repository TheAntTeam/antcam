"""GPU heightfield view: the Z-map lives in a float32 texture, the mesh is static.

The stock surface is a grid mesh uploaded once; per frame only the heightfield texture is
updated. The vertex shader displaces z from the texture and the fragment shader reconstructs
the normal from the texture gradient, so curved edges and walls shade smoothly without a
per-frame CPU mesh build. No per-cell Python objects.

PySide6 6.12 notes (worked around here):
- ``QOpenGLTexture``/``QOpenGLFramebufferObject`` live in ``PySide6.QtOpenGL`` (not QtGui);
- raw ``glGenTextures``/``glTexImage2D``/``glDrawElements`` bindings are broken, so the texture
  is managed by ``QOpenGLTexture`` (upload through a pixel-unpack buffer) and drawing uses
  expanded non-indexed vertices via ``glDrawArrays``.
"""

from __future__ import annotations

import sys

import numpy as np
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QMatrix4x4, QMouseEvent, QOpenGLContext, QWheelEvent
from PySide6.QtOpenGL import (
    QOpenGLBuffer,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLTexture,
    QOpenGLVertexArrayObject,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QSlider, QToolBar

from antcam_rc4.simulation.backends.heightfield import HeightfieldSnapshot
from antcam_rc4.simulation.demo import build_demo_timeline, demo_jobs
from antcam_rc4.ui.camera import OrbitCamera

GL_FLOAT = 0x1406
GL_TRIANGLES = 0x0004
GL_DEPTH_TEST = 0x0B71
GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100

_VERTEX = """
#version 330 core
layout(location = 0) in vec2 a_ij;
uniform sampler2D u_height;
uniform float u_res;
uniform vec2 u_origin;
uniform vec2 u_cells;
uniform mat4 u_mvp;
out vec2 v_uv;
void main() {
    vec2 xy = u_origin + (a_ij + 0.5) * u_res;
    vec2 uv = a_ij / (u_cells - 1.0);
    v_uv = uv;
    float z = texture(u_height, uv).r;
    gl_Position = u_mvp * vec4(xy.x, xy.y, z, 1.0);
}
"""

_FRAGMENT = """
#version 330 core
in vec2 v_uv;
uniform sampler2D u_height;
uniform float u_res;
uniform float u_top_z;
uniform vec2 u_cells;
uniform vec3 u_light_dir;
out vec4 frag_color;
void main() {
    vec2 texel = 1.0 / (u_cells - 1.0);
    float z  = texture(u_height, v_uv).r;
    float zl = texture(u_height, v_uv - vec2(texel.x, 0.0)).r;
    float zr = texture(u_height, v_uv + vec2(texel.x, 0.0)).r;
    float zd = texture(u_height, v_uv - vec2(0.0, texel.y)).r;
    float zu = texture(u_height, v_uv + vec2(0.0, texel.y)).r;
    float dx = (zr - zl) / (2.0 * u_res);
    float dy = (zu - zd) / (2.0 * u_res);
    vec3 n = normalize(vec3(-dx, -dy, 1.0));
    if (length(vec2(dx, dy)) > 1.0) {
        n = normalize(vec3(-dx, -dy, 0.0));  // fake vertical wall on steep steps
    }
    float diff = max(dot(n, normalize(-u_light_dir)), 0.0);
    vec3 base = (z < u_top_z - 1e-3) ? vec3(0.95, 0.57, 0.20) : vec3(0.52, 0.67, 0.82);
    float higher = max(max(zl, zr), max(zu, zd));
    float ao = 1.0 - 0.7 * clamp((higher - z) / (2.0 * u_res), 0.0, 1.0);
    vec3 color = base * ao * (0.30 + 0.82 * diff);
    frag_color = vec4(pow(color, vec3(1.0 / 2.2)), 1.0);
}
"""


def static_grid_vertices(ny: int, nx: int) -> np.ndarray:
    """Non-indexed (i, j) cell indices for a grid of quads, two triangles per 2x2 block."""
    i, j = np.meshgrid(np.arange(nx - 1), np.arange(ny - 1))
    a = np.stack((i, j), axis=-1)
    b = a + np.array([1, 0], dtype=np.int64)
    c = a + np.array([1, 1], dtype=np.int64)
    d = a + np.array([0, 1], dtype=np.int64)
    # np.stack (not np.concatenate): keep the six vertices of each 2x2 block interleaved so
    # glDrawArrays sees (a,b,c) and (a,c,d) triangles, not runs of collinear points.
    return np.stack((a, b, c, a, c, d), axis=-2).reshape(-1, 2).astype(np.float32)


class GpuHeightfieldViewer(QOpenGLWidget):
    """Render a ``HeightfieldSnapshot`` from a static grid + a float32 height texture."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(640, 480)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._camera = OrbitCamera()
        self._snapshot: HeightfieldSnapshot | None = None
        self._gl = None
        self._ready = False
        self._gl_error: str | None = None
        self._program: QOpenGLShaderProgram | None = None
        self._vao: QOpenGLVertexArrayObject | None = None
        self._vbo: QOpenGLBuffer | None = None
        self._texture: QOpenGLTexture | None = None
        self._mesh_vertex_count = 0
        self._last_mouse = None
        self._drag_mode: str | None = None

    @property
    def error(self) -> str | None:
        return self._gl_error

    def set_snapshot(self, snapshot: HeightfieldSnapshot, *, fit: bool = False) -> None:
        self._snapshot = snapshot
        if self._ready:
            self.makeCurrent()
            self._upload_texture(snapshot)
            self.doneCurrent()
        if fit:
            self.fit_view()
        self.update()

    def fit_view(self) -> None:
        if self._snapshot is None:
            return
        aspect = self.width() / max(self.height(), 1)
        bounds = self._snapshot.bounds
        self._camera.fit(
            (bounds.min_x, bounds.min_y, bounds.bottom_z),
            (bounds.max_x, bounds.max_y, bounds.top_z),
            aspect,
        )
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
            self._texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
            self._texture.setFormat(QOpenGLTexture.TextureFormat.R16F)
            self._texture.setMinificationFilter(QOpenGLTexture.Filter.Linear)
            self._texture.setMagnificationFilter(QOpenGLTexture.Filter.Linear)
            self._texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        except Exception as exc:  # noqa: BLE001
            self._gl_error = f"{type(exc).__name__}: {exc}"
            self._ready = False
            return
        if self._gl is not None:
            self._gl.glEnable(GL_DEPTH_TEST)
        self._ready = True
        if self._snapshot is not None:
            self._upload_mesh(self._snapshot)
            self._upload_texture(self._snapshot)

    def _compile(self, vertex_source: str, fragment_source: str) -> QOpenGLShaderProgram:
        program = QOpenGLShaderProgram()
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, vertex_source):
            raise RuntimeError(program.log())
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, fragment_source):
            raise RuntimeError(program.log())
        program.bindAttributeLocation("a_ij", 0)
        if not program.link():
            raise RuntimeError(program.log())
        return program

    def _upload_mesh(self, snapshot: HeightfieldSnapshot) -> None:
        ny, nx = snapshot.z.shape
        data = static_grid_vertices(ny, nx)
        self._mesh_vertex_count = len(data)
        if self._vao is not None and self._vbo is not None and self._program is not None:
            self._vao.bind()
            self._vbo.bind()
            self._vbo.allocate(data.tobytes(), data.nbytes)
            self._program.bind()
            self._program.enableAttributeArray(0)
            self._program.setAttributeBuffer(0, GL_FLOAT, 0, 2, 2 * 4)
            self._program.release()
            self._vbo.release()
            self._vao.release()

    def _upload_texture(self, snapshot: HeightfieldSnapshot) -> None:
        if self._texture is None:
            return
        z = np.ascontiguousarray(snapshot.z, dtype=np.float16)
        ny, nx = z.shape
        if self._texture.width() != nx or self._texture.height() != ny:
            self._texture.setSize(nx, ny)
            self._texture.allocateStorage()
        # PySide6 6.12: setData accepts bytes (client-side upload), even though the stub says int.
        data = z.tobytes()
        self._texture.setData(QOpenGLTexture.PixelFormat.Red, QOpenGLTexture.PixelType.Float16, data)  # type: ignore[invalid-argument-type]

    def paintGL(self) -> None:
        gl = self._gl
        if gl is None:
            return
        gl.glClearColor(0.055, 0.060, 0.075, 1.0)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        gl.glViewport(0, 0, self.width(), self.height())
        gl.glEnable(GL_DEPTH_TEST)
        if not self._ready or self._snapshot is None or self._mesh_vertex_count == 0:
            return
        if self._program is None or self._vao is None or self._texture is None:
            return
        aspect = self.width() / max(self.height(), 1)
        mvp = self._camera.view_projection(aspect)
        snapshot = self._snapshot
        bounds = snapshot.bounds
        ny, nx = snapshot.z.shape
        self._texture.bind(0)
        self._program.bind()
        self._set_i("u_height", 0)
        self._set_f("u_res", snapshot.resolution_mm)
        self._set_f2("u_origin", bounds.min_x, bounds.min_y)
        self._set_f2("u_cells", float(nx), float(ny))
        self._set_f("u_top_z", bounds.top_z)
        self._set_f3("u_light_dir", -0.45, -0.65, -1.0)
        self._set_matrix("u_mvp", mvp)
        self._vao.bind()
        gl.glDrawArrays(GL_TRIANGLES, 0, self._mesh_vertex_count)
        self._vao.release()
        self._program.release()
        self._texture.release(0)

    def _set_matrix(self, name: str, value: QMatrix4x4) -> None:
        if self._program is not None:
            location = self._program.uniformLocation(name.encode("ascii"))
            if location >= 0:
                self._program.setUniformValue(location, value)

    def _set_i(self, name: str, value: int) -> None:
        if self._program is not None:
            location = self._program.uniformLocation(name.encode("ascii"))
            if location >= 0:
                self._program.setUniformValue(location, value)

    def _set_f(self, name: str, value: float) -> None:
        if self._program is not None:
            location = self._program.uniformLocation(name.encode("ascii"))
            if location >= 0:
                # PySide6 setUniformValue(location, float) generates GL_INVALID_OPERATION; use the
                # dedicated scalar overload instead.
                self._program.setUniformValue1f(location, float(value))

    def _set_f2(self, name: str, x: float, y: float) -> None:
        if self._program is not None:
            location = self._program.uniformLocation(name.encode("ascii"))
            if location >= 0:
                self._program.setUniformValue(location, float(x), float(y))

    def _set_f3(self, name: str, x: float, y: float, z: float) -> None:
        if self._program is not None:
            location = self._program.uniformLocation(name.encode("ascii"))
            if location >= 0:
                self._program.setUniformValue(location, float(x), float(y), float(z))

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


class GpuHeightfieldWindow(QMainWindow):
    """Play a heightfield timeline by updating only the height texture."""

    def __init__(self, timeline, tool, parent=None) -> None:
        super().__init__(parent)
        self._timeline = timeline
        self._index = 0
        self._viewer = GpuHeightfieldViewer(self)
        self.setCentralWidget(self._viewer)
        self.setWindowTitle("AntCAM RC4 — GPU heightfield view")
        self.resize(1180, 760)

        self._timer = QTimer(self)
        self._timer.setInterval(max(16, int(timeline.frame_interval_s * 1000.0)))
        self._timer.timeout.connect(self._tick)

        toolbar = QToolBar("Simulation", self)
        toolbar.setMovable(False)
        self._play_action = QAction("Play", self)
        self._play_action.triggered.connect(self.play)
        self._reset_action = QAction("Reset", self)
        self._reset_action.triggered.connect(self.reset)
        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, max(0, len(timeline.frames) - 1))
        self._slider.valueChanged.connect(self._on_slider)
        toolbar.addAction(self._play_action)
        toolbar.addAction(self._reset_action)
        toolbar.addWidget(self._slider)
        self.addToolBar(toolbar)
        self._status = QLabel(self)
        self.statusBar().addWidget(self._status, 1)

        self._show_frame(0, fit=True)

    def _show_frame(self, index: int, *, fit: bool = False) -> None:
        index = max(0, min(index, len(self._timeline.frames) - 1))
        self._index = index
        frame = self._timeline.frames[index]
        self._viewer.set_snapshot(frame.snapshot, fit=fit)
        self._slider.blockSignals(True)
        self._slider.setValue(index)
        self._slider.blockSignals(False)
        self._status.setText(f"frame {index + 1}/{len(self._timeline.frames)} · volume {frame.volume_mm3:.0f} mm³")

    def _on_slider(self, value: int) -> None:
        self._show_frame(value)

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
        self.pause()
        self._show_frame(0, fit=True)

    def _tick(self) -> None:
        if self._index >= len(self._timeline.frames) - 1:
            self.pause()
            return
        self._show_frame(self._index + 1)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="AntCAM GPU heightfield view (demo jobs)")
    parser.add_argument("--demo", choices=[job.key for job in demo_jobs()], default="pocket")
    parser.add_argument("--min-cell", type=float, default=0.1)
    parser.add_argument("--step", type=float, default=4.0)
    args = parser.parse_args(argv)
    timeline, tool = build_demo_timeline(
        demo_key=args.demo, step_mm=args.step, min_cell_mm=args.min_cell, backend_name="heightfield"
    )
    app = QApplication.instance() or QApplication(sys.argv)
    window = GpuHeightfieldWindow(timeline, tool)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
