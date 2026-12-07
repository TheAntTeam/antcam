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
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QGuiApplication,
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
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QSlider,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from antcam_rc4.simulation.banded import BandedGrid
from antcam_rc4.simulation.brick_atlas import BrickAtlas
from antcam_rc4.simulation.contracts import StockBounds
from antcam_rc4.simulation.demo import DemoScene, collision_demo, demo_jobs, scene_for_demo
from antcam_rc4.simulation.holder import HolderProfile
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
GL_TEXTURE_3D = 0x806F
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_MAG_FILTER = 0x2800
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_TEXTURE_WRAP_R = 0x8072
GL_NEAREST = 0x2600
GL_CLAMP_TO_EDGE = 0x812F
GL_RED = 0x1903
GL_RED_INTEGER = 0x8D94
GL_INT = 0x1404
GL_UNSIGNED_BYTE = 0x1401
GL_R32I = 0x823C
GL_R32UI = 0x8236
GL_R8UI = 0x8232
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
uniform float u_tool_len;    // flute length (<= 0: unknown, the body is not capped above)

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
// Signed distance to the volume the cutter removes: the tool body (bottom profile, then a cylinder
// of the shank radius) up to the end of the flutes (u_tool_len <= 0: unknown, assumed unbounded).
// Capping the body at the shank radius is what stops a 30-degree V-bit from removing a cone wider
// than its own shank high up.
float profile_sdf(float radial, float dz) {
    float above = -dz;          // negative above the tip: the body starts there
    float body;

    if (u_kind == 0) {
        body = combine(radial - u_tool_r, above);
    } else if (u_kind == 1) {
        float ball = combine(length(vec2(radial, dz - u_tool_r)) - u_tool_r, above);
        float shank = combine(radial - u_tool_r, u_tool_r - dz);
        body = min(ball, shank);
    } else if (u_kind == 2) {
        float flat_radius = max(0.0, u_tool_r - u_tool_a);
        float bottom = combine(radial - flat_radius, above);
        float torus = length(vec2(radial - flat_radius, dz - u_tool_a)) - u_tool_a;
        float shank = combine(radial - u_tool_r, u_tool_a - dz);
        body = min(min(bottom, combine(torus, above)), shank);
    } else {
        // vbit / drill: cone with a (possibly flat) tip, capped at the shank diameter
        float tip_radius = (u_kind == 3) ? u_tool_a : 0.0;
        float cone = (radial - tip_radius - u_tool_b * dz) / sqrt(1.0 + u_tool_b * u_tool_b);
        float cone_height = (u_tool_r - tip_radius) / max(u_tool_b, 1e-6);
        float cone_part = combine(combine(cone, above), dz - cone_height);
        body = min(cone_part, combine(radial - u_tool_r, cone_height - dz));
    }
    if (u_tool_len > 0.0) body = max(body, dz - u_tool_len);
    return body;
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

_CARVE_BRICK = """
#version 430 core
// One workgroup per brick: the 8x8x8 invocations are the brick's cells, so the allocator only has to
// agree inside the group (shared memory + a barrier) instead of across the dispatch.
layout(local_size_x = 8, local_size_y = 8, local_size_z = 8) in;
layout(r32f, binding = 0) uniform image3D u_table;    // per brick: (slot + 1) * 4 + state
layout(r32f, binding = 1) uniform image3D u_atlas;    // (volume, 1, capacity): one slice per slot
layout(r32ui, binding = 2) uniform uimage3D u_counter;  // 1x1x1: next never-used slot
layout(r32ui, binding = 3) uniform uimage3D u_free;      // released slots, a stack
layout(r32ui, binding = 4) uniform uimage3D u_free_count;

uniform sampler2D u_stamps;   // RGBA32F, 2 texels per primitive: (x0,y0,x1,y1), (tip_z,0,0,0)
uniform int u_stamp_offset;
uniform int u_stamp_count;

uniform vec3 u_brick_origin;   // first brick of this dispatch (floats: the binding has no ivec3 setter)
uniform vec3 u_lattice;        // brick lattice dimensions
uniform vec3 u_grid_dim;       // grid dimensions in cells
uniform vec3 u_min_corner;
uniform float u_res;
uniform int u_block;
uniform int u_volume;          // values per brick block (padding included)
uniform int u_square;          // padded side, block + 2 * pad
uniform int u_pad;
uniform vec3 u_stock_min;
uniform vec3 u_stock_max;
uniform int u_kind;
uniform float u_tool_r;
uniform float u_tool_a;
uniform float u_tool_b;
uniform float u_tool_len;

shared int s_slot;
shared int s_state;
shared int s_fresh;

float stock_box_sdf(vec3 p) {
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

float profile_sdf(float radial, float dz) {
    float above = -dz;
    float body;
    if (u_kind == 0) {
        body = combine(radial - u_tool_r, above);
    } else if (u_kind == 1) {
        float ball = combine(length(vec2(radial, dz - u_tool_r)) - u_tool_r, above);
        float shank = combine(radial - u_tool_r, u_tool_r - dz);
        body = min(ball, shank);
    } else if (u_kind == 2) {
        float flat_radius = max(0.0, u_tool_r - u_tool_a);
        float bottom = combine(radial - flat_radius, above);
        float torus = length(vec2(radial - flat_radius, dz - u_tool_a)) - u_tool_a;
        float shank = combine(radial - u_tool_r, u_tool_a - dz);
        body = min(min(bottom, combine(torus, above)), shank);
    } else {
        float tip_radius = (u_kind == 3) ? u_tool_a : 0.0;
        float cone = (radial - tip_radius - u_tool_b * dz) / sqrt(1.0 + u_tool_b * u_tool_b);
        float cone_height = (u_tool_r - tip_radius) / max(u_tool_b, 1e-6);
        float cone_part = combine(combine(cone, above), dz - cone_height);
        body = min(cone_part, combine(radial - u_tool_r, cone_height - dz));
    }
    if (u_tool_len > 0.0) body = max(body, dz - u_tool_len);
    return body;
}

float segment_distance(vec2 p, vec2 a, vec2 b) {
    vec2 ab = b - a;
    float dd = dot(ab, ab);
    if (dd < 1e-12) return length(p - a);
    float t = clamp(dot(p - a, ab) / dd, 0.0, 1.0);
    return length(p - (a + t * ab));
}

float swept_sdf(vec3 p, vec4 seg, float tip_z) {
    return profile_sdf(segment_distance(p.xy, seg.xy, seg.zw), p.z - tip_z);
}

int local_index(ivec3 local) {
    ivec3 shifted = local + ivec3(u_pad);
    return (shifted.x * u_square + shifted.y) * (u_block + 2 * u_pad) + shifted.z;
}

void main() {
    ivec3 brick = ivec3(gl_WorkGroupID) + ivec3(u_brick_origin);
    ivec3 local = ivec3(gl_LocalInvocationID);
    if (any(greaterThanEqual(brick, ivec3(u_lattice)))) return;
    if (all(equal(local, ivec3(0)))) {
        int code = int(imageLoad(u_table, brick).r + 0.5);
        int state = code & 3;
        int slot = (code >> 2) - 1;
        int fresh = 0;
        if (state == 0) {  // solid stock -> allocate on first touch
            // Reuse a slot released by a drained brick (M4) before growing the atlas.
            uint free_count = imageLoad(u_free_count, ivec3(0)).r;
            if (free_count > 0u) {
                uint position = imageAtomicAdd(u_free_count, ivec3(0), uint(0) - 1u);
                slot = int(imageLoad(u_free, ivec3(int(position - 1u), 0, 0)).r);
            } else {
                slot = int(imageAtomicAdd(u_counter, ivec3(0), uint(1)));
            }
            state = 1;     // band
            fresh = 1;
            imageStore(u_table, brick, vec4(float((slot + 1) * 4 + state)));
        }
        s_slot = slot;
        s_state = state;
        s_fresh = fresh;
    }
    barrier();
    if (s_state == 2) return;  // air: carving only removes material

    // Every cell of the brick is written: a fresh brick starts as untouched stock everywhere, and the
    // ones outside the pass box simply keep the stock distance (`max(box, -swept)` with the sweep far).
    ivec3 cell = brick * u_block + local;
    vec3 p = u_min_corner + (vec3(cell) + 0.5) * u_res;
    int index = local_index(local);
    // A freshly allocated brick starts from the untouched stock, an existing one from its own value.
    float value = (s_fresh == 1) ? stock_box_sdf(p) : imageLoad(u_atlas, ivec3(index, 0, s_slot)).r;
    for (int i = 0; i < u_stamp_count; i++) {
        vec4 seg = texelFetch(u_stamps, ivec2(0, u_stamp_offset + i), 0);
        vec4 tip = texelFetch(u_stamps, ivec2(1, u_stamp_offset + i), 0);
        value = max(value, -swept_sdf(p, seg, tip.x));
    }
    imageStore(u_atlas, ivec3(index, 0, s_slot), vec4(value));
    // Padding mirrors the border: the texel at a padded position holds its clamped interior value.
    for (int dx = -1; dx <= 1; dx++) {
        for (int dy = -1; dy <= 1; dy++) {
            for (int dz = -1; dz <= 1; dz++) {
                ivec3 target = local + ivec3(dx, dy, dz);
                bool padded = any(lessThan(target, ivec3(0))) || any(greaterThanEqual(target, ivec3(u_block)));
                if (!padded) continue;
                ivec3 clamped = clamp(target, ivec3(0), ivec3(u_block - 1));
                if (any(notEqual(clamped, local))) continue;  // one writer per padded texel
                imageStore(u_atlas, ivec3(local_index(target), 0, s_slot), vec4(value));
            }
        }
    }
}
"""

_RELEASE_BRICK = """
#version 430 core
// Second pass of the brick carving (plan M4): a brick whose cells all read farther than the band is
// *removed*, its slot goes back to the free list and its minimum is kept as the brick's lower bound —
// the GPU twin of `BandedGrid._release` and `air_bound`.
layout(local_size_x = 8, local_size_y = 8, local_size_z = 8) in;
layout(r32f, binding = 0) uniform image3D u_table;
layout(r32f, binding = 1) uniform image3D u_atlas;
layout(r32f, binding = 2) uniform image3D u_air_bound;
layout(r32ui, binding = 3) uniform uimage3D u_free;
layout(r32ui, binding = 4) uniform uimage3D u_free_count;

uniform vec3 u_brick_origin;
uniform vec3 u_lattice;
uniform float u_band;
uniform int u_block;
uniform int u_square;
uniform int u_pad;

shared int s_min_bits;
shared int s_slot;
shared int s_state;

// `atomicMin` only exists for integers: for non-negative floats the bit pattern is monotone, so the
// minimum is taken on the bits (negative values never drain a brick anyway).

void main() {
    ivec3 brick = ivec3(gl_WorkGroupID) + ivec3(u_brick_origin);
    ivec3 local = ivec3(gl_LocalInvocationID);
    if (any(greaterThanEqual(brick, ivec3(u_lattice)))) return;
    if (all(equal(local, ivec3(0)))) {
        int code = int(imageLoad(u_table, brick).r + 0.5);
        s_state = code & 3;
        s_slot = (code >> 2) - 1;
        s_min_bits = 0x7F7FFFFF;  // FLT_MAX
    }
    barrier();
    if (s_state != 1) return;  // only a band brick can drain
    ivec3 shifted = local + ivec3(u_pad);
    int index = (shifted.x * u_square + shifted.y) * (u_block + 2 * u_pad) + shifted.z;
    float value = imageLoad(u_atlas, ivec3(index, 0, s_slot)).r;
    atomicMin(s_min_bits, floatBitsToInt(value));
    barrier();
    if (all(equal(local, ivec3(0)))) {
        float lowest = intBitsToFloat(s_min_bits);
        imageStore(u_air_bound, brick, vec4(lowest));
        if (lowest > u_band) {
            // Drained: the brick answers the saturation value from now on and its slot is reusable.
            imageStore(u_table, brick, vec4(2.0));
            uint slot = uint(s_slot);
            uint position = imageAtomicAdd(u_free_count, ivec3(0), 1u);
            imageStore(u_free, ivec3(int(position), 0, 0), uvec4(slot));
        }
    }
}
"""

_CLEAR_BRICK = """
#version 430 core
layout(local_size_x = 8, local_size_y = 8, local_size_z = 4) in;
layout(r32f, binding = 0) uniform image3D u_target;
layout(r32ui, binding = 1) uniform uimage3D u_counter;
layout(r32f, binding = 2) uniform image3D u_bounds;
layout(r32ui, binding = 3) uniform uimage3D u_free_count;
uniform vec3 u_dims;
uniform int u_zero_counter;

void main() {
    ivec3 cell = ivec3(gl_GlobalInvocationID);
    if (all(lessThan(cell, ivec3(u_dims)))) {
        imageStore(u_target, cell, vec4(0.0));
        imageStore(u_bounds, cell, vec4(0.0));
    }
    if (u_zero_counter == 1 && all(equal(cell, ivec3(0)))) {
        imageStore(u_counter, ivec3(0), uvec4(0u));
        imageStore(u_free_count, ivec3(0), uvec4(0u));
    }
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
uniform int u_assembly;            // 1 = draw the shank and the holder over the material
uniform int u_tool_on;             // 1 = draw the cutter body itself
uniform vec3 u_assembly_origin;    // tool tip position (world)
uniform vec4 u_assembly_radii;     // shank radius, shank bottom height, holder radius, holder bottom
uniform int u_kind;                // cutter kind, ids as in the compute shader
uniform float u_tool_r;
uniform float u_tool_a;
uniform float u_tool_b;
uniform float u_tool_len;          // flute length (<= 0: unknown, not capped)

// Narrow band (plan `PLAN_SDF_GPU_NARROW_BAND.md`): the field can live in bricks instead of one dense
// texture. `u_brick == 0` keeps the dense path byte for byte; with `u_brick == 1` a tap reads the
// brick's padded square in `u_atlas` after asking `u_state`/`u_slot` at brick resolution, exactly as
// `simulation/brick_atlas.py:BrickAtlas.cell_value` does on the CPU (the parity tool compares them).
uniform int u_brick;
// Both tables travel as 2D RGBA32F textures, four values per texel: that is the upload path that
// works in this binding (a 3D texture silently delivered zeros, `PYSIDE6_GL_FINDINGS.md`).
uniform sampler2D u_atlas;         // the atlas of padded bricks, flattened in C order
uniform sampler2D u_table;         // per brick: (slot + 1) * 4 + state (0 solid, 1 band, 2 air)
uniform vec3 u_lattice;            // brick lattice dimensions (for the table index)
uniform int u_atlas_volume;        // values per brick block in the flat atlas
uniform int u_atlas_cols;          // texels per row of the two flattened images
uniform int u_table_cols;
uniform sampler3D u_atlas3d;       // M3: atlas owned by the GPU, one slice per brick
uniform sampler3D u_table3d;       // M3: brick table owned by the GPU
uniform int u_owned;               // 1 = the tables live on the GPU (carved there), 0 = flat images
uniform usampler3D u_counter3d;     // M4: slots ever used (integer texture, unsigned sampler)
uniform usampler3D u_free_count3d;  // M4: slots on the free list
uniform int u_block;               // brick side in cells
uniform int u_square;              // brick square side in the atlas (block + 2 * padding)
uniform int u_pad;                 // padding cells in a square
uniform int u_cols;                // squares per atlas row
uniform float u_band;              // saturation value of an air brick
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

// Distance to the stock box: what a solid brick answers without any texel (no carving ever touched it).
float stock_box_sdf(vec3 p) {
    vec3 centre = 0.5 * (u_stock_min + u_stock_max);
    vec3 he = 0.5 * (u_stock_max - u_stock_min);
    vec3 q = abs(p - centre) - he;
    return length(max(q, vec3(0.0))) + min(max(q.x, max(q.y, q.z)), 0.0);
}

// One value out of a 2D RGBA32F image holding four per texel (`simulation/brick_atlas.py` packing).
float flat_texel(sampler2D source, int columns, int index) {
    int texel = index >> 2;
    return texelFetch(source, ivec2(texel % columns, texel / columns), 0)[index & 3];
}

float cell_sdf(ivec3 c) {
    if (u_brick == 0) return texel_sdf(c);
    ivec3 b = c / u_block;
    ivec3 l = c - b * u_block;
    ivec3 lattice = ivec3(u_lattice);
    int code;
    if (u_owned == 1) {
        code = int(texelFetch(u_table3d, b, 0).r + 0.5);
    } else {
        // C order of a numpy array of shape (X, Y, Z): x-major, i.e. ((x * Y) + y) * Z + z.
        code = int(flat_texel(u_table, u_table_cols, (b.x * lattice.y + b.y) * lattice.z + b.z) + 0.5);
    }
    int state = code & 3;
    if (state == 0) return stock_box_sdf(u_min_corner + (vec3(c) + 0.5) * u_res);
    if (state == 2) return u_band;
    int slot = (code >> 2) - 1;
    // One contiguous block per brick: (x * square + y) * depth + z, all shifted by the padding.
    ivec3 shifted = l + ivec3(u_pad);
    int local_index = (shifted.x * u_square + shifted.y) * (u_block + 2 * u_pad) + shifted.z;
    if (u_owned == 1) return texelFetch(u_atlas3d, ivec3(local_index, 0, slot), 0).r;
    return flat_texel(u_atlas, u_atlas_cols, slot * u_atlas_volume + local_index);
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
    float c000 = cell_sdf(i0);
    float c100 = cell_sdf(i0 + ivec3(1, 0, 0));
    float c010 = cell_sdf(i0 + ivec3(0, 1, 0));
    float c110 = cell_sdf(i0 + ivec3(1, 1, 0));
    float c001 = cell_sdf(i0 + ivec3(0, 0, 1));
    float c101 = cell_sdf(i0 + ivec3(1, 0, 1));
    float c011 = cell_sdf(i0 + ivec3(0, 1, 1));
    float c111 = cell_sdf(i0 + ivec3(1, 1, 1));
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

// Exact intersection of two member solids (same helper as the compute shader).
float combine(float a, float b) {
    float inside = max(a, b);
    float outside = length(max(vec2(a, b), vec2(0.0)));
    return inside > 0.0 ? outside : inside;
}

// Cutting part of the cutter, same geometry the compute shader removes: bottom profile, then a
// cylinder of the shank radius, stopped at the end of the flutes.
float cutter_sdf(vec3 p) {
    vec3 q = p - u_assembly_origin;
    float dz = q.z;
    if (dz < 0.0) return 1e6;  // below the tip the tool does not remove anything
    float radial = length(q.xy);
    float above = -dz;
    float body;
    if (u_kind == 0) {
        body = combine(radial - u_tool_r, above);
    } else if (u_kind == 1) {
        body = min(combine(length(vec2(radial, dz - u_tool_r)) - u_tool_r, above),
                   combine(radial - u_tool_r, u_tool_r - dz));
    } else if (u_kind == 2) {
        float flat_radius = max(0.0, u_tool_r - u_tool_a);
        body = min(min(combine(radial - flat_radius, above),
                       combine(length(vec2(radial - flat_radius, dz - u_tool_a)) - u_tool_a, above)),
                   combine(radial - u_tool_r, u_tool_a - dz));
    } else {
        float tip_radius = (u_kind == 3) ? u_tool_a : 0.0;
        float cone = (radial - tip_radius - u_tool_b * dz) / sqrt(1.0 + u_tool_b * u_tool_b);
        float cone_height = (u_tool_r - tip_radius) / max(u_tool_b, 1e-6);
        body = min(combine(combine(cone, above), dz - cone_height),
                   combine(radial - u_tool_r, cone_height - dz));
    }
    if (u_tool_len > 0.0) body = max(body, dz - u_tool_len);
    return body;
}

// Shank and holder: the part of the assembly that does not cut, so touching material is a collision.
float holder_sdf(vec3 p) {
    vec3 q = p - u_assembly_origin;
    if (q.z < 0.0) return 1e6;
    float radial = length(q.xy);
    float shank = max(radial - u_assembly_radii.x, u_assembly_radii.y - q.z);
    float holder = max(radial - u_assembly_radii.z, u_assembly_radii.w - q.z);
    return min(shank, holder);
}

// Whole tool the ray can hit: cutter, shank and holder, as selected by u_tool_on / u_assembly.
float overlay_sdf(vec3 p) {
    float d = 1e6;
    if (u_tool_on == 1) d = cutter_sdf(p);
    if (u_assembly == 1) d = min(d, holder_sdf(p));
    return d;
}

vec3 overlay_gradient(vec3 p) {
    float h = 0.5 * u_res;
    return vec3(
        overlay_sdf(p + vec3(h, 0.0, 0.0)) - overlay_sdf(p - vec3(h, 0.0, 0.0)),
        overlay_sdf(p + vec3(0.0, h, 0.0)) - overlay_sdf(p - vec3(0.0, h, 0.0)),
        overlay_sdf(p + vec3(0.0, 0.0, h)) - overlay_sdf(p - vec3(0.0, 0.0, h))
    );
}

// First hit of the ray with the tool, or -1 when it is not in front of `t_limit`.
float trace_overlay(vec3 ro, vec3 rd, float t_start, float t_limit) {
    float t = t_start;
    // Below the tip the SDF is huge and the first step would jump past the hit: skip straight to
    // the tip plane instead.
    if (ro.z + rd.z * t < u_assembly_origin.z) {
        if (rd.z <= 1e-6) return -1.0;
        t = max(t, (u_assembly_origin.z - ro.z) / rd.z);
    }
    float eps = 0.25 * u_res;
    for (int i = 0; i < 256; i++) {
        float d = overlay_sdf(ro + rd * t);
        if (d < eps) return t;
        t += max(d * 0.9, eps);
        if (t > t_limit) return -1.0;
    }
    return -1.0;
}

void main() {
    if (u_debug == 1) {
        float d = sample_sdf(probe_point());
        float inside = (d < 0.0) ? 1.0 : 0.0;
        frag_color = vec4(inside, clamp(d * 0.05 + 0.5, 0.0, 1.0), 0.25, 1.0);
        return;
    }
    if (u_debug == 6) { frag_color = vec4(0.5, 0.25, 0.125, 1.0); return; }
    if (u_debug == 9) {
        // Brick table probe (narrow-band parity): state of the brick holding the probe point, and
        // whether the shader is in brick mode at all.
        vec3 q = probe_point();
        ivec3 c = ivec3(floor((q - u_min_corner) / u_res - 0.5));
        ivec3 b = c / u_block;
        ivec3 lattice = ivec3(u_lattice);
        int code;
        if (u_owned == 1) {
            code = int(texelFetch(u_table3d, b, 0).r + 0.5);
        } else {
            code = int(flat_texel(u_table, u_table_cols, (b.x * lattice.y + b.y) * lattice.z + b.z) + 0.5);
        }
        frag_color = vec4(float(code & 255) / 255.0, float((code >> 8) & 255) / 255.0, float(u_brick), 1.0);
        return;
    }
    if (u_debug == 14) {
        // M4 counters: slots ever used (bump), slots on the free list, band of an air brick.
        frag_color = vec4(
            float(int(texelFetch(u_counter3d, ivec3(0), 0).r)) / 1023.0,
            float(int(texelFetch(u_free_count3d, ivec3(0), 0).r)) / 1023.0,
            1.0,
            1.0
        );
        return;
    }
    if (u_debug == 13) {
        // What `cell_sdf` computes for the probe point, as numbers: index, slot, cell.x % 16.
        vec3 q = probe_point();
        ivec3 c = ivec3(floor((q - u_min_corner) / u_res - 0.5));
        ivec3 b = c / u_block;
        ivec3 l = c - b * u_block;
        int code = int(texelFetch(u_table3d, b, 0).r + 0.5);
        int slot = (code >> 2) - 1;
        ivec3 shifted = l + ivec3(u_pad);
        int index = (shifted.x * u_square + shifted.y) * (u_block + 2 * u_pad) + shifted.z;
        frag_color = vec4(
            float(index) / 1023.0,
            float(clamp(slot, 0, 1023)) / 1023.0,
            float(c.x % 16) / 15.0,
            1.0
        );
        return;
    }
    if (u_debug == 12) {
        // Layout uniforms as seen by the *fragment* program (M3 diagnostics).
        frag_color = vec4(float(u_square) / 255.0, float(u_pad) / 255.0, float(u_block) / 255.0, 1.0);
        return;
    }
    if (u_debug == 11) {
        // Raw atlas read: probe.x/y carry (value index, slot), for diagnosing the M3 write path.
        vec3 probe = probe_point();
        frag_color = encode_dist(texelFetch(u_atlas3d, ivec3(int(probe.x), 0, int(probe.y)), 0).r);
        return;
    }
    if (u_debug == 10) {
        // Raw cell value of the probe point (no trilinear): isolates the atlas indexing from the
        // interpolation in the parity tool.
        vec3 q = probe_point();
        ivec3 cell = ivec3(floor((q - u_min_corner) / u_res - 0.5));
        frag_color = encode_dist(cell_sdf(cell));
        return;
    }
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
    if (!found && u_assembly == 0 && u_tool_on == 0) {
        frag_color = vec4(0.055, 0.060, 0.075, 1.0);
        return;
    }
    if (u_debug == 7) {
        // Sphere-tracing cost per pixel (plan step B): red = steps / 512, green = hit mask.
        frag_color = vec4(float(steps) / 512.0, 1.0, 0.0, 1.0);
        return;
    }
    if (!found && u_assembly == 0 && u_tool_on == 0) {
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
    // Collision trace: the part of the workpiece the shank or the holder would hit is painted red,
    // on the machined surface itself, where the gouge would be. This is the mark that matters.
    // Collision trace: the part of the workpiece the tool would run into is painted red, on the
    // machined surface itself, where the gouge would be.
    // Only the non-cutting part makes a collision: material inside the *cutter* is what is being
    // machined, not a crash.
    bool clash = u_assembly == 1 && holder_sdf(p) < 0.0;
    if (clash) {
        base = vec3(0.96, 0.13, 0.09);
        light = max(light, 0.75);  // never let the trace sink into shadow
    }
    vec3 color = pow(base * light, vec3(1.0 / 2.2));
    if (u_assembly == 0 && u_tool_on == 0) {
        frag_color = vec4(color, 1.0);
        return;
    }

    // The tool is drawn very light, so the machined surface stays readable through it: this is the
    // view that shows whether the carve really follows the tool shape (a 30 degree V-bit cone that
    // stops at the shank, a ball that leaves its radius, and so on). Only the parts in front of the
    // material are drawn, so a tool inside the stock does not hide the surface it is cutting.
    float t_tool = trace_overlay(ro, rd, max(hit.x, 0.0), t_far);
    if (t_tool > 0.0) {
        vec3 pt = ro + rd * t_tool;
        bool in_front = !found || t_tool <= t;
        bool is_cutter = u_tool_on == 1 && cutter_sdf(pt) <= overlay_sdf(pt) + 1e-4;
        // The cutter is ghosted even where it is buried in the stock: that is the shape to compare
        // with the machined surface. The holder is not: behind the wall it would just wash out the
        // red collision trace, which says the same thing more clearly.
        if (is_cutter || in_front) {
            vec3 gt = overlay_gradient(pt);
            float lt = length(gt);
            vec3 nt = lt > 1e-9 ? gt / lt : -rd;
            float rim = 1.0 - abs(dot(nt, rd));
            // Glass look: almost no fill, a bright rim, so the shape reads over the stock (light
            // blue), over the machined faces (orange) and over the background alike.
            vec3 tint = is_cutter ? vec3(0.85, 0.97, 1.00) : vec3(0.72, 0.82, 0.98);
            float alpha = (in_front ? 0.05 : 0.04) + (0.55 * pow(rim, 2.0)) * (in_front ? 1.0 : 0.8);
            frag_color = vec4(mix(color, tint, alpha), 1.0);
            return;
        }
    }
    frag_color = vec4(color, 1.0);
}
"""


#: Combo entry that plays the whole job instead of a single operation.
JOB_KEY = "__job__"


@dataclass(frozen=True, slots=True)
class _Stage:
    """A block of one operation of a job, ready to dispatch: its cutter, its stamps, its moves."""

    moves: tuple
    tool: RevolvedToolProfile
    primitives: np.ndarray
    operation_index: int = 0

    @property
    def count(self) -> int:
        return int(self.primitives.shape[0])


#: Stamps per upload. The primitive texture has one row per stamp and a driver refuses a texture taller
#: than GL_MAX_TEXTURE_SIZE (16 384 on most GPUs). Beyond that the upload failed *silently* and the
#: operation never carved: only the shortest operation showed in the simulation.
MAX_STAMPS_PER_UPLOAD = 8000


def _job_stages(job, *, chunk_mm: float) -> list[_Stage]:
    """The operations of ``job`` in plan order, each with its own tool and stamps.

    An operation with more stamps than one upload can carry becomes several consecutive stages with the
    same cutter: the stock does not notice, the renderer stops losing the carving.
    """
    stages: list[_Stage] = []
    for operation_index, operation in enumerate(job.operations):
        primitives = segment_array(tuple(operation.moves), chunk_mm=chunk_mm)
        tool = operation.tool.to_profile()
        if len(primitives) <= MAX_STAMPS_PER_UPLOAD:
            stages.append(
                _Stage(
                    moves=tuple(operation.moves),
                    tool=tool,
                    primitives=primitives,
                    operation_index=operation_index,
                )
            )
            continue
        for start in range(0, len(primitives), MAX_STAMPS_PER_UPLOAD):
            stages.append(
                _Stage(
                    moves=tuple(operation.moves) if start == 0 else (),
                    tool=tool,
                    primitives=primitives[start : start + MAX_STAMPS_PER_UPLOAD],
                    operation_index=operation_index,
                )
            )
    return stages


class _DemoCombo(QComboBox):
    """Combo that ignores the wheel: scrolling over the window must not change the machining."""

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 (Qt override)
        event.ignore()


class SdfGpuViewer(QOpenGLWidget):
    """Carve and render the SDF entirely on the GPU."""

    def __init__(
        self,
        grid: SdfGrid | BandedGrid,
        primitives: np.ndarray,
        top_z: float,
        tool: RevolvedToolProfile,
        parent=None,
        *,
        atlas: BrickAtlas | None = None,
        gpu_carve: bool = False,
        brick_capacity: int = 4096,
        brick_block: int = 8,
    ) -> None:
        super().__init__(parent)
        self.setMinimumSize(640, 480)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._camera = OrbitCamera()
        self._grid = grid
        #: When set, the field comes from the brick atlas (already carved by the CPU) instead of the
        #: dense 3D texture: the renderer reads the bricks, the compute carve is not used.
        self._atlas = atlas
        #: M3: the bricks are allocated and carved **on the GPU** (no CPU atlas, no upload). The field
        #: starts as untouched stock and `carve_to` fills it dispatch by dispatch.
        self._gpu_carve = bool(gpu_carve)
        self._brick_capacity = int(brick_capacity)
        self._owned_block = int(brick_block)
        self._brick_textures: dict[str, QOpenGLTexture] = {}
        self._owned_textures: dict[str, QOpenGLTexture] = {}
        self._carve_program: QOpenGLShaderProgram | None = None
        self._clear_program: QOpenGLShaderProgram | None = None
        self._release_program: QOpenGLShaderProgram | None = None
        self._slots_used = 0
        self._atlas_columns = 1
        self._table_columns = 1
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
        self._assembly: tuple[tuple[float, float, float], tuple[float, float, float, float]] | None = None
        self._tracked: HolderProfile | None = None
        self._show_tool = False
        self._pending_scene = False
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
        if self._gpu_carve:
            target = min(int(target), self.total_stamps)
            if self._pending_scene or self._pending_tool or self._pending_reset:
                # No context yet (the panel is built before the widget is shown): keep the furthest
                # request, one paint will honour it. Once ready, `set_tool`/`set_scene` upload inline.
                self._pending_target = max(self._pending_target, max(0, target))
                self.update()
                return
            pending = target - self._applied
            if pending > 0 and self._ready:
                self.makeCurrent()
                self._carve_owned(self._applied, pending)
                self._applied = min(int(target), self.total_stamps)
                self._distance = None
                self._pending_target = 0
                self.update()
                self.doneCurrent()
            return
        if self._atlas is not None:
            # M2: the field arrives already carved from the CPU (`BandedGrid`), so there is nothing to
            # dispatch. The GPU allocator that carves *into* the atlas is milestone M3.
            return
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

            if self._gpu_carve:
                self._carve_program = self._link(_CARVE_BRICK, QOpenGLShader.ShaderTypeBit.Compute)
                self._clear_program = self._link(_CLEAR_BRICK, QOpenGLShader.ShaderTypeBit.Compute)
                self._release_program = self._link(_RELEASE_BRICK, QOpenGLShader.ShaderTypeBit.Compute)
                self._create_owned_textures()
            elif self._atlas is not None:
                self._create_brick_textures()
            else:
                self._create_sdf_texture()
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
        if self._atlas is None and not self._gpu_carve:
            self._init_sdf()
        self._pending_target = 0

    def _create_sdf_texture(self) -> None:
        """(Re)allocate the 3-D texture that holds the field, for the current grid."""
        if self._sdf_texture is not None:
            self._sdf_texture.destroy()
        self._sdf_texture = QOpenGLTexture(QOpenGLTexture.Target.Target3D)
        self._sdf_texture.setFormat(QOpenGLTexture.TextureFormat.R32F)
        self._sdf_texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
        self._sdf_texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
        self._sdf_texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        self._sdf_texture.setSize(self._grid.nx, self._grid.ny, self._grid.nz)
        self._sdf_texture.allocateStorage()

    def _flat_texture(self, name: str, array: np.ndarray) -> int:
        """Upload a float array as a 2D RGBA32F image (four values per texel): returns the columns."""
        flat = np.ascontiguousarray(array, dtype=np.float32).ravel()
        texels = (flat.size + 3) // 4
        columns = min(4096, max(1, texels))
        rows = -(-texels // columns)
        payload = np.zeros(rows * columns * 4, dtype=np.float32)
        payload[: flat.size] = flat
        texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
        texture.setFormat(QOpenGLTexture.TextureFormat.RGBA32F)
        texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
        texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
        texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        texture.setSize(columns, rows)
        texture.allocateStorage()
        texture.setData(
            QOpenGLTexture.PixelFormat.RGBA,
            QOpenGLTexture.PixelType.Float32,
            payload.reshape(rows, columns, 4).tobytes(),  # type: ignore[invalid-argument-type]
        )
        if name in self._brick_textures:
            self._brick_textures[name].destroy()
        self._brick_textures[name] = texture
        return columns

    def _create_brick_textures(self) -> None:
        """Upload the brick atlas and its table (plan `PLAN_SDF_GPU_NARROW_BAND.md`, M2).

        Two 2D images with four values per texel — atlas of padded bricks and per-brick table — plus
        the dimensions the shader needs to index them. Solid and air bricks occupy no texels, so the
        upload is proportional to the machined surface, not to the stock envelope.
        """
        atlas = self._atlas
        if atlas is None:
            raise RuntimeError("brick mode needs an atlas")
        self._release_brick_textures()
        self._atlas_columns = self._flat_texture("atlas", atlas.atlas)
        self._table_columns = self._flat_texture("table", atlas.table())

    def _create_owned_textures(self) -> None:
        """Create the three GPU-owned objects (M3): brick table, atlas, slot counter.

        They are *written by the compute shader*, never uploaded: an `imageStore` pass zeroes the table
        and the counter, so the broken 3D upload path of the binding is not involved.
        """
        grid = self._grid
        block = self._owned_block
        padding = 1
        square = block + 2 * padding
        volume = square * square * (block + 2 * padding)
        lattice = (int(-(-grid.nx // block)), int(-(-grid.ny // block)), int(-(-grid.nz // block)))
        envelope = lattice[0] * lattice[1] * lattice[2]
        if envelope > self._brick_capacity:
            raise ValueError(
                f"this field can allocate up to {envelope} bricks but the budget allows "
                f"{self._brick_capacity}: carve it at a coarser resolution "
                "(`brick_atlas.choose_brick_resolution`) or raise `brick_capacity`"
            )
        self._owned_lattice = lattice
        self._owned_square = square
        self._owned_padding = padding
        self._owned_volume = volume
        self._owned_band = 2.0 * float(grid.resolution_mm)
        self._slots_used = 0

        def make(name: str, size: tuple[int, int, int], internal) -> QOpenGLTexture:
            texture = QOpenGLTexture(QOpenGLTexture.Target.Target3D)
            texture.setFormat(internal)
            texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
            texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
            texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
            texture.setSize(*size)
            texture.allocateStorage()
            self._owned_textures[name] = texture
            return texture

        table = make("table", lattice, QOpenGLTexture.TextureFormat.R32F)
        make("atlas", (volume, 1, self._brick_capacity), QOpenGLTexture.TextureFormat.R32F)
        make("air_bound", lattice, QOpenGLTexture.TextureFormat.R32F)
        make("free", (self._brick_capacity, 1, 1), QOpenGLTexture.TextureFormat.R32U)
        counter = make("counter", (1, 1, 1), QOpenGLTexture.TextureFormat.R32U)
        make("free_count", (1, 1, 1), QOpenGLTexture.TextureFormat.R32U)
        del table
        self._clear_owned(keep_counter=False)
        del counter

    def _clear_owned(self, *, keep_counter: bool) -> None:
        """Zero the brick table (and the slot counter) with a compute pass."""
        program = self._clear_program
        core = self._core
        gl = self._gl
        if program is None or core is None or gl is None:
            raise RuntimeError("clear program is not available")
        table = self._owned_textures["table"]
        counter = self._owned_textures["counter"]
        program.bind()
        location = program.uniformLocation(b"u_dims")
        if location >= 0:
            program.setUniformValue(location, *(float(v) for v in self._owned_lattice))
        self._program_uniform_int(program, "u_zero_counter", 0 if keep_counter else 1)
        self._check_gl("clear: setup")
        core.glBindImageTexture(0, table.textureId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32F)
        core.glBindImageTexture(1, counter.textureId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32UI)
        core.glBindImageTexture(2, self._owned_textures["air_bound"].textureId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32F)
        core.glBindImageTexture(
            3, self._owned_textures["free_count"].textureId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32UI
        )
        self._check_gl("clear: bind images")
        core.glDispatchCompute(
            (self._owned_lattice[0] + 7) // 8,
            (self._owned_lattice[1] + 7) // 8,
            (self._owned_lattice[2] + 3) // 4,
        )
        core.glMemoryBarrier(GL_SHADER_IMAGE_ACCESS_BARRIER_BIT | GL_TEXTURE_FETCH_BARRIER_BIT)
        self._check_gl("clear dispatch")
        for unit in range(4):
            core.glBindImageTexture(unit, 0, 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32F)
        program.release()

    def _release_owned_textures(self) -> None:
        for texture in self._owned_textures.values():
            texture.destroy()
        self._owned_textures.clear()

    def _release_brick_textures(self) -> None:
        for texture in self._brick_textures.values():
            texture.destroy()
        self._brick_textures.clear()

    def _release_gl(self) -> None:
        """Free GPU objects while the context is still current."""
        self.makeCurrent()
        self._release_brick_textures()
        self._release_owned_textures()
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
        """Switch cutter (and its stamp positions) without recreating the window.

        One context switch per cutter change: finish what the previous path still had queued (with the
        *old* stamps, of course), then swap and upload. Deferring either step to the paint loses a carve.
        """
        if self._ready:
            self.makeCurrent()
            self._apply_pending_carve()
            self._tool = tool
            self._tool_radius = float(tool.radius_mm)
            self._primitives = np.ascontiguousarray(primitives, dtype=np.float32)
            self._pending_tool = True
            self._apply_pending_uploads()
            self.doneCurrent()
        else:
            self._tool = tool
            self._tool_radius = float(tool.radius_mm)
            self._primitives = np.ascontiguousarray(primitives, dtype=np.float32)
            self._pending_tool = True
        self._pending_target = 0
        self._applied = 0
        self.update()

    def set_assembly(self, origin: tuple[float, float, float], holder: HolderProfile | None) -> None:
        """Draw the shank and the holder of ``holder`` standing with its tip at ``origin``.

        ``holder=None`` removes the overlay. Used by the collision demo (`tools/sdf_collision_demo.py`)
        and by anyone who wants to see what the C1 check is talking about.
        """
        if holder is None:
            self._assembly = None
        else:
            self._assembly = (
                (float(origin[0]), float(origin[1]), float(origin[2])),
                (
                    holder.shank_diameter_mm * 0.5,
                    holder.flute_length_mm,
                    holder.holder_diameter_mm * 0.5,
                    holder.stickout_mm,
                ),
            )
        self.update()

    def show_tool(self, visible: bool) -> None:
        """Draw the cutter body itself, very light, at the position being machined."""
        self._show_tool = bool(visible)
        self.update()

    def track_assembly(self, holder: HolderProfile | None) -> None:
        """Stand the assembly on the last carved segment, so it follows the machining.

        ``holder=None`` stops the tracking (and clears the overlay). Used by the `collision` demo:
        the shank and the holder walk the path and the workpiece turns red where they would gouge.
        """
        self._tracked = holder
        if holder is None:
            self._assembly = None
        self.update()

    def set_scene(
        self,
        grid: SdfGrid,
        primitives: np.ndarray,
        top_z: float,
        tool: RevolvedToolProfile,
        tracked: HolderProfile | None = None,
    ) -> None:
        """Replace the whole scene (stock, tool, path): used when the demo changes."""
        if self._atlas is not None:
            raise RuntimeError("a pre-packed atlas is a static scene: rebuild it for the new demo instead of switching")
        self._grid = grid
        self._primitives = np.ascontiguousarray(primitives, dtype=np.float32)
        self._top_z = float(top_z)
        self._tool = tool
        self._tool_radius = float(tool.radius_mm)
        self._applied = 0
        self._pending_target = 0
        self._tracked = tracked
        self._assembly = None
        self._pending_scene = True
        if self._ready:
            self.makeCurrent()
            self._apply_pending_uploads()
            self.doneCurrent()
        self.update()

    def _upload_stamps(self) -> None:
        """(Re)create the primitive texture: two RGBA32F texels per swept segment.

        Row i, texel 0 holds the segment ``(x0, y0, x1, y1)``; row i, texel 1 holds ``(tip_z, 0, 0, 0)``.
        """
        count = max(1, self.total_stamps)
        if count > 16384:
            raise RuntimeError(
                f"{count} stamps in one upload: the primitive texture cannot be that tall. Split the "
                "operation (MAX_STAMPS_PER_UPLOAD) instead of carving nothing."
            )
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
        # The tool body is bounded by the shank radius whatever the profile is: a V-bit cone stops
        # where it reaches the shank, it does not keep widening.
        del tip_z
        return float(self._tool.radius_mm)

    def _program_uniform_int(self, program: QOpenGLShaderProgram, name: str, value: int) -> None:
        """Set an `int` uniform: the float setter does not convert, it is silently ignored."""
        location = program.uniformLocation(name.encode("ascii"))
        if location >= 0:
            program.setUniformValue(location, int(value))

    def _program_uniform(self, program: QOpenGLShaderProgram, name: str, *value: float) -> None:
        """Set one uniform on any program (the compute shaders are not `self._render`)."""
        location = program.uniformLocation(name.encode("ascii"))
        if location < 0:
            return
        # Typed setters: the generic `setUniformValue` overload resolves to the *int* form for a Python
        # float and the call fails with GL_INVALID_OPERATION on a float uniform.
        items = [float(item) for item in value]
        if len(items) == 1:
            # Only the scalar setter has a typed form in this binding; the vectors go through the
            # generic one, which picks its float overload from the argument count.
            program.setUniformValue1f(location, items[0])
        else:
            program.setUniformValue(location, *items)

    def _release_owned(self, brick_low: np.ndarray, groups: tuple[int, int, int]) -> None:
        """Second pass over the same bricks (M4): drained bricks go back to the free list."""
        program = self._release_program
        core = self._core
        if program is None or core is None:
            return
        program.bind()
        self._program_uniform(program, "u_brick_origin", *(float(v) for v in brick_low))
        self._program_uniform(program, "u_lattice", *(float(v) for v in self._owned_lattice))
        self._program_uniform(program, "u_band", self._owned_band)
        self._program_uniform_int(program, "u_block", self._owned_block)
        self._program_uniform_int(program, "u_square", self._owned_square)
        self._program_uniform_int(program, "u_pad", self._owned_padding)
        for unit, name, fmt in (
            (0, "table", GL_R32F),
            (1, "atlas", GL_R32F),
            (2, "air_bound", GL_R32F),
            (3, "free", GL_R32UI),
            (4, "free_count", GL_R32UI),
        ):
            core.glBindImageTexture(unit, self._owned_textures[name].textureId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, fmt)
        core.glDispatchCompute(*groups)
        core.glMemoryBarrier(GL_SHADER_IMAGE_ACCESS_BARRIER_BIT | GL_TEXTURE_FETCH_BARRIER_BIT)
        self._check_gl("release dispatch")
        for unit in range(5):
            core.glBindImageTexture(unit, 0, 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32F)
        program.release()

    def _check_gl(self, label: str) -> None:
        """Record the first GL error of a sequence (0 means clean)."""
        gl = self._gl
        if gl is None:
            return
        error = int(gl.glGetError())
        if error and not self._gl_error:
            self._gl_error = f"{label}: GL error {error}"

    def _carve_owned(self, start: int, count: int) -> None:
        """Carve brick by brick on the GPU (M3): allocate, fill from the stock, subtract the sweep.

        Same geometry as the CPU (`carve_cell_box` margins, same profile in GLSL) and the same CSG, so
        the field it builds can be compared point by point with `BandedGrid` (`tools/sdf_brick_gpu.py`).
        """
        program = self._carve_program
        core = self._core
        gl = self._gl
        if program is None or core is None or gl is None:
            raise RuntimeError("the carve program is not available")
        block = self._owned_block
        lattice = self._owned_lattice
        grid = self._grid
        primitives = self._primitives[start : start + count]
        if primitives.shape[0] == 0:
            return
        resolution = float(grid.resolution_mm)
        tip_low = float(primitives[:, 4].min())
        radius = self._footprint_radius(tip_low) + 2.0 * resolution
        origin = np.asarray(grid.min_corner, dtype=np.float64)
        bounds = grid.bounds
        low = np.floor(
            (
                np.array(
                    [
                        float(primitives[:, 0].min()) - radius,
                        float(primitives[:, 1].min()) - radius,
                        tip_low - 4.0 * resolution,
                    ]
                )
                - origin
            )
            / resolution
        ).astype(np.int64)
        high = np.ceil(
            (
                np.array(
                    [
                        float(primitives[:, 2].max()) + radius,
                        float(primitives[:, 3].max()) + radius,
                        bounds.top_z,
                    ]
                )
                - origin
            )
            / resolution
        ).astype(np.int64)
        cell_low = np.maximum(low, 0)
        cell_high = np.minimum(high, np.array([grid.nx, grid.ny, grid.nz]) - 1)
        if np.any(cell_high < cell_low):
            return
        brick_low = cell_low // block
        brick_high = cell_high // block

        program.bind()
        self._check_gl("carve: program bound")
        for name, value in (
            ("u_stamp_offset", int(start)),
            ("u_stamp_count", int(count)),
            ("u_block", int(block)),
            ("u_volume", int(self._owned_volume)),
            ("u_square", int(self._owned_square)),
            ("u_pad", int(self._owned_padding)),
            ("u_kind", {"flat": 0, "ball": 1, "bull": 2, "vbit": 3, "drill": 4}[self._tool.kind]),
        ):
            self._program_uniform_int(program, name, value)
        self._check_gl("carve: int uniforms")
        for name, value in (
            ("u_res", resolution),
            ("u_tool_len", float(self._tool.flute_length_mm or 0.0)),
            ("u_tool_r", float(self._tool.radius_mm)),
        ):
            self._program_uniform(program, name, value)
        self._check_gl("carve: float uniforms")
        half = (
            (self._tool.v_angle_deg or 60.0) * 0.5
            if self._tool.kind == "vbit"
            else ((self._tool.drill_point_angle_deg * 0.5) if self._tool.kind == "drill" else 0.0)
        )
        param_a = (
            float(self._tool.corner_radius_mm) if self._tool.kind == "bull" else float(self._tool.tip_diameter_mm) * 0.5
        )
        param_b = float(np.tan(np.radians(half))) if self._tool.kind in {"vbit", "drill"} else 0.0
        self._program_uniform(program, "u_tool_a", param_a)
        self._program_uniform(program, "u_tool_b", param_b)
        self._program_uniform(program, "u_brick_origin", *(float(v) for v in brick_low))
        self._check_gl("carve: origin")
        self._program_uniform(program, "u_lattice", *(float(v) for v in lattice))
        self._program_uniform(program, "u_grid_dim", float(grid.nx), float(grid.ny), float(grid.nz))
        self._program_uniform(program, "u_min_corner", *(float(v) for v in origin))
        self._program_uniform(program, "u_stock_min", float(bounds.min_x), float(bounds.min_y), float(bounds.bottom_z))
        self._program_uniform(program, "u_stock_max", float(bounds.max_x), float(bounds.max_y), float(bounds.top_z))
        self._check_gl("before carve dispatch")
        core.glBindImageTexture(0, self._owned_textures["table"].textureId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32F)
        self._check_gl("bind table image")
        core.glBindImageTexture(1, self._owned_textures["atlas"].textureId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32F)
        self._check_gl("bind atlas image")
        core.glBindImageTexture(2, self._owned_textures["counter"].textureId(), 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32UI)
        gl.glActiveTexture(GL_TEXTURE0)
        if self._stamp_texture is not None:
            self._stamp_texture.bind(0)
        self._program_uniform_int(program, "u_stamps", 0)
        groups = (
            int(brick_high[0] - brick_low[0]) + 1,
            int(brick_high[1] - brick_low[1]) + 1,
            int(brick_high[2] - brick_low[2]) + 1,
        )
        core.glDispatchCompute(*groups)
        core.glMemoryBarrier(GL_SHADER_IMAGE_ACCESS_BARRIER_BIT | GL_TEXTURE_FETCH_BARRIER_BIT)
        self._check_gl("carve dispatch")
        for unit in range(5):
            # Leave no image binding behind: the fragment shader samples these textures, and a texture
            # that is still bound as a write-only image may not be sampled (`glBindImageTexture`).
            core.glBindImageTexture(unit, 0, 0, GL_TRUE, 0, GL_WRITE_ONLY, GL_R32F)
        program.release()
        self._release_owned(brick_low, groups)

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
        self._uniform_f("u_tool_len", float(tool.flute_length_mm or 0.0))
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

    def _apply_pending_uploads(self) -> None:
        """Create/refresh the GPU resources the next carve needs, without touching the material.

        Called from `paintGL` and from `carve_to`: a carve that arrives while a scene or a tool change
        is still queued must apply that queue first, or it carves the previous path and the queue then
        resets the counter (the operation that used to disappear, or stay half cut).
        """
        if not self._ready:
            return
        if self._pending_tool:
            # New cutter and new stamps, same workpiece: the field keeps what the previous operations
            # removed. Re-initialising the field here is what used to refill the stock on every change.
            self._upload_stamps()
            self._applied = 0
            self._pending_tool = False
        if self._pending_scene:
            if self._gpu_carve:
                self._carve_program = self._link(_CARVE_BRICK, QOpenGLShader.ShaderTypeBit.Compute)
                self._clear_program = self._link(_CLEAR_BRICK, QOpenGLShader.ShaderTypeBit.Compute)
                self._release_program = self._link(_RELEASE_BRICK, QOpenGLShader.ShaderTypeBit.Compute)
                self._create_owned_textures()
            elif self._atlas is not None:
                self._create_brick_textures()
            else:
                self._create_sdf_texture()
            self._upload_stamps()
            self._init_sdf()
            self._applied = 0
            self._pending_scene = False
        if self._pending_reset:
            self._init_sdf()
            self._applied = 0
            self._pending_reset = False

    def _apply_pending_carve(self) -> None:
        """Carve whatever the deferred path queued, in chunks (the CPU/atlas engine)."""
        if not self._ready or self._pending_target <= self._applied:
            return
        remaining = self._pending_target - self._applied
        chunk = 256
        while remaining > 0:
            step = min(chunk, remaining)
            self._carve_range(self._applied, step)
            self._applied += step
            remaining -= step

    def flush_carve(self) -> None:
        """Apply queued uploads and queued carving *now*.

        The panel switches cutter between operations: without a flush the next `set_tool` would discard
        a carving that was still queued, and that operation would be missing from the stock.
        """
        if not self._ready:
            return
        self.makeCurrent()
        try:
            self._apply_pending_uploads()
            self._apply_pending_carve()
        finally:
            self.doneCurrent()
        self.update()

    def paintGL(self) -> None:
        gl = self._gl
        if gl is None:
            return
        self._apply_pending_carve()
        self._apply_pending_uploads()
        gl.glClearColor(0.055, 0.060, 0.075, 1.0)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        gl.glViewport(0, 0, self.width(), self.height())
        gl.glEnable(GL_DEPTH_TEST)
        if (
            not self._ready
            or self._render is None
            or self._vao is None
            or (self._sdf_texture is None and not self._brick_textures and not self._owned_textures)
        ):
            return

        dpr = self.devicePixelRatioF()
        aspect = self.width() / max(self.height(), 1)
        mvp = self._camera.view_projection(aspect)
        inv, _ok = mvp.inverted()
        eye = self._camera.eye()
        b = self._grid.bounds

        gl.glActiveTexture(GL_TEXTURE0)
        gl.glBindTexture(GL_TEXTURE_2D, 0)
        if self._sdf_texture is not None:
            self._sdf_texture.bind(0)
        self._render.bind()
        if self._owned_textures:
            self._bind_owned_textures()
        elif self._brick_textures:
            # After the program is bound: `setUniformValue` writes to the *current* program.
            self._bind_brick_textures()
        self._set_render_i("u_sdf_tex", 0)
        # The narrow-band samplers must not default to unit 0: in the dense path unit 0 holds a *3D*
        # texture, and a sampler2D pointed at it makes the whole draw undefined (the frame comes out
        # empty). They are unused there, but their unit is still part of the program state.
        self._set_render_i("u_atlas", 3)
        self._set_render_i("u_table", 4)
        self._set_render_i("u_atlas3d", 5)
        self._set_render_i("u_table3d", 6)
        self._set_render_i("u_counter3d", 7)
        self._set_render_i("u_free_count3d", 8)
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
        if not self._brick_textures and not self._owned_textures:
            # Only the dense path leaves the brick sampler off (the owned tables set it to 1).
            self._set_render_i("u_brick", 0)
        probe = self._debug_probe or (0.0, 0.0, 0.0)
        self._set_render_f3("u_probe", *probe)
        du, dv = self._debug_probe_grid or ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self._set_render_f3("u_probe_du", *du)
        self._set_render_f3("u_probe_dv", *dv)
        assembly = self._current_assembly()
        origin = assembly[0] if assembly is not None else self._tool_origin()
        radii = assembly[1] if assembly is not None else (0.0, 0.0, 0.0, 0.0)
        self._set_render_i("u_assembly", 1 if assembly is not None else 0)
        self._set_render_i("u_tool_on", 1 if origin is not None else 0)
        self._set_render_f3("u_assembly_origin", *(origin or (0.0, 0.0, 0.0)))
        self._set_render_f4("u_assembly_radii", *radii)
        self._set_render_tool_uniforms()
        self._vao.bind()
        gl.glDrawArrays(GL_TRIANGLES, 0, 6)
        self._vao.release()
        self._render.release()
        self._check_gl("paint: after draw")
        if self._sdf_texture is not None:
            self._sdf_texture.release(0)

    def _tool_origin(self) -> tuple[float, float, float] | None:
        """Where the cutter stands: the tracked/current segment end, when the overlay is on."""
        if not self._show_tool or self._applied <= 0 or self._primitives.shape[0] == 0:
            return None
        segment = self._primitives[min(self._applied, self._primitives.shape[0]) - 1]
        return (float(segment[2]), float(segment[3]), float(segment[4]))

    def _set_render_tool_uniforms(self) -> None:
        """The cutter profile for the overlay, mirrored from `_set_tool_uniforms`."""
        tool = self._tool
        kind = {"flat": 0, "ball": 1, "bull": 2, "vbit": 3, "drill": 4}[tool.kind]
        param_a = float(tool.corner_radius_mm) if tool.kind == "bull" else float(tool.tip_diameter_mm) * 0.5
        if tool.kind in {"vbit", "drill"}:
            half = (tool.v_angle_deg or 60.0) * 0.5 if tool.kind == "vbit" else tool.drill_point_angle_deg * 0.5
            param_b = float(np.tan(np.radians(half)))
        else:
            param_b = 0.0
        self._set_render_i("u_kind", kind)
        self._set_render_f("u_tool_r", float(tool.radius_mm))
        self._set_render_f("u_tool_a", param_a)
        self._set_render_f("u_tool_b", param_b)
        self._set_render_f("u_tool_len", float(tool.flute_length_mm or 0.0))

    def _current_assembly(self) -> tuple[tuple[float, float, float], tuple[float, float, float, float]] | None:
        """Assembly to draw: the fixed one, or the tracked one on the last carved segment."""
        if self._tracked is not None and self._applied > 0:
            segment = self._primitives[min(self._applied, self._primitives.shape[0]) - 1]
            holder = self._tracked
            return (
                (float(segment[2]), float(segment[3]), float(segment[4])),
                (
                    holder.shank_diameter_mm * 0.5,
                    holder.flute_length_mm,
                    holder.holder_diameter_mm * 0.5,
                    holder.stickout_mm,
                ),
            )
        return self._assembly

    def _bind_owned_textures(self) -> None:
        """Bind the GPU-owned tables (M3) and publish their layout to the fragment shader."""
        if self._gl is None:
            return
        # Order matches the uniforms below: atlas on 5, table on 6, the two counters on 7 and 8.
        for index, name in enumerate(("atlas", "table", "counter", "free_count")):
            self._gl.glActiveTexture(GL_TEXTURE0 + 5 + index)
            self._owned_textures[name].bind(5 + index)
            self._gl.glActiveTexture(GL_TEXTURE0)
        # Both flags: `u_brick` selects the brick sampler in `cell_sdf`, `u_owned` which tables to use.
        self._set_render_i("u_brick", 1)
        self._set_render_i("u_owned", 1)
        self._set_render_i("u_block", self._owned_block)
        self._set_render_i("u_square", self._owned_square)
        self._set_render_i("u_pad", self._owned_padding)
        self._set_render_i("u_atlas_volume", self._owned_volume)
        self._check_gl("paint: owned samplers bound")
        self._set_render_f3("u_lattice", *(float(v) for v in self._owned_lattice))
        self._set_render_f("u_band", self._owned_band)

    def _bind_brick_textures(self) -> None:
        """Bind the atlas and its tables and publish their layout to the shader."""
        atlas = self._atlas
        if self._gl is None or atlas is None:
            return
        self._set_render_i("u_brick", 1)
        for index, name in enumerate(("atlas", "table")):
            self._gl.glActiveTexture(GL_TEXTURE0 + 3 + index)
            self._brick_textures[name].bind(3 + index)
            self._gl.glActiveTexture(GL_TEXTURE0)
        self._set_render_i("u_atlas", 3)
        self._set_render_i("u_table", 4)
        self._set_render_i("u_atlas3d", 5)
        self._set_render_i("u_table3d", 6)
        self._set_render_i("u_counter3d", 7)
        self._set_render_i("u_free_count3d", 8)
        self._set_render_i("u_atlas_cols", self._atlas_columns)
        self._set_render_i("u_table_cols", self._table_columns)
        self._set_render_f3("u_lattice", *(float(v) for v in atlas.lattice))
        self._set_render_i("u_atlas_volume", atlas.volume)
        self._set_render_i("u_block", atlas.block)
        self._set_render_i("u_square", atlas.square)
        self._set_render_i("u_pad", atlas.padding)
        self._set_render_i("u_cols", atlas.bricks_per_row)
        self._set_render_f("u_band", atlas.band_mm)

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

    def _set_render_f4(self, name: str, x: float, y: float, z: float, w: float) -> None:
        if self._render is not None:
            loc = self._render.uniformLocation(name.encode("ascii"))
            if loc >= 0:
                self._render.setUniformValue(loc, float(x), float(y), float(z), float(w))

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


class SdfGpuPanel(QWidget):
    """The GPU SDF viewer with its controls: the simulation panel of the product.

    Same engine and same defaults as the `antcam-sdf-gpu` demo — compute-shader carving, per-pixel
    sphere tracing, the translucent cutter and the holder collision trace — packaged as a widget so the
    product's Simulation tab *is* that engine instead of a second, mesh-based one.
    """

    def __init__(
        self,
        *,
        stock: StockBounds,
        tool: RevolvedToolProfile,
        resolution_mm: float,
        steps: int = 200,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._scene_data: DemoScene | None = None
        self._job = None
        # Reused across the operations of the same job, and the verification of each operation (a full
        # heightfield run) remembered per job: switching operation must cost a paint, not a simulation.
        self._sdf_grid: SdfGrid | None = None
        self._job_key = ""
        # Whole-job playback: the operations in order, and how far into them the slider is.
        self._stages: list[_Stage] = []
        self._stages_stock = None
        self._position = 0
        self._current_stage = -1
        self._stage_start = 0
        # What is on stage: every operation of the job, or the blocks of the selected one.
        self._view_stages: list[_Stage] = []
        self._verdicts: dict[tuple[str, int], str] = {}
        self._Title = ""
        self._resolution = float(resolution_mm)
        self._steps = steps
        self._total = 0
        self._per_step = 1

        self._viewer = SdfGpuViewer(
            SdfGrid(stock, resolution_mm),
            np.zeros((0, 5), dtype=np.float32),
            stock.top_z,
            tool,
            self,
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        toolbar = QToolBar("Machining", self)
        toolbar.setMovable(False)
        self._play_action = QAction("Play", self)
        self._play_action.triggered.connect(self.play)
        reset = QAction("Reset", self)
        reset.triggered.connect(self.reset)
        self._tool_action = QAction("Utensile", self)
        self._tool_action.setCheckable(True)
        self._tool_action.setToolTip("Mostra il corpo utensile in trasparenza")
        self._tool_action.toggled.connect(self._viewer.show_tool)
        # No demo picker: the panel shows a planned job. Demos belong to the `antcam-sdf-gpu` dev tool,
        # which loads them through `set_demo`/`load_scene` without any UI for choosing them.
        self._operation_combo = _DemoCombo(self)
        self._operation_combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._operation_combo.currentIndexChanged.connect(self._on_operation_changed)
        self._operation_combo.hide()
        self._job = None
        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.valueChanged.connect(self._on_slider)
        toolbar.addAction(self._play_action)
        toolbar.addAction(reset)
        toolbar.addAction(self._tool_action)
        toolbar.addWidget(self._slider)
        layout.addWidget(toolbar)
        # The entity selector is the panel's own row, not a toolbar widget: it must be obvious that the
        # stock can be looked at operation by operation without losing what the previous ones cut.
        selector = QHBoxLayout()
        selector.setContentsMargins(8, 2, 8, 2)
        selector.addWidget(QLabel("Entità:", self))
        selector.addWidget(self._operation_combo, 1)
        layout.addLayout(selector)
        self._operation_combo.setMinimumWidth(280)
        layout.addWidget(self._viewer, 1)
        self._status = QLabel(self)
        layout.addWidget(self._status)

        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------------ construction helpers

    @classmethod
    def from_demo(
        cls,
        key: str = "pocket",
        *,
        resolution_mm: float = 0.1,
        step_mm: float = 1.0,
        bricks: bool = False,
        brick_budget_mb: float = 384.0,
        steps: int = 200,
        parent=None,
    ) -> SdfGpuPanel:
        """Panel on the scene of ``key``, on the dense engine or the narrow band (``bricks``).

        This is the same decision `antcam-sdf-gpu` makes in `main`, in one place: the product tab and
        the demo cannot diverge on which engine or resolution they show.
        """
        scene = scene_for_demo(key, base_resolution_mm=max(resolution_mm, 0.05))
        if bricks:
            from antcam_rc4.simulation.brick_atlas import choose_brick_resolution

            capacity = max(64, int(brick_budget_mb * 1e6 / (4 * 10 * 10 * 10)))
            chosen, needed = choose_brick_resolution(
                scene.stock, scene.resolution_mm or resolution_mm, capacity=capacity
            )
            print(
                f"bricks: {chosen:g} mm, up to {needed} bricks "
                f"({needed * 1000 * 4 / 1e6:.0f} MB of atlas, budget {brick_budget_mb:.0f} MB)"
            )
        del step_mm
        panel = cls(
            stock=scene.stock,
            tool=scene.tool,
            resolution_mm=scene.resolution_mm or resolution_mm,
            steps=steps,
            parent=parent,
        )
        panel.set_demo(key)
        return panel

    @classmethod
    def from_job(cls, job, *, resolution_mm: float = 0.25, parent=None) -> SdfGpuPanel:
        """Panel on a planned `Job` (planner v0): the path the product generated, ready to simulate."""
        first = job.operations[0]
        panel = cls(
            stock=job.stock,
            tool=first.tool.to_profile(),
            resolution_mm=resolution_mm,
            parent=parent,
        )
        panel.load_job(job, -1)
        return panel

    # ------------------------------------------------------------------ scene

    def load_scene(
        self,
        *,
        stock,
        moves,
        tool,
        title: str,
        holder=None,
        resolution_mm: float | None = None,
        primitives: np.ndarray | None = None,
    ) -> None:
        """Play an arbitrary scene: the stock, the path and the tool, already decided by the caller.

        Both a demo and a planned `Job` come through here, so the engine cannot behave differently for
        one or the other.
        """

        self.pause()
        self._resolution = float(resolution_mm or self._resolution)
        if primitives is None:
            primitives = segment_array(tuple(moves), chunk_mm=1.0)
        # The grid depends only on the stock and the resolution: switching operation in the same job must
        # not allocate (and upload) the whole field again.
        grid = self._sdf_grid
        if grid is None or grid.bounds != stock or grid.resolution_mm != self._resolution:
            grid = self._sdf_grid = SdfGrid(stock, self._resolution)
        self._total = int(primitives.shape[0])
        self._per_step = max(1, self._total // max(1, self._steps))
        self._slider.blockSignals(True)
        self._slider.setRange(0, self._total)
        self._slider.setValue(0)
        self._slider.blockSignals(False)
        self._viewer.set_scene(grid, primitives, stock.top_z, tool, tracked=holder)
        self._viewer.set_tool(tool, primitives)
        self._viewer.track_assembly(holder)
        if holder is None:
            self._viewer.set_assembly((0.0, 0.0, 0.0), None)
        self._Title = title
        self._update_status(0)

    def set_demo(self, key: str) -> None:
        """Load ``key``'s demo scene: stock, tool, path and the holder to track (if any)."""
        from antcam_rc4.simulation.demo import scene_for_demo

        scene = scene_for_demo(key, base_resolution_mm=self._resolution)
        self._scene_data = scene
        self._job = None
        self._operation_combo.hide()
        self.load_scene(
            stock=scene.stock,
            moves=scene.moves,
            tool=scene.tool,
            title=scene.title,
            holder=scene.holder,
            resolution_mm=scene.resolution_mm,
        )

    # ------------------------------------------------------------------ planned jobs

    def load_job(self, job, index: int = -1) -> None:
        """Play a planned `Job`: ``index=-1`` is the whole job in plan order, ``index>=0`` one operation.

        The engine carves with one tool per dispatch and an operation *is* one tool, so the whole job is a
        sequence of dispatches that keep the field: that is the default, because a single operation only
        shows what that operation removes, not what the stock ends up like.
        """
        if not job.operations:
            raise ValueError("the job has no operations to simulate")
        self.pause()
        self._job = job
        self._job_key = job.fingerprint
        self._verdicts = {key: value for key, value in self._verdicts.items() if key[0] == self._job_key}
        blocked = self._operation_combo.blockSignals(True)
        self._operation_combo.clear()
        total = sum(len(operation.moves) for operation in job.operations)
        self._operation_combo.addItem(f"Tutto il job · {len(job.operations)} operazioni · {total} mosse", JOB_KEY)
        for position, operation in enumerate(job.operations):
            self._operation_combo.addItem(
                f"{position + 1}. {operation.kind.value} Ø{operation.tool.diameter_mm:g} mm "
                f"({len(operation.moves)} mosse)",
                position,
            )
        # Default: the whole job. One operation is a *view*, and looking at one path is not the same as
        # verifying the part: the other operations' stock stays where it was.
        self._operation_combo.setCurrentIndex(0 if index < 0 else min(index + 1, len(job.operations)))
        self._operation_combo.blockSignals(blocked)
        self._operation_combo.show()
        self._stages = _job_stages(job, chunk_mm=1.0)
        self._stages_stock = job.stock
        self._current_stage = -1
        self._position = 0
        self._load_operation(self._operation_combo.currentData())

    def _load_operation(self, index) -> None:
        job = self._job
        if job is None or not job.operations:
            return
        if index == JOB_KEY or index is None:
            self._load_whole_job()
            return
        position = max(0, min(int(index), len(job.operations) - 1))
        operation = job.operations[position]
        tool = operation.tool.to_profile()
        # The stock is the result of the operations before this one: replay them instead of resetting.
        # Material removed by operation 1 must still be gone when operation 3 is on stage.
        if self._stages:
            blocks = [stage for stage in self._stages if stage.operation_index == position]
            if not blocks:  # pragma: no cover - every operation has at least one block
                return
            self._replay_prefix(position)
            self._view_stages = blocks
            self._viewer.set_tool(tool, blocks[0].primitives)
            self._total = sum(block.count for block in blocks)
            self._position = 0
            self._stage_start = 0
            self._current_stage = 0
            self._slider.blockSignals(True)
            self._slider.setRange(0, self._total)
            self._slider.setValue(0)
            self._slider.blockSignals(False)
        else:
            self.load_scene(
                stock=job.stock,
                moves=operation.moves,
                tool=tool,
                title=f"{job.part} — {operation.kind.value} Ø{operation.tool.diameter_mm:g} mm",
            )
        # Verified numbers straight from the plan: the same moves the panel is about to carve. Simulated
        # once per operation and job: a second visit to the same operation is a lookup, not a run.
        stock_note = f" · stock con operazioni 1-{position} applicate" if position > 0 else ""
        cached = self._verdicts.get((self._job_key, position))
        if cached is not None:
            self._status.setText(cached + stock_note)
            return
        from antcam_rc4.simulation import simulate
        from antcam_rc4.simulation.backends.heightfield import HeightfieldBackend, HeightfieldSettings

        backend = HeightfieldBackend(job.stock, HeightfieldSettings(resolution_mm=1.0))
        outcome = simulate(backend, operation.moves, tool)
        verdict = (
            f"{operation.kind.value} · Ø{operation.tool.diameter_mm:g} mm · {len(operation.moves)} mosse · "
            f"simulato: {outcome.removal.removed_volume_mm3:.0f} mm³ rimossi, "
            f"{len(outcome.collisions)} collisioni"
        )
        self._verdicts[(self._job_key, position)] = verdict
        self._status.setText(verdict + stock_note)

    def _replay_prefix(self, stage_index: int) -> None:
        """Reset to the stock and cut every operation *before* ``stage_index``, each with its tool.

        Choosing a simulation entity must not undo the machining: the stock you look at is what the
        previous operations left behind.
        """
        job = self._job
        if job is None or not self._stages:
            return
        first = self._stages[0]
        # The stamps of the first block, not re-derived from its moves: the operation may be far too long
        # for one upload, and `segment_array` would rebuild the whole thing.
        self.load_scene(
            stock=self._stages_stock,
            moves=first.moves,
            tool=first.tool,
            title=f"{job.part} — {job.operations[0].kind.value} Ø{job.operations[0].tool.diameter_mm:g} mm",
            primitives=first.primitives,
        )
        if stage_index <= 0:
            self._current_stage = -1
            return
        # Everything before the selected operation is already machined, block by block: an operation may be
        # split because one upload cannot carry all its stamps. `set_tool` uploads inline, so each block can
        # be carved straight away: no paint round-trip.
        self._viewer.carve_to(first.count)
        for stage in self._stages[1:]:
            if stage.operation_index >= stage_index:
                break
            self._viewer.set_tool(stage.tool, stage.primitives)
            self._viewer.carve_to(stage.count)
        self._current_stage = -1
        self._position = 0

    def _load_whole_job(self) -> None:
        """Simulate every operation in order on the same stock, each with its own tool.

        One tool per dispatch is what the engine needs, so switching operation swaps the cutter and its
        stamps *without* resetting the field: the stock keeps what the previous operations removed.
        """
        job = self._job
        if job is None or not self._stages:
            return
        first = self._stages[0]
        self.load_scene(
            stock=self._stages_stock,
            moves=first.moves,
            tool=first.tool,
            title=f"{job.part} — job completo ({len(self._stages)} operazioni)",
            primitives=first.primitives,
        )
        self._position = 0
        self._current_stage = 0
        self._stage_start = 0
        self._view_stages = list(self._stages)
        self._total = sum(stage.count for stage in self._view_stages)
        self._per_step = max(1, self._total // max(1, self._steps))
        self._slider.blockSignals(True)
        self._slider.setRange(0, self._total)
        self._slider.setValue(0)
        self._slider.blockSignals(False)
        self._status.setText(self._job_verdict())

    def _carve_job_to(self, position: int) -> None:
        """Carve the job forward to ``position`` global stamps, one operation at a time.

        The walk is *incremental*: every call carves only the stamps between the current position and the
        target. Re-walking from the first operation (and re-uploading its stamps, which resets the
        counter) made every frame after the first operation cost a full replay of the job.
        """
        target = max(0, min(int(position), self._total))
        if target < self._position:
            # Material cannot grow back: seeking backwards means replaying from the untouched stock.
            self.pause()
            self._load_whole_job()
        while self._position < target:
            stage = self._view_stages[self._current_stage]
            local = self._position - self._stage_start
            if local >= stage.count:
                if not self._advance_stage():
                    self._position = target
                    return
                continue
            step = min(stage.count - local, target - self._position)
            self._viewer.carve_to(local + step)
            self._position += step

    def _advance_stage(self) -> bool:
        """Switch to the next block on stage; ``False`` when there is none left."""
        if self._current_stage + 1 >= len(self._view_stages):
            return False
        self._stage_start += self._view_stages[self._current_stage].count
        self._current_stage += 1
        stage = self._view_stages[self._current_stage]
        self._viewer.set_tool(stage.tool, stage.primitives)
        return True

    def _job_verdict(self) -> str:
        """The whole job verified on one stock: the numbers a single operation cannot give."""
        key = (self._job_key, -1)
        cached = self._verdicts.get(key)
        if cached is not None:
            return cached
        job = self._job
        if job is None:
            return ""
        verdict = f"job {job.part} · {len(self._stages)} operazioni"
        from antcam_rc4.simulation.job_runner import run_sequence

        outcomes = run_sequence(
            self._stages_stock,
            [(stage.moves, stage.tool) for stage in self._stages],
            resolution_mm=1.0,
        )
        removed = sum(outcome.removed_mm3 for outcome in outcomes)
        collisions = sum(len(outcome.collisions) for outcome in outcomes)
        verdict += f" · simulato: {removed:.0f} mm³ rimossi, {collisions} collisioni"
        if collisions:
            verdict += " (vedi le operazioni)"
        self._verdicts[key] = verdict
        return verdict

    def _on_operation_changed(self, index: int) -> None:
        if self._job is not None:
            self.pause()
            self._load_operation(self._operation_combo.currentData())

    @property
    def job(self):
        return self._job

    @property
    def operation_combo(self) -> QComboBox:
        return self._operation_combo

    @property
    def viewer(self) -> SdfGpuViewer:
        return self._viewer

    @property
    def tool_action(self) -> QAction:
        return self._tool_action

    @property
    def title(self) -> str:
        return self._Title

    @property
    def status_text(self) -> str:
        return self._status.text()

    # ------------------------------------------------------------------ playback

    def _is_whole_job(self) -> bool:
        return self._job is not None and self._operation_combo.currentData() == JOB_KEY

    def _engine_label(self) -> str:
        """Which engine is actually carving: the GPU compute path or the CPU fallback."""
        if self._viewer._gpu_carve:  # noqa: SLF001 - the label is about this engine
            return "GPU"
        return "CPU (fallback)"

    def _update_status(self, applied: int) -> None:
        if self._is_whole_job() and self._job is not None and self._view_stages:
            stage = self._view_stages[max(0, min(self._current_stage, len(self._view_stages) - 1))]
            operation = self._job.operations[stage.operation_index]
            name = f" · {operation.kind.value} Ø{operation.tool.diameter_mm:g} mm"
            self._status.setText(
                f"job {self._job.part}{name} · stamps {applied}/{self._total} · motore {self._engine_label()}"
            )
            return
        if self._job is not None:
            position = self._operation_combo.currentData()
            prefix = ""
            if isinstance(position, int) and position > 0:
                prefix = f" · stock con operazioni 1-{position} applicate"
            self._status.setText(f"job {self._job.part}{prefix} · stamps {applied}/{self._total}")
            return
        scene = self._scene_data
        if scene is None:
            self._status.setText(f"stamps {applied}/{self._total}")
            return
        self._status.setText(f"stamps {applied}/{self._total} · {scene.tool.kind} Ø{scene.tool.diameter_mm:g} mm")

    def _on_slider(self, value: int) -> None:
        if self._is_whole_job():
            self._carve_job_to(value)
        else:
            self._viewer.carve_to(value)
        self._update_status(value)

    def play(self) -> None:
        if self._viewer.applied_stamps >= self._total:
            if self._is_whole_job():
                self._load_whole_job()
            else:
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
        if self._is_whole_job():
            self._load_whole_job()
            return
        self._viewer.carve_to(0)
        self._update_status(0)

    def _tick(self) -> None:
        applied = self._position if self._is_whole_job() else self._viewer.applied_stamps
        if applied >= self._total:
            self.pause()
            return
        target = min(self._total, applied + self._per_step)
        if self._is_whole_job():
            self._carve_job_to(target)
        else:
            self._viewer.carve_to(target)
        self._slider.blockSignals(True)
        self._slider.setValue(target)
        self._slider.blockSignals(False)
        self._update_status(target)


class SdfGpuWindow(QMainWindow):
    """Standalone window around `SdfGpuPanel` (`antcam-sdf-gpu`)."""

    def __init__(self, panel: SdfGpuPanel, parent=None) -> None:
        super().__init__(parent)
        self._panel = panel
        self.setCentralWidget(panel)
        self.setWindowTitle(panel.title)
        self.resize(1180, 760)

    @property
    def panel(self) -> SdfGpuPanel:
        return self._panel

    @property
    def _viewer(self) -> SdfGpuViewer:
        return self._panel.viewer

    @property
    def _tool_action(self) -> QAction:
        return self._panel.tool_action

    def select_demo(self, key: str) -> None:
        """Load a demo scene (dev tool): there is no picker in the panel any more."""
        self._panel.set_demo(key)
        self.setWindowTitle(self._panel.title)


def main(argv: list[str] | None = None) -> int:
    import argparse

    from antcam_rc4.simulation.demo import collision_demo_check

    parser = argparse.ArgumentParser(description="AntCAM GPU SDF view")
    parser.add_argument("--demo", choices=[job.key for job in demo_jobs()] + [collision_demo().key], default="pocket")
    parser.add_argument("--resolution", type=float, default=0.1)
    parser.add_argument("--step", type=float, default=1.0, help="segment length along the path (mm)")
    parser.add_argument("--tool", action="store_true", help="start with the cutter drawn, translucent")
    parser.add_argument(
        "--bricks",
        action="store_true",
        help="narrow-band bricks carved on the GPU instead of the dense field (plan M1-M4)",
    )
    parser.add_argument(
        "--brick-budget-mb",
        type=float,
        default=384.0,
        help="GPU memory the brick atlas may use; the resolution is coarsened to fit (M5)",
    )
    args = parser.parse_args(argv)

    fmt = QSurfaceFormat()
    fmt.setVersion(4, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)

    collision = collision_demo()
    if args.demo == collision.key:
        check = collision_demo_check(collision)
        print(f"{collision.name}: {len(check.collisions)} movimenti in collisione su {len(collision.moves)}")
        if check.worst is not None:
            print(f"  {check.worst.to_issue().message} (move {check.worst.move_index})")

    app = QApplication.instance() or QApplication(sys.argv)
    panel = SdfGpuPanel.from_demo(
        args.demo,
        resolution_mm=max(args.resolution, collision.resolution_mm) if args.demo == collision.key else args.resolution,
        step_mm=args.step,
        bricks=args.bricks,
        brick_budget_mb=args.brick_budget_mb,
    )
    if args.tool:
        panel.tool_action.setChecked(True)
    window = SdfGpuWindow(panel)
    # Two-monitor desks: the window manager may put it on any output (and a game can cover it
    # there). Open on the primary screen, where the user is looking. Only X11 honours `move()`:
    # under Wayland the compositor places the window itself.
    screen = QGuiApplication.primaryScreen()
    if screen is not None:
        area = screen.availableGeometry()
        window.move(area.center() - window.rect().center())
    window.show()
    window.raise_()
    window.activateWindow()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
