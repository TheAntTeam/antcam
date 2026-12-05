"""GPU-resident SDF material view.

Everything heavy runs on the GPU:

- the workpiece is a signed-distance field in a 3D texture (``r32f`` image);
- the stock box and every tool stamp are carved with a **compute shader**
  (``imageLoad``/``imageStore``), no CPU grid, no marching cubes, no VBO upload per frame;
- rendering is per-pixel **sphere tracing** in the fragment shader, with manual trilinear
  interpolation of the distance field (smooth curved edges at screen resolution, independent of
  the driver's float-filtering support).

The CPU only orchestrates dispatches (a handful of uniforms per playback step).

Entry point: ``antcam-sdf-gpu``.
"""

from __future__ import annotations

import sys

import numpy as np
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QMatrix4x4,
    QMouseEvent,
    QOpenGLContext,
    QSurfaceFormat,
    QWheelEvent,
)
from PySide6.QtOpenGL import (
    QOpenGLBuffer,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLTexture,
    QOpenGLVersionFunctionsFactory,
    QOpenGLVersionProfile,
    QOpenGLVertexArrayObject,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QSlider, QToolBar

from antcam_rc4.simulation.sdf3d import SdfGrid, stamp_array
from antcam_rc4.ui.camera import OrbitCamera

GL_FLOAT = 0x1406
GL_TRIANGLES = 0x0004
GL_DEPTH_TEST = 0x0B71
GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100
GL_R32F = 0x822E
GL_TRUE = 1
GL_WRITE_ONLY = 0x88B9
GL_SHADER_IMAGE_ACCESS_BARRIER_BIT = 0x00000020
GL_TEXTURE_FETCH_BARRIER_BIT = 0x00000008
GL_TEXTURE0 = 0x84C0
GL_TEXTURE_2D = 0x0DE1

_COMPUTE = """
#version 430 core
layout(local_size_x = 8, local_size_y = 8, local_size_z = 4) in;

layout(r32f, binding = 0) uniform image3D u_sdf;

uniform int u_mode;          // 0 = initialise stock box, 1 = carve tool stamps
uniform sampler2D u_stamps;  // RGBA32F, one texel per stamp: (x, y, tip_z, radius)
uniform int u_stamp_offset;
uniform int u_stamp_count;

uniform vec3 u_region_offset;
uniform vec3 u_grid_dim;
uniform vec3 u_min_corner;
uniform float u_res;
uniform vec3 u_stock_min;
uniform vec3 u_stock_max;

float box_sdf(vec3 p) {
    vec3 centre = 0.5 * (u_stock_min + u_stock_max);
    vec3 he = 0.5 * (u_stock_max - u_stock_min);
    vec3 q = abs(p - centre) - he;
    return length(max(q, vec3(0.0))) + min(max(q.x, max(q.y, q.z)), 0.0);
}

float tool_sdf(vec3 p, vec4 stamp) {
    // The cutter removes material from its tip upward with no upper bound: capping it at the stock
    // top would leave a zero-level "lid" over the pocket that the ray marcher stops on.
    float d_cap = length(p.xy - stamp.xy) - stamp.w;
    float d_below = stamp.z - p.z;
    float inside = max(d_cap, d_below);
    float outside = length(max(vec2(d_cap, d_below), vec2(0.0)));
    return inside > 0.0 ? outside : inside;
}

void main() {
    ivec3 dim = ivec3(u_grid_dim);
    ivec3 cell = ivec3(gl_GlobalInvocationID) + ivec3(u_region_offset);
    if (any(greaterThanEqual(cell, dim)) || any(lessThan(cell, ivec3(0)))) return;
    vec3 p = u_min_corner + (vec3(cell) + 0.5) * u_res;
    float value;
    if (u_mode == 0) {
        value = box_sdf(p);
    } else {
        value = imageLoad(u_sdf, cell).r;
        for (int i = 0; i < u_stamp_count; i++) {
            vec4 stamp = texelFetch(u_stamps, ivec2(0, u_stamp_offset + i), 0);
            value = max(value, -tool_sdf(p, stamp));
        }
    }
    imageStore(u_sdf, cell, vec4(value));
}
"""

_VERTEX = """
#version 430 core
layout(location = 0) in vec2 a_ndc;
void main() { gl_Position = vec4(a_ndc, 0.0, 1.0); }
"""

_FRAGMENT = """
#version 430 core
uniform sampler3D u_sdf_tex;
uniform vec3 u_min_corner;
uniform vec3 u_grid_dim;
uniform float u_res;
uniform vec2 u_resolution;
uniform vec3 u_eye;
uniform mat4 u_inv_view_proj;
uniform vec3 u_stock_min;
uniform vec3 u_stock_max;
uniform int u_debug;
uniform vec3 u_probe;
out vec4 frag_color;

float texel_sdf(ivec3 c) {
    ivec3 dim = ivec3(u_grid_dim);
    c = clamp(c, ivec3(0), dim - 1);
    return texelFetch(u_sdf_tex, c, 0).r;
}

vec3 grid_centre() { return u_min_corner + 0.5 * u_grid_dim * u_res; }
vec3 grid_half() { return 0.5 * u_grid_dim * u_res; }

float grid_box_dist(vec3 p) {
    vec3 q = abs(p - grid_centre()) - grid_half();
    return length(max(q, vec3(0.0))) + min(max(q.x, max(q.y, q.z)), 0.0);
}

float trilinear_sdf(vec3 p) {
    vec3 g = (p - u_min_corner) / u_res - 0.5;
    ivec3 i0 = ivec3(floor(g));
    vec3 f = g - vec3(i0);
    float c000 = texel_sdf(i0);
    float c100 = texel_sdf(i0 + ivec3(1, 0, 0));
    float c010 = texel_sdf(i0 + ivec3(0, 1, 0));
    float c110 = texel_sdf(i0 + ivec3(1, 1, 0));
    float c001 = texel_sdf(i0 + ivec3(0, 0, 1));
    float c101 = texel_sdf(i0 + ivec3(1, 0, 1));
    float c011 = texel_sdf(i0 + ivec3(0, 1, 1));
    float c111 = texel_sdf(i0 + ivec3(1, 1, 1));
    float c00 = mix(c000, c100, f.x);
    float c10 = mix(c010, c110, f.x);
    float c01 = mix(c001, c101, f.x);
    float c11 = mix(c011, c111, f.x);
    return mix(mix(c00, c10, f.y), mix(c01, c11, f.y), f.z);
}

float sample_sdf(vec3 p) {
    // Inside the grid: trilinear field. Outside: the distance to the grid box, so the field keeps
    // being a usable lower bound for the march (no discontinuity at the boundary).
    return max(trilinear_sdf(p), grid_box_dist(p));
}

vec3 sdf_gradient(vec3 p) {
    float h = 1.0 * u_res;
    return vec3(
        sample_sdf(p + vec3(h, 0.0, 0.0)) - sample_sdf(p - vec3(h, 0.0, 0.0)),
        sample_sdf(p + vec3(0.0, h, 0.0)) - sample_sdf(p - vec3(0.0, h, 0.0)),
        sample_sdf(p + vec3(0.0, 0.0, h)) - sample_sdf(p - vec3(0.0, 0.0, h))
    );
}

vec2 grid_hit(vec3 ro, vec3 rd) {
    vec3 safe = rd + vec3(1e-9);
    vec3 inv = 1.0 / safe;
    vec3 t0 = (grid_centre() - grid_half() - ro) * inv;
    vec3 t1 = (grid_centre() + grid_half() - ro) * inv;
    vec3 tmin = min(t0, t1);
    vec3 tmax = max(t0, t1);
    return vec2(max(max(tmin.x, tmin.y), tmin.z), min(min(tmax.x, tmax.y), tmax.z));
}

void main() {
    if (u_debug == 1) {
        float d = sample_sdf(u_probe);
        float inside = (d < 0.0) ? 1.0 : 0.0;
        frag_color = vec4(inside, clamp(d * 0.05 + 0.5, 0.0, 1.0), 0.25, 1.0);
        return;
    }
    vec2 ndc = gl_FragCoord.xy / u_resolution * 2.0 - 1.0;
    vec4 far_point = u_inv_view_proj * vec4(ndc, 1.0, 1.0);
    vec3 target = far_point.xyz / far_point.w;
    vec3 ro = u_eye;
    vec3 rd = normalize(target - ro);

    vec2 hit = grid_hit(ro, rd);
    float t = max(hit.x, 0.0);
    float t_far = hit.y;
    if (t_far <= t) {
        frag_color = vec4(0.055, 0.060, 0.075, 1.0);
        return;
    }

    float eps = 0.30 * u_res;
    bool found = false;
    for (int i = 0; i < 512; i++) {
        if (t > t_far) break;
        float d = sample_sdf(ro + rd * t);
        if (d < eps) { found = true; break; }
        t += max(d * 0.7, eps);
    }
    if (!found) {
        frag_color = vec4(0.055, 0.060, 0.075, 1.0);
        return;
    }

    vec3 p = ro + rd * max(t - eps, 0.0);
    vec3 g = sdf_gradient(p);
    float gl = length(g);
    vec3 n = gl > 1e-9 ? g / gl : -rd;

    if (u_debug == 2) { frag_color = vec4(abs(n) * 0.5 + 0.5, 1.0); return; }
    if (u_debug == 3) { frag_color = vec4(vec3(t / 200.0), 1.0); return; }
    if (u_debug == 4) { frag_color = vec4(vec3(sample_sdf(p) * 10.0 + 0.5), 1.0); return; }
    vec3 key = normalize(vec3(-0.45, -0.65, -1.0));
    vec3 fill = normalize(vec3(0.6, 0.4, -0.5));
    float light = 0.22 + 0.75 * max(dot(n, -key), 0.0) + 0.18 * max(dot(n, -fill), 0.0);

    float side = min(min(p.x - u_stock_min.x, u_stock_max.x - p.x), min(p.y - u_stock_min.y, u_stock_max.y - p.y));
    bool outer = side < 2.0 * u_res || p.z < u_stock_min.z + 2.0 * u_res;
    bool top = p.z > u_stock_max.z - 1.5 * u_res;
    vec3 base = (outer || top) ? vec3(0.52, 0.67, 0.82) : vec3(0.95, 0.62, 0.35);

    vec3 color = base * light;
    frag_color = vec4(pow(color, vec3(1.0 / 2.2)), 1.0);
}
"""


class SdfGpuViewer(QOpenGLWidget):
    """Carve and render the SDF entirely on the GPU."""

    def __init__(self, grid: SdfGrid, stamps: np.ndarray, top_z: float, tool_radius: float, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(640, 480)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._camera = OrbitCamera()
        self._grid = grid
        self._stamps = np.ascontiguousarray(stamps, dtype=np.float32)
        self._top_z = float(top_z)
        self._tool_radius = float(tool_radius)
        self._applied = 0
        self._pending_target = 0
        self._pending_reset = False
        self._debug_probe: tuple[float, float, float] | None = None
        self._debug_mode: int | None = None
        self._gl = None
        self._core = None
        self._ready = False
        self._gl_error: str | None = None
        self._compute: QOpenGLShaderProgram | None = None
        self._render: QOpenGLShaderProgram | None = None
        self._vao: QOpenGLVertexArrayObject | None = None
        self._vbo: QOpenGLBuffer | None = None
        self._sdf_texture: QOpenGLTexture | None = None
        self._stamp_texture: QOpenGLTexture | None = None
        self._last_mouse = None
        self._drag_mode: str | None = None

    @property
    def error(self) -> str | None:
        return self._gl_error

    @property
    def applied_stamps(self) -> int:
        return self._applied

    @property
    def total_stamps(self) -> int:
        return int(self._stamps.shape[0])

    def carve_to(self, target: int) -> None:
        """Request carving up to ``target`` stamps; applied on the next paint."""
        target = max(0, min(target, self.total_stamps))
        if target < self._applied:
            self._pending_reset = True
        self._pending_target = target
        self.update()

    def fit_view(self) -> None:
        b = self._grid.bounds
        aspect = self.width() / max(self.height(), 1)
        self._camera.fit((b.min_x, b.min_y, b.bottom_z), (b.max_x, b.max_y, b.top_z), aspect)
        self.update()

    # ------------------------------------------------------------------ GL
    def initializeGL(self) -> None:
        context = QOpenGLContext.currentContext()
        self._gl = context.functions() if context is not None else None
        self._core = None
        if context is not None:
            profile = QOpenGLVersionProfile()
            profile.setVersion(4, 3)
            profile.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
            self._core = QOpenGLVersionFunctionsFactory.get(profile, context)
            if self._core is not None:
                self._core.initializeOpenGLFunctions()
        try:
            self._compute = self._link(_COMPUTE, QOpenGLShader.ShaderTypeBit.Compute)
            self._render = self._link_render()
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
            self._render.bind()
            self._render.enableAttributeArray(0)
            self._render.setAttributeBuffer(0, GL_FLOAT, 0, 2, 2 * 4)
            self._render.release()
            self._vbo.release()
            self._vao.release()

            self._sdf_texture = QOpenGLTexture(QOpenGLTexture.Target.Target3D)
            self._sdf_texture.setFormat(QOpenGLTexture.TextureFormat.R32F)
            self._sdf_texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
            self._sdf_texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
            self._sdf_texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
            self._sdf_texture.setSize(self._grid.nx, self._grid.ny, self._grid.nz)
            self._sdf_texture.allocateStorage()

            count = max(1, self.total_stamps)
            self._stamp_texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
            self._stamp_texture.setFormat(QOpenGLTexture.TextureFormat.RGBA32F)
            self._stamp_texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
            self._stamp_texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
            self._stamp_texture.setSize(1, count)
            self._stamp_texture.allocateStorage()
            if self.total_stamps:
                payload = np.concatenate(
                    (
                        self._stamps,
                        np.full((self.total_stamps, 1), self._tool_radius, dtype=np.float32),
                    ),
                    axis=1,
                )
                self._stamp_texture.setData(
                    QOpenGLTexture.PixelFormat.RGBA,
                    QOpenGLTexture.PixelType.Float32,
                    payload.tobytes(),  # type: ignore[invalid-argument-type]
                )
        except Exception as exc:  # noqa: BLE001
            self._gl_error = f"{type(exc).__name__}: {exc}"
            self._ready = False
            return
        self._gl.glEnable(GL_DEPTH_TEST)
        context = self.context()
        if context is not None:
            context.aboutToBeDestroyed.connect(self._release_gl)
        self._ready = True
        self._init_sdf()
        self._pending_target = 0

    def _release_gl(self) -> None:
        """Free GPU objects while the context is still current."""
        self.makeCurrent()
        if self._sdf_texture is not None:
            self._sdf_texture.destroy()
            self._sdf_texture = None
        if self._stamp_texture is not None:
            self._stamp_texture.destroy()
            self._stamp_texture = None
        if self._vbo is not None:
            self._vbo.destroy()
            self._vbo = None
        if self._vao is not None:
            self._vao.destroy()
            self._vao = None
        self.doneCurrent()
        self._ready = False

    def _link(self, source: str, stage: QOpenGLShader.ShaderTypeBit) -> QOpenGLShaderProgram:
        program = QOpenGLShaderProgram()
        if not program.addShaderFromSourceCode(stage, source):
            raise RuntimeError(program.log())
        if not program.link():
            raise RuntimeError(program.log())
        return program

    def _link_render(self) -> QOpenGLShaderProgram:
        program = QOpenGLShaderProgram()
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERTEX):
            raise RuntimeError(program.log())
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, _FRAGMENT):
            raise RuntimeError(program.log())
        program.bindAttributeLocation("a_ndc", 0)
        if not program.link():
            raise RuntimeError(program.log())
        return program

    def _init_sdf(self) -> None:
        gl = self._gl
        if gl is None or self._core is None or self._compute is None or self._sdf_texture is None:
            return
        self._core.glBindImageTexture(0, self._sdf_texture.textureId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32F)
        self._compute.bind()
        self._set_compute_common(mode=0, offset=(0, 0, 0), count=0)
        groups = (
            (self._grid.nx + 7) // 8,
            (self._grid.ny + 7) // 8,
            (self._grid.nz + 3) // 4,
        )
        self._core.glDispatchCompute(*groups)
        self._core.glMemoryBarrier(GL_SHADER_IMAGE_ACCESS_BARRIER_BIT | GL_TEXTURE_FETCH_BARRIER_BIT)
        self._compute.release()

    def _set_compute_common(self, *, mode: int, offset: tuple[int, int, int], count: int) -> None:
        program = self._compute
        gl = self._gl
        if program is None or gl is None:
            return
        b = self._grid.bounds
        self._uniform_i("u_mode", mode)
        self._uniform_i("u_stamp_offset", 0)
        self._uniform_i("u_stamp_count", count)
        self._uniform_f3("u_region_offset", *offset)
        self._uniform_f3("u_grid_dim", self._grid.nx, self._grid.ny, self._grid.nz)
        self._uniform_f("u_res", self._grid.resolution_mm)
        self._uniform_f3("u_min_corner", *self._grid.min_corner)
        self._uniform_f3("u_stock_min", b.min_x, b.min_y, b.bottom_z)
        self._uniform_f3("u_stock_max", b.max_x, b.max_y, b.top_z)
        loc = program.uniformLocation(b"u_stamps")
        if loc >= 0:
            program.setUniformValue(loc, 0)

    def _carve_range(self, start: int, count: int) -> None:
        if self._core is None or self._compute is None or self._sdf_texture is None or count <= 0:
            return
        chunk = self._stamps[start : start + count]
        radius = self._tool_radius
        res = self._grid.resolution_mm
        min_corner = self._grid.min_corner
        ix0 = max(0, int(np.floor((chunk[:, 0].min() - radius - min_corner[0]) / res)))
        ix1 = min(self._grid.nx, int(np.ceil((chunk[:, 0].max() + radius - min_corner[0]) / res)) + 1)
        iy0 = max(0, int(np.floor((chunk[:, 1].min() - radius - min_corner[1]) / res)))
        iy1 = min(self._grid.ny, int(np.ceil((chunk[:, 1].max() + radius - min_corner[1]) / res)) + 1)
        iz0 = max(0, int(np.floor((chunk[:, 2].min() - min_corner[2]) / res)))
        iz1 = min(self._grid.nz, int(np.ceil((self._grid.bounds.top_z - min_corner[2]) / res)) + 1)
        if ix0 >= ix1 or iy0 >= iy1 or iz0 >= iz1:
            return
        self._core.glBindImageTexture(0, self._sdf_texture.textureId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32F)
        if self._stamp_texture is not None:
            if self._gl is not None:
                self._gl.glActiveTexture(GL_TEXTURE0)
            self._stamp_texture.bind(0)
        self._compute.bind()
        self._set_compute_common(mode=1, offset=(ix0, iy0, iz0), count=count)
        self._uniform_i("u_stamp_offset", start)
        groups = ((ix1 - ix0 + 7) // 8, (iy1 - iy0 + 7) // 8, (iz1 - iz0 + 3) // 4)
        self._core.glDispatchCompute(*groups)
        self._core.glMemoryBarrier(GL_SHADER_IMAGE_ACCESS_BARRIER_BIT | GL_TEXTURE_FETCH_BARRIER_BIT)
        self._compute.release()
        if self._stamp_texture is not None:
            self._stamp_texture.release(0)

    def _uniform_i(self, name: str, value: int) -> None:
        if self._compute is not None:
            loc = self._compute.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._compute.setUniformValue(loc, int(value))

    def _uniform_f(self, name: str, value: float) -> None:
        if self._compute is not None:
            loc = self._compute.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._compute.setUniformValue1f(loc, float(value))

    def _uniform_f3(self, name: str, x: float, y: float, z: float) -> None:
        if self._compute is not None:
            loc = self._compute.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._compute.setUniformValue(loc, float(x), float(y), float(z))

    def paintGL(self) -> None:
        gl = self._gl
        if gl is None:
            return
        if self._ready and self._pending_reset:
            self._init_sdf()
            self._applied = 0
            self._pending_reset = False
        if self._ready and self._pending_target > self._applied:
            remaining = self._pending_target - self._applied
            chunk = 256
            while remaining > 0:
                step = min(chunk, remaining)
                self._carve_range(self._applied, step)
                self._applied += step
                remaining -= step

        gl.glClearColor(0.055, 0.060, 0.075, 1.0)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        gl.glViewport(0, 0, self.width(), self.height())
        gl.glEnable(GL_DEPTH_TEST)
        if not self._ready or self._render is None or self._vao is None or self._sdf_texture is None:
            return

        dpr = self.devicePixelRatioF()
        aspect = self.width() / max(self.height(), 1)
        mvp = self._camera.view_projection(aspect)
        inv, _ok = mvp.inverted()
        eye = self._camera.eye()
        b = self._grid.bounds

        gl.glActiveTexture(GL_TEXTURE0)
        gl.glBindTexture(GL_TEXTURE_2D, 0)
        self._sdf_texture.bind(0)
        self._render.bind()
        self._set_render_i("u_sdf_tex", 0)
        self._set_render_f("u_res", self._grid.resolution_mm)
        self._set_render_f2("u_resolution", self.width() * dpr, self.height() * dpr)
        self._set_render_f3("u_min_corner", *self._grid.min_corner)
        self._set_render_f3("u_grid_dim", float(self._grid.nx), float(self._grid.ny), float(self._grid.nz))
        self._set_render_f3("u_eye", eye.x(), eye.y(), eye.z())
        self._set_render_matrix("u_inv_view_proj", inv)
        self._set_render_f3("u_stock_min", b.min_x, b.min_y, b.bottom_z)
        self._set_render_f3("u_stock_max", b.max_x, b.max_y, b.top_z)
        if self._debug_mode is not None:
            debug_mode = self._debug_mode
        else:
            debug_mode = 1 if self._debug_probe is not None else 0
        self._set_render_i("u_debug", debug_mode)
        probe = self._debug_probe or (0.0, 0.0, 0.0)
        self._set_render_f3("u_probe", *probe)
        self._vao.bind()
        gl.glDrawArrays(GL_TRIANGLES, 0, 6)
        self._vao.release()
        self._render.release()
        self._sdf_texture.release(0)

    def _set_render_i(self, name: str, value: int) -> None:
        if self._render is not None:
            loc = self._render.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._render.setUniformValue(loc, int(value))

    def _set_render_f(self, name: str, value: float) -> None:
        if self._render is not None:
            loc = self._render.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._render.setUniformValue1f(loc, float(value))

    def _set_render_f2(self, name: str, x: float, y: float) -> None:
        if self._render is not None:
            loc = self._render.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._render.setUniformValue(loc, float(x), float(y))

    def _set_render_f3(self, name: str, x: float, y: float, z: float) -> None:
        if self._render is not None:
            loc = self._render.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._render.setUniformValue(loc, float(x), float(y), float(z))

    def _set_render_matrix(self, name: str, value: QMatrix4x4) -> None:
        if self._render is not None:
            loc = self._render.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._render.setUniformValue(loc, value)

    # ------------------------------------------------------------------ input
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


class SdfGpuWindow(QMainWindow):
    """Play the machining: each tick carves the next batch of tool stamps on the GPU."""

    def __init__(
        self,
        grid: SdfGrid,
        stamps: np.ndarray,
        top_z: float,
        tool_radius: float,
        *,
        steps: int = 200,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._total = int(stamps.shape[0])
        self._per_step = max(1, self._total // max(1, steps))
        self._viewer = SdfGpuViewer(grid, stamps, top_z, tool_radius, self)
        self.setCentralWidget(self._viewer)
        self.setWindowTitle("AntCAM RC4 — GPU SDF view")
        self.resize(1180, 760)

        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)
        toolbar = QToolBar("Machining", self)
        toolbar.setMovable(False)
        self._play_action = QAction("Play", self)
        self._play_action.triggered.connect(self.play)
        reset = QAction("Reset", self)
        reset.triggered.connect(self.reset)
        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, self._total)
        self._slider.valueChanged.connect(self._on_slider)
        toolbar.addAction(self._play_action)
        toolbar.addAction(reset)
        toolbar.addWidget(self._slider)
        self.addToolBar(toolbar)
        self._status = QLabel(self)
        self.statusBar().addWidget(self._status, 1)
        self._viewer.fit_view()
        self._update_status(0)

    def _update_status(self, applied: int) -> None:
        self._status.setText(f"stamps {applied}/{self._total}")

    def _on_slider(self, value: int) -> None:
        self._viewer.carve_to(value)
        self._update_status(value)

    def play(self) -> None:
        if self._viewer.applied_stamps >= self._total:
            self._viewer.carve_to(0)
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
        self._viewer.carve_to(0)
        self._update_status(0)

    def _tick(self) -> None:
        applied = self._viewer.applied_stamps
        if applied >= self._total:
            self.pause()
            return
        target = min(self._total, applied + self._per_step)
        self._viewer.carve_to(target)
        self._slider.blockSignals(True)
        self._slider.setValue(target)
        self._slider.blockSignals(False)
        self._update_status(target)


def main(argv: list[str] | None = None) -> int:
    import argparse

    from antcam_rc4.simulation.demo import demo_session

    parser = argparse.ArgumentParser(description="AntCAM GPU SDF view")
    parser.add_argument("--demo", choices=["pocket", "vbit", "ball"], default="pocket")
    parser.add_argument("--resolution", type=float, default=0.15)
    parser.add_argument("--step", type=float, default=0.5)
    args = parser.parse_args(argv)

    fmt = QSurfaceFormat()
    fmt.setVersion(4, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)

    stock, _, _, tool, moves = demo_session(demo_key=args.demo, backend_name="heightfield")
    if tool.kind != "flat":
        raise SystemExit(f"the GPU SDF engine supports flat tools only, got {tool.kind!r}")
    grid = SdfGrid(stock, args.resolution)
    stamps = stamp_array(moves, step_mm=args.step)
    app = QApplication.instance() or QApplication(sys.argv)
    window = SdfGpuWindow(grid, stamps, stock.top_z, float(tool.radius_mm))
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
