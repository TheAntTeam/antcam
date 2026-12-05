"""GPU SDF material viewer: sphere-traces the 3D signed-distance grid (real volume).

The workpiece SDF is stored in a 3D texture and rendered by GPU ray marching, so the stock has
real volume (top, walls, bottom) and smooth curved edges. This is the "engine" representation:
the next step is carving the SDF continuously on the GPU as the tool moves.

PySide6 notes: ``QOpenGLTexture`` lives in ``PySide6.QtOpenGL``; scalar uniforms use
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
from PySide6.QtWidgets import QApplication, QMainWindow, QToolBar

from antcam_rc4.simulation.sdf3d import SdfGrid, carve_stages
from antcam_rc4.ui.camera import OrbitCamera

GL_FLOAT = 0x1406
GL_TRIANGLES = 0x0004
GL_DEPTH_TEST = 0x0B71
GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100

_VERTEX = """
#version 330 core
layout(location = 0) in vec2 a_pos;
void main() { gl_Position = vec4(a_pos, 0.0, 1.0); }
"""

_FRAGMENT = """
#version 330 core
uniform sampler3D u_sdf;
uniform vec3 u_min_corner;
uniform vec3 u_cells;
uniform float u_res;
uniform vec2 u_resolution;
uniform vec3 u_eye;
uniform mat4 u_inv_view_proj;
uniform vec3 u_light_dir;
out vec4 frag_color;

float sample_sdf(vec3 p) {
    vec3 he = 0.5 * u_cells * u_res;
    vec3 q = abs(p - (u_min_corner + he)) - he;
    float outside = length(max(q, vec3(0.0))) + min(max(q.x, max(q.y, q.z)), 0.0);
    if (outside > 0.0) return outside;
    vec3 uvw = (p - u_min_corner) / (u_cells * u_res);
    return texture(u_sdf, uvw).r;
}

void main() {
    vec2 ndc = gl_FragCoord.xy / u_resolution * 2.0 - 1.0;
    vec4 clip = vec4(ndc, -1.0, 1.0);
    vec4 world = u_inv_view_proj * clip;
    world.xyz /= world.w;
    vec3 rd = normalize(world.xyz - u_eye);

    // Relaxed sphere tracing: the interpolated field is not a strict SDF, so step at ~60%
    // of the sampled distance to avoid overshooting the surface.
    float t = 0.0;
    float eps = u_res * 0.25;
    for (int i = 0; i < 1024; i++) {
        vec3 p = u_eye + rd * t;
        float d = sample_sdf(p);
        if (d < eps) break;
        t += max(d, eps) * 0.6;
        if (t > 2000.0) break;
    }

    vec3 p = u_eye + rd * t;
    if (sample_sdf(p) > eps * 4.0) {
        frag_color = vec4(0.055, 0.060, 0.075, 1.0);
        return;
    }

    float e = u_res;
    vec3 n = normalize(vec3(
        sample_sdf(p + vec3(e, 0.0, 0.0)) - sample_sdf(p - vec3(e, 0.0, 0.0)),
        sample_sdf(p + vec3(0.0, e, 0.0)) - sample_sdf(p - vec3(0.0, e, 0.0)),
        sample_sdf(p + vec3(0.0, 0.0, e)) - sample_sdf(p - vec3(0.0, 0.0, e))
    ));

    float diff = max(dot(n, normalize(-u_light_dir)), 0.0);
    float ambient = 0.25;
    vec3 color = vec3(0.52, 0.67, 0.82) * (ambient + 0.85 * diff);
    // Slight warm tint on downward-facing (cut) surfaces so the pocket reads as machined.
    if (n.z < 0.2) color = mix(color, vec3(0.95, 0.62, 0.35), 0.35 * (1.0 - n.z));
    frag_color = vec4(pow(color, vec3(1.0 / 2.2)), 1.0);
}
"""


class SdfViewer(QOpenGLWidget):
    """Sphere-trace a 3D SDF grid."""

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
        self._texture: QOpenGLTexture | None = None
        self._last_mouse = None
        self._drag_mode: str | None = None

    @property
    def error(self) -> str | None:
        return self._gl_error

    def set_grid(self, grid: SdfGrid, *, fit: bool = False) -> None:
        self._grid = grid
        if self._ready:
            self.makeCurrent()
            self._upload_grid(grid)
            self.doneCurrent()
        if fit:
            self.fit_view()
        self.update()

    def set_values(self, values, *, fit: bool = False) -> None:
        """Replace the SDF values (e.g. one snapshot of a machining playback) and re-upload."""
        if self._grid is None:
            return
        self._grid.values = values
        if self._ready:
            self.makeCurrent()
            self._upload_grid(self._grid)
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
            quad = np.array(
                [[-1.0, -1.0], [1.0, -1.0], [1.0, 1.0], [-1.0, -1.0], [1.0, 1.0], [-1.0, 1.0]], dtype=np.float32
            )
            self._vao.bind()
            self._vbo.bind()
            self._vbo.allocate(quad.tobytes(), quad.nbytes)
            self._program.bind()
            self._program.enableAttributeArray(0)
            self._program.setAttributeBuffer(0, GL_FLOAT, 0, 2, 2 * 4)
            self._program.release()
            self._vbo.release()
            self._vao.release()
            self._texture = QOpenGLTexture(QOpenGLTexture.Target.Target3D)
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
        if self._grid is not None:
            self._upload_grid(self._grid)

    def _compile(self, vertex_source: str, fragment_source: str) -> QOpenGLShaderProgram:
        program = QOpenGLShaderProgram()
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, vertex_source):
            raise RuntimeError(program.log())
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, fragment_source):
            raise RuntimeError(program.log())
        program.bindAttributeLocation("a_pos", 0)
        if not program.link():
            raise RuntimeError(program.log())
        return program

    def _upload_grid(self, grid: SdfGrid) -> None:
        if self._texture is None:
            return
        data = np.ascontiguousarray(grid.values, dtype=np.float16)
        nx, ny, nz = grid.values.shape
        if self._texture.width() != nx or self._texture.height() != ny or self._texture.depth() != nz:
            self._texture.setSize(nx, ny, nz)
            self._texture.allocateStorage()
        self._texture.setData(QOpenGLTexture.PixelFormat.Red, QOpenGLTexture.PixelType.Float16, data.tobytes())  # type: ignore[invalid-argument-type]

    def paintGL(self) -> None:
        gl = self._gl
        if gl is None:
            return
        gl.glClearColor(0.055, 0.060, 0.075, 1.0)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        gl.glViewport(0, 0, self.width(), self.height())
        if not self._ready or self._grid is None or self._program is None or self._vao is None or self._texture is None:
            return
        aspect = self.width() / max(self.height(), 1)
        mvp = self._camera.view_projection(aspect)
        inv, _ok = mvp.inverted()
        eye = self._camera.eye()
        g = self._grid
        self._texture.bind(0)
        self._program.bind()
        self._set_i("u_sdf", 0)
        self._set_f3("u_min_corner", *g.min_corner)
        self._set_f3("u_cells", float(g.nx), float(g.ny), float(g.nz))
        self._set_f("u_res", g.resolution_mm)
        self._set_f2("u_resolution", float(self.width()), float(self.height()))
        self._set_f3("u_eye", eye.x(), eye.y(), eye.z())
        self._set_matrix("u_inv_view_proj", inv)
        self._set_f3("u_light_dir", -0.45, -0.65, -1.0)
        self._vao.bind()
        gl.glDrawArrays(GL_TRIANGLES, 0, 6)
        self._vao.release()
        self._program.release()
        self._texture.release(0)

    def _set_matrix(self, name: str, value: QMatrix4x4) -> None:
        if self._program is not None:
            loc = self._program.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._program.setUniformValue(loc, value)

    def _set_i(self, name: str, value: int) -> None:
        if self._program is not None:
            loc = self._program.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._program.setUniformValue(loc, int(value))

    def _set_f(self, name: str, value: float) -> None:
        if self._program is not None:
            loc = self._program.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._program.setUniformValue1f(loc, float(value))

    def _set_f2(self, name: str, x: float, y: float) -> None:
        if self._program is not None:
            loc = self._program.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._program.setUniformValue(loc, float(x), float(y))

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
        self._viewer = SdfViewer(self)
        self.setCentralWidget(self._viewer)
        self.setWindowTitle("AntCAM RC4 — SDF view")
        self.resize(1180, 760)
        from PySide6.QtWidgets import QLabel, QSlider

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
    parser.add_argument("--resolution", type=float, default=0.5)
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
