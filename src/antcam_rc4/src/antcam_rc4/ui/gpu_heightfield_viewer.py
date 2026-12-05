"""GPU 2.5D material view: analytic per-pixel surface, no grid.

The tool moves are packed into a small float texture and the fragment shader evaluates the material
surface **analytically at every screen pixel** (distance to each move's swept segment + the tool's
bottom profile). This gives perfectly smooth curved edges at screen resolution — no stair-stepping,
no per-cell Python objects, and the whole evaluation is GPU-parallel.

PySide6 notes: ``QOpenGLTexture`` lives in ``PySide6.QtOpenGL``; scalar uniforms must use
``setUniformValue1f``; texture upload is client-side via ``setData(..., bytes)``.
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

from antcam_rc4.simulation.analytic import pack_moves
from antcam_rc4.simulation.contracts import StockBounds
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.ui.camera import OrbitCamera

GL_FLOAT = 0x1406
GL_TRIANGLES = 0x0004
GL_DEPTH_TEST = 0x0B71
GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100

_VERTEX = """
#version 330 core
layout(location = 0) in vec2 a_xy;
uniform mat4 u_mvp;
uniform float u_top_z;
out vec2 v_xy;
void main() {
    v_xy = a_xy;
    gl_Position = u_mvp * vec4(a_xy.x, a_xy.y, u_top_z, 1.0);
}
"""

_FRAGMENT = """
#version 330 core
in vec2 v_xy;
uniform sampler2D u_moves;
uniform int u_move_count;
uniform float u_top_z;
uniform mat4 u_mvp;
uniform vec3 u_light_dir;
out vec4 frag_color;

float seg_dist(vec2 p, vec2 a, vec2 b) {
    vec2 ab = b - a;
    float d = dot(ab, ab);
    if (d < 1e-12) return length(p - a);
    float t = clamp(dot(p - a, ab) / d, 0.0, 1.0);
    return length(p - (a + t * ab));
}

float bottom_z(float r, float tip_z, float radius, float kind, float p1, float p2) {
    if (kind < 0.5) return tip_z;  // flat
    if (kind < 1.5) return tip_z + radius - sqrt(max(0.0, radius * radius - r * r));  // ball
    if (kind < 2.5) {  // bull
        if (r <= p1) return tip_z;
        float cr = r - p1;
        return tip_z + p2 - sqrt(max(0.0, p2 * p2 - cr * cr));
    }
    if (kind < 3.5) return tip_z + max(0.0, r - p1) / p2;  // vbit
    return tip_z + r / p2;  // drill
}

float surface_z(vec2 xy) {
    float z = u_top_z;
    for (int i = 0; i < u_move_count; i++) {
        vec4 m0 = texelFetch(u_moves, ivec2(0, i), 0);
        vec4 m1 = texelFetch(u_moves, ivec2(1, i), 0);
        vec4 m2 = texelFetch(u_moves, ivec2(2, i), 0);
        float radius = m1.y;
        float r = seg_dist(xy, m0.xy, m0.zw);
        if (r <= radius) {
            z = min(z, bottom_z(r, m1.x, radius, m1.z, m1.w, m2.x));
        }
    }
    return z;
}

void main() {
    float z = surface_z(v_xy);
    vec4 clip = u_mvp * vec4(v_xy.x, v_xy.y, z, 1.0);
    gl_FragDepth = (clip.z / clip.w) * 0.5 + 0.5;

    vec3 dx = vec3(dFdx(v_xy.x), dFdx(v_xy.y), dFdx(z));
    vec3 dy = vec3(dFdy(v_xy.x), dFdy(v_xy.y), dFdy(z));
    vec3 n = normalize(cross(dx, dy));
    if (n.z < 0.0) n = -n;

    float diff = max(dot(n, normalize(-u_light_dir)), 0.0);
    vec3 base = (z < u_top_z - 1e-3) ? vec3(0.95, 0.57, 0.20) : vec3(0.52, 0.67, 0.82);
    vec3 color = base * (0.30 + 0.82 * diff);
    frag_color = vec4(pow(color, vec3(1.0 / 2.2)), 1.0);
}
"""


class GpuAnalyticViewer(QOpenGLWidget):
    """Render the analytic 2.5D surface; the tool path is played move by move."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(640, 480)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._camera = OrbitCamera()
        self._moves: np.ndarray | None = None
        self._stock: StockBounds | None = None
        self._tool: RevolvedToolProfile | None = None
        self._move_count = 0
        self._gl = None
        self._ready = False
        self._gl_error: str | None = None
        self._program: QOpenGLShaderProgram | None = None
        self._vao: QOpenGLVertexArrayObject | None = None
        self._vbo: QOpenGLBuffer | None = None
        self._texture: QOpenGLTexture | None = None
        self._last_mouse = None
        self._drag_mode: str | None = None

    @property
    def error(self) -> str | None:
        return self._gl_error

    def set_state(self, moves: np.ndarray, stock: StockBounds, tool: RevolvedToolProfile, *, fit: bool = False) -> None:
        self._moves = moves
        self._stock = stock
        self._tool = tool
        if self._ready:
            self.makeCurrent()
            self._upload_moves(moves)
            self.doneCurrent()
        if fit:
            self.fit_view()
        self.update()

    def set_move_count(self, count: int) -> None:
        self._move_count = max(0, min(count, len(self._moves) if self._moves is not None else 0))
        self.update()

    def fit_view(self) -> None:
        if self._stock is None:
            return
        aspect = self.width() / max(self.height(), 1)
        self._camera.fit(
            (self._stock.min_x, self._stock.min_y, self._stock.bottom_z),
            (self._stock.max_x, self._stock.max_y, self._stock.top_z),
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
            self._texture.setFormat(QOpenGLTexture.TextureFormat.RGBA16F)
            self._texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
            self._texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
            self._texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        except Exception as exc:  # noqa: BLE001
            self._gl_error = f"{type(exc).__name__}: {exc}"
            self._ready = False
            return
        if self._gl is not None:
            self._gl.glEnable(GL_DEPTH_TEST)
        self._ready = True
        self._upload_quad()
        if self._moves is not None:
            self._upload_moves(self._moves)

    def _compile(self, vertex_source: str, fragment_source: str) -> QOpenGLShaderProgram:
        program = QOpenGLShaderProgram()
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, vertex_source):
            raise RuntimeError(program.log())
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, fragment_source):
            raise RuntimeError(program.log())
        program.bindAttributeLocation("a_xy", 0)
        if not program.link():
            raise RuntimeError(program.log())
        return program

    def _upload_quad(self) -> None:
        if self._stock is None:
            return
        quad = np.array(
            [
                [self._stock.min_x, self._stock.min_y],
                [self._stock.max_x, self._stock.min_y],
                [self._stock.max_x, self._stock.max_y],
                [self._stock.min_x, self._stock.min_y],
                [self._stock.max_x, self._stock.max_y],
                [self._stock.min_x, self._stock.max_y],
            ],
            dtype=np.float32,
        )
        if self._vao is not None and self._vbo is not None and self._program is not None:
            self._vao.bind()
            self._vbo.bind()
            self._vbo.allocate(quad.tobytes(), quad.nbytes)
            self._program.bind()
            self._program.enableAttributeArray(0)
            self._program.setAttributeBuffer(0, GL_FLOAT, 0, 2, 2 * 4)
            self._program.release()
            self._vbo.release()
            self._vao.release()

    def _upload_moves(self, moves: np.ndarray) -> None:
        if self._texture is None:
            return
        # moves: (N, 3, 4) -> texture (3 wide, N tall) RGBA16F.
        data = np.ascontiguousarray(moves, dtype=np.float16)
        count = data.shape[0]
        if self._texture.width() != 3 or self._texture.height() != count:
            self._texture.setSize(3, count)
            self._texture.allocateStorage()
        flat = data.reshape(-1)
        self._texture.setData(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.Float16, flat.tobytes())  # type: ignore[invalid-argument-type]

    def paintGL(self) -> None:
        gl = self._gl
        if gl is None:
            return
        gl.glClearColor(0.055, 0.060, 0.075, 1.0)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        gl.glViewport(0, 0, self.width(), self.height())
        gl.glEnable(GL_DEPTH_TEST)
        if not self._ready or self._moves is None or self._stock is None or self._tool is None:
            return
        if self._program is None or self._vao is None or self._texture is None:
            return
        aspect = self.width() / max(self.height(), 1)
        mvp = self._camera.view_projection(aspect)
        self._texture.bind(0)
        self._program.bind()
        self._set_i("u_moves", 0)
        self._set_i("u_move_count", self._move_count)
        self._set_f("u_top_z", self._stock.top_z)
        self._set_f3("u_light_dir", -0.45, -0.65, -1.0)
        self._set_matrix("u_mvp", mvp)
        self._vao.bind()
        gl.glDrawArrays(GL_TRIANGLES, 0, 6)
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
                self._program.setUniformValue(location, int(value))

    def _set_f(self, name: str, value: float) -> None:
        if self._program is not None:
            location = self._program.uniformLocation(name.encode("ascii"))
            if location >= 0:
                self._program.setUniformValue1f(location, float(value))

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


class GpuAnalyticWindow(QMainWindow):
    """Play the tool path: each step applies one more move to the analytic surface."""

    def __init__(self, moves, stock, tool, parent=None) -> None:
        super().__init__(parent)
        self._packed = pack_moves(moves, tool)
        self._total = len(self._packed)
        self._index = 0
        self._viewer = GpuAnalyticViewer(self)
        self.setCentralWidget(self._viewer)
        self.setWindowTitle("AntCAM RC4 — analytic GPU view")
        self.resize(1180, 760)

        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._tick)

        toolbar = QToolBar("Simulation", self)
        toolbar.setMovable(False)
        self._play_action = QAction("Play", self)
        self._play_action.triggered.connect(self.play)
        self._reset_action = QAction("Reset", self)
        self._reset_action.triggered.connect(self.reset)
        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, self._total)
        self._slider.valueChanged.connect(self._on_slider)
        toolbar.addAction(self._play_action)
        toolbar.addAction(self._reset_action)
        toolbar.addWidget(self._slider)
        self.addToolBar(toolbar)
        self._status = QLabel(self)
        self.statusBar().addWidget(self._status, 1)

        self._viewer.set_state(self._packed, stock, tool, fit=True)
        self._show(0)

    def _show(self, index: int) -> None:
        self._index = max(0, min(index, self._total))
        self._viewer.set_move_count(self._index)
        self._slider.blockSignals(True)
        self._slider.setValue(self._index)
        self._slider.blockSignals(False)
        self._status.setText(f"moves {self._index}/{self._total}")

    def _on_slider(self, value: int) -> None:
        self._show(value)

    def play(self) -> None:
        if self._index >= self._total:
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
        if self._index >= self._total:
            self.pause()
            return
        self._show(self._index + 1)


def main(argv: list[str] | None = None) -> int:
    import argparse

    from antcam_rc4.simulation.demo import demo_session

    parser = argparse.ArgumentParser(description="AntCAM analytic GPU view (demo jobs)")
    parser.add_argument("--demo", choices=["pocket", "vbit", "ball"], default="pocket")
    args = parser.parse_args(argv)
    stock, _, _, tool, moves = demo_session(demo_key=args.demo, backend_name="heightfield")
    app = QApplication.instance() or QApplication(sys.argv)
    window = GpuAnalyticWindow(moves, stock, tool)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
