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
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QMainWindow, QSlider, QToolBar

from antcam_rc4.simulation.demo import demo_jobs
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.sdf3d import SdfGrid, segment_array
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
uniform sampler2D u_stamps;  // RGBA32F, 2 texels per primitive: (x0,y0,x1,y1), (tip_z,0,0,0)
uniform int u_stamp_offset;
uniform int u_stamp_count;

uniform vec3 u_region_offset;
uniform vec3 u_grid_dim;
uniform vec3 u_min_corner;
uniform float u_res;
uniform vec3 u_stock_min;
uniform vec3 u_stock_max;
uniform int u_kind;
uniform float u_tool_r;
uniform float u_tool_a;
uniform float u_tool_b;

float box_sdf(vec3 p) {
    vec3 centre = 0.5 * (u_stock_min + u_stock_max);
    vec3 he = 0.5 * (u_stock_max - u_stock_min);
    vec3 q = abs(p - centre) - he;
    return length(max(q, vec3(0.0))) + min(max(q.x, max(q.y, q.z)), 0.0);
}

float combine(float a, float b) {
    float inside = max(a, b);
    float outside = length(max(vec2(a, b), vec2(0.0)));
    return inside > 0.0 ? outside : inside;
}

// Signed distance to the tool solid for a radial distance ``radial`` from its axis and a height
// ``dz`` above the tip.  u_kind: 0 flat, 1 ball, 2 bull, 3 vbit, 4 drill.  u_tool_r: radius.
// u_tool_a: corner radius (bull) or tip radius (vbit).  u_tool_b: tan(half angle) for cones.
float profile_sdf(float radial, float dz) {
    float above = -dz;          // the cutter removes material upward without bound

    if (u_kind == 0) return combine(radial - u_tool_r, above);

    if (u_kind == 1) {
        float ball = combine(length(vec2(radial, dz - u_tool_r)) - u_tool_r, above);
        // Above the equator the cutter is the shank: same radius, removal unbounded upward.
        float shank = combine(radial - u_tool_r, u_tool_r - dz);
        return min(ball, shank);
    }

    if (u_kind == 2) {
        float flat_radius = max(0.0, u_tool_r - u_tool_a);
        float bottom = combine(radial - flat_radius, above);
        float torus = length(vec2(radial - flat_radius, dz - u_tool_a)) - u_tool_a;
        float shank = combine(radial - u_tool_r, u_tool_a - dz);
        return min(min(bottom, combine(torus, above)), shank);
    }

    // vbit / drill: cone with a (possibly flat) tip
    float tip_radius = (u_kind == 3) ? u_tool_a : 0.0;
    float cone = (radial - tip_radius - u_tool_b * dz) / sqrt(1.0 + u_tool_b * u_tool_b);
    float cone_part = combine(cone, above);
    if (u_kind == 3) return cone_part;
    // drill: cylindrical shank above the conical point (continues upward without bound)
    float height = (u_tool_r - tip_radius) / max(u_tool_b, 1e-6);
    float body = combine(radial - u_tool_r, height - dz);
    cone_part = combine(cone_part, dz - height);
    return min(cone_part, body);
}

// Distance in XY from p to the segment a-b.
float segment_distance(vec2 p, vec2 a, vec2 b) {
    vec2 ab = b - a;
    float dd = dot(ab, ab);
    if (dd < 1e-12) return length(p - a);
    float t = clamp(dot(p - a, ab) / dd, 0.0, 1.0);
    return length(p - (a + t * ab));
}

// One carved primitive: the tool swept along a straight XY segment (exact swept volume).
float swept_sdf(vec3 p, vec4 seg, float tip_z) {
    float radial = segment_distance(p.xy, seg.xy, seg.zw);
    return profile_sdf(radial, p.z - tip_z);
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
            vec4 seg = texelFetch(u_stamps, ivec2(0, u_stamp_offset + i), 0);
            vec4 tip = texelFetch(u_stamps, ivec2(1, u_stamp_offset + i), 0);
            value = max(value, -swept_sdf(p, seg, tip.x));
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
uniform vec3 u_probe_du;
uniform vec3 u_probe_dv;
out vec4 frag_color;

// Probe point of this pixel: a single point (du = dv = 0) or a batch, where the probe address
// advances with the pixel index (used by the benchmark tool to sample thousands of points at once).
// gl_FragCoord is a half-integer pixel centre, so the index is `gl_FragCoord - 0.5`.
vec3 probe_point() {
    return u_probe + u_probe_du * (gl_FragCoord.x - 0.5) + u_probe_dv * (gl_FragCoord.y - 0.5);
}

// 16-bit fixed-point encoding of a signed distance in [-40, 40] mm, split over two channels.
vec4 encode_dist(float value) {
    float v = clamp(value / 40.0 + 0.5, 0.0, 1.0);
    float x = v * 255.0;
    return vec4(floor(x) / 255.0, x - floor(x), 0.0, 1.0);
}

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
    // Inside the grid the trilinear field is the material distance. Outside, extend it with the
    // distance to the grid box (a valid lower bound for the march) so there is no discontinuity
    // at the boundary: taking the max everywhere would distort the field inside by the margin.
    float outside = grid_box_dist(p);
    if (outside > 0.0) return max(trilinear_sdf(p), outside);
    return trilinear_sdf(p);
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
        float d = sample_sdf(probe_point());
        float inside = (d < 0.0) ? 1.0 : 0.0;
        frag_color = vec4(inside, clamp(d * 0.05 + 0.5, 0.0, 1.0), 0.25, 1.0);
        return;
    }
    if (u_debug == 6) { frag_color = vec4(0.5, 0.25, 0.125, 1.0); return; }
    if (u_debug == 5) {
        // 16-bit fixed-point encoding of the field for the CPU/GPU parity tool.
        frag_color = encode_dist(sample_sdf(probe_point()));
        return;
    }
    if (u_debug == 8) {
        // Surface height at the probe column: march down from the probe z until the field turns
        // negative, then bisect. Returns the zero level encoded in [stock_bottom, stock_top].
        vec3 p = probe_point();
        float z_out = p.z;
        float z_in = z_out;
        bool hit = false;
        for (int i = 0; i < 512; i++) {
            float z_next = z_out - u_res;
            if (sample_sdf(vec3(p.xy, z_next)) < 0.0) {
                z_in = z_next;
                hit = true;
                break;
            }
            z_out = z_next;
        }
        float z = 0.5 * (z_out + z_in);
        if (hit) {
            for (int i = 0; i < 10; i++) {
                float zm = 0.5 * (z_out + z_in);
                if (sample_sdf(vec3(p.xy, zm)) < 0.0) z_in = zm; else z_out = zm;
            }
            z = 0.5 * (z_out + z_in);
        }
        if (!hit || isnan(z)) {
            frag_color = vec4(0.0, 0.0, 0.0, 1.0);
            return;
        }
        float t = (z - u_stock_min.z) / max(u_stock_max.z - u_stock_min.z, 1e-6);
        float x = clamp(t, 0.0, 1.0) * 255.0;
        frag_color = vec4(floor(x) / 255.0, x - floor(x), 1.0, 1.0);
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
    int steps = 0;
    for (int i = 0; i < 512; i++) {
        steps++;
        if (t > t_far) break;
        float d = sample_sdf(ro + rd * t);
        if (d < eps) { found = true; break; }
        t += max(d * 0.7, eps);
    }
    if (!found) {
        frag_color = vec4(0.055, 0.060, 0.075, 1.0);
        return;
    }
    if (u_debug == 7) {
        // Sphere-tracing cost per pixel (plan step B): red = steps / 512, green = hit mask.
        frag_color = vec4(float(steps) / 512.0, 1.0, 0.0, 1.0);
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

    def __init__(
        self, grid: SdfGrid, primitives: np.ndarray, top_z: float, tool: RevolvedToolProfile, parent=None
    ) -> None:
        super().__init__(parent)
        self.setMinimumSize(640, 480)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._camera = OrbitCamera()
        self._grid = grid
        self._primitives = np.ascontiguousarray(primitives, dtype=np.float32)
        self._top_z = float(top_z)
        self._tool = tool
        self._tool_radius = float(tool.radius_mm)
        self._applied = 0
        self._pending_target = 0
        self._pending_reset = False
        self._pending_tool = False
        self._debug_probe: tuple[float, float, float] | None = None
        self._debug_probe_grid: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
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
        return int(self._primitives.shape[0])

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

            self._upload_stamps()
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

    def set_tool(self, tool: RevolvedToolProfile, primitives: np.ndarray) -> None:
        """Switch cutter (and its stamp positions) without recreating the window."""
        self._tool = tool
        self._tool_radius = float(tool.radius_mm)
        self._primitives = np.ascontiguousarray(primitives, dtype=np.float32)
        self._pending_tool = True
        self._pending_target = 0
        self._applied = 0
        self.update()

    def _upload_stamps(self) -> None:
        """(Re)create the primitive texture: two RGBA32F texels per swept segment.

        Row i, texel 0 holds the segment ``(x0, y0, x1, y1)``; row i, texel 1 holds ``(tip_z, 0, 0, 0)``.
        """
        count = max(1, self.total_stamps)
        if self._stamp_texture is not None and self._stamp_texture.height() != count:
            self._stamp_texture.destroy()
            self._stamp_texture = None
        if self._stamp_texture is None:
            self._stamp_texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
            self._stamp_texture.setFormat(QOpenGLTexture.TextureFormat.RGBA32F)
            self._stamp_texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
            self._stamp_texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
            self._stamp_texture.setSize(2, count)
            self._stamp_texture.allocateStorage()
        payload = np.zeros((count, 2, 4), dtype=np.float32)
        if self.total_stamps:
            payload[: self.total_stamps, 0, :4] = self._primitives[:, :4]
            payload[: self.total_stamps, 1, 0] = self._primitives[:, 4]
        self._stamp_texture.setData(
            QOpenGLTexture.PixelFormat.RGBA,
            QOpenGLTexture.PixelType.Float32,
            payload.tobytes(),  # type: ignore[invalid-argument-type]
        )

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
        self._set_tool_uniforms()
        loc = program.uniformLocation(b"u_stamps")
        if loc >= 0:
            program.setUniformValue(loc, 0)

    def _carve_range(self, start: int, count: int) -> None:
        if self._core is None or self._compute is None or self._sdf_texture is None or count <= 0:
            return
        chunk = self._primitives[start : start + count]
        res = self._grid.resolution_mm
        min_corner = self._grid.min_corner
        # Per-chunk footprint: cones grow with height, and a couple of voxels of margin keep the
        # trilinear blend of the carved/uncarved boundary away from where the field matters.
        radius = max(self._footprint_radius(float(tip)) for tip in chunk[:, 4]) + 2.0 * res
        min_x = min(chunk[:, 0].min(), chunk[:, 2].min())
        max_x = max(chunk[:, 0].max(), chunk[:, 2].max())
        min_y = min(chunk[:, 1].min(), chunk[:, 3].min())
        max_y = max(chunk[:, 1].max(), chunk[:, 3].max())
        ix0 = max(0, int(np.floor((min_x - radius - min_corner[0]) / res)))
        ix1 = min(self._grid.nx, int(np.ceil((max_x + radius - min_corner[0]) / res)) + 1)
        iy0 = max(0, int(np.floor((min_y - radius - min_corner[1]) / res)))
        iy1 = min(self._grid.ny, int(np.ceil((max_y + radius - min_corner[1]) / res)) + 1)
        # Extend a few voxels below the tip: the material just under the cut floor must get the exact
        # field (distance to the new floor), not the untouched stock value.
        iz0 = max(0, int(np.floor((chunk[:, 4].min() - 4.0 * res - min_corner[2]) / res)))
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

    def _footprint_radius(self, tip_z: float) -> float:
        """Largest radius the cutter can remove at the stock top for this tip height.

        Flat/ball/bull are bounded by the shank radius; the cones of a V-bit or drill grow with
        height, so the bounding box must use their radius at the stock top.
        """
        tool = self._tool
        radius = float(tool.radius_mm)
        if tool.kind not in {"vbit", "drill"}:
            return radius
        half = (tool.v_angle_deg or 60.0) * 0.5 if tool.kind == "vbit" else tool.drill_point_angle_deg * 0.5
        tan_half = float(np.tan(np.radians(half)))
        tip_radius = float(tool.tip_diameter_mm) * 0.5 if tool.kind == "vbit" else 0.0
        height = max(0.0, self._grid.bounds.top_z - tip_z)
        return max(radius, tip_radius + tan_half * height)

    def _set_tool_uniforms(self) -> None:
        tool = self._tool
        kind = {"flat": 0, "ball": 1, "bull": 2, "vbit": 3, "drill": 4}[tool.kind]
        param_a = float(tool.corner_radius_mm) if tool.kind == "bull" else float(tool.tip_diameter_mm) * 0.5
        if tool.kind in {"vbit", "drill"}:
            half = (tool.v_angle_deg or 60.0) * 0.5 if tool.kind == "vbit" else tool.drill_point_angle_deg * 0.5
            param_b = float(np.tan(np.radians(half)))
        else:
            param_b = 0.0
        self._uniform_i("u_kind", kind)
        self._uniform_f("u_tool_r", float(tool.radius_mm))
        self._uniform_f("u_tool_a", param_a)
        self._uniform_f("u_tool_b", param_b)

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
        if self._ready and self._pending_tool:
            self._upload_stamps()
            self._init_sdf()
            self._applied = 0
            self._pending_target = 0
            self._pending_tool = False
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
        du, dv = self._debug_probe_grid or ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self._set_render_f3("u_probe_du", *du)
        self._set_render_f3("u_probe_dv", *dv)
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
        primitives: np.ndarray,
        top_z: float,
        tool: RevolvedToolProfile,
        *,
        steps: int = 200,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._grid = grid
        self._top_z = top_z
        self._steps = steps
        self._total = int(primitives.shape[0])
        self._per_step = max(1, self._total // max(1, steps))
        self._viewer = SdfGpuViewer(grid, primitives, top_z, tool, self)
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
        self._demo_combo = QComboBox(self)
        for job in demo_jobs():
            self._demo_combo.addItem(job.name, job.key)
        self._demo_combo.currentIndexChanged.connect(self._on_demo_changed)
        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, self._total)
        self._slider.valueChanged.connect(self._on_slider)
        toolbar.addAction(self._play_action)
        toolbar.addAction(reset)
        toolbar.addWidget(self._demo_combo)
        toolbar.addWidget(self._slider)
        self.addToolBar(toolbar)
        self._status = QLabel(self)
        self.statusBar().addWidget(self._status, 1)
        self._viewer.fit_view()
        self._update_status(0)

    def select_demo(self, key: str) -> None:
        index = self._demo_combo.findData(key)
        if index >= 0:
            self._demo_combo.setCurrentIndex(index)

    def _on_demo_changed(self, _index: int) -> None:
        key = self._demo_combo.currentData()
        if not key:
            return
        from antcam_rc4.simulation.demo import demo_session
        from antcam_rc4.simulation.sdf3d import segment_array

        stock, _, _, tool, moves = demo_session(demo_key=key, backend_name="heightfield")
        primitives = segment_array(moves, chunk_mm=1.0)
        self.pause()
        self._total = int(primitives.shape[0])
        self._per_step = max(1, self._total // max(1, self._steps))
        self._slider.setRange(0, self._total)
        self._slider.setValue(0)
        self._viewer.set_tool(tool, primitives)
        self._update_status(0)
        self.setWindowTitle(f"AntCAM RC4 — GPU SDF view · {tool.kind} Ø{tool.diameter_mm:g} mm")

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
    parser.add_argument("--demo", choices=[job.key for job in demo_jobs()], default="pocket")
    parser.add_argument("--resolution", type=float, default=0.1)
    parser.add_argument("--step", type=float, default=1.0, help="segment length along the path (mm)")
    args = parser.parse_args(argv)

    fmt = QSurfaceFormat()
    fmt.setVersion(4, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)

    stock, _, _, tool, moves = demo_session(demo_key=args.demo, backend_name="heightfield")
    grid = SdfGrid(stock, args.resolution)
    primitives = segment_array(moves, chunk_mm=args.step)
    app = QApplication.instance() or QApplication(sys.argv)
    window = SdfGpuWindow(grid, primitives, stock.top_z, tool)
    window.select_demo(args.demo)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
