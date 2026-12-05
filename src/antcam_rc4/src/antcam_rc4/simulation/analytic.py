"""Analytic 2.5D material surface (no grid).

The stock surface after a set of constant-Z straight cuts is evaluated **per point**, by computing
the distance to each move's swept segment and applying the tool's analytic bottom profile. This is
the representation used by image-space / per-pixel CAM viewers: smooth curved edges at any
resolution, no stair-stepping, and it maps directly to a GPU fragment shader.

The 2.5D per-pixel viewer that used it (`antcam-gpu-view`) has been removed — the 3-D SDF engine
replaced it — so what is left is the vectorized CPU reference, :func:`surface_z`, kept because it is the
exact statement of what "2.5D analytic surface" means and it is what a fragment shader would evaluate.
"""

from __future__ import annotations

import numpy as np

from antcam_rc4.simulation.contracts import Move
from antcam_rc4.simulation.profiles import RevolvedToolProfile

__all__ = ["pack_moves", "surface_z"]

# Tool kind ids shared with the GLSL shader.
KIND_FLAT = 0
KIND_BALL = 1
KIND_BULL = 2
KIND_VBIT = 3
KIND_DRILL = 4


def _kind_id(kind: str) -> int:
    return {"flat": KIND_FLAT, "ball": KIND_BALL, "bull": KIND_BULL, "vbit": KIND_VBIT, "drill": KIND_DRILL}[kind]


def pack_moves(
    moves: tuple[Move, ...] | list[Move],
    tool: RevolvedToolProfile,
) -> np.ndarray:
    """Pack the cut moves into a (N, 3, 4) float32 array (3 RGBA texels per move).

    Per move: ``[x0, y0, x1, y1]``, ``[tip_z, radius, kind, param1]``, ``[param2, 0, 0, 0]``.
    ``param1``/``param2`` depend on the tool kind (flat radius, corner radius, v/drill angles).
    """
    cutting = [move for move in moves if move.is_cutting and move.length_mm > 1e-12]
    radius = float(tool.radius_mm)
    kind = _kind_id(tool.kind)
    param1 = param2 = 0.0
    if tool.kind == "bull":
        param1 = float(radius - tool.corner_radius_mm)  # flat radius
        param2 = float(tool.corner_radius_mm)
    elif tool.kind == "vbit":
        param1 = float(tool.tip_diameter_mm * 0.5)
        param2 = float(np.tan(np.radians((tool.v_angle_deg or 60.0) * 0.5)))
    elif tool.kind == "drill":
        param2 = float(np.tan(np.radians(tool.drill_point_angle_deg * 0.5)))

    rows = np.zeros((len(cutting), 3, 4), dtype=np.float32)
    for index, move in enumerate(cutting):
        rows[index, 0] = (move.start[0], move.start[1], move.end[0], move.end[1])
        rows[index, 1] = (move.start[2], radius, kind, param1)
        rows[index, 2] = (param2, 0.0, 0.0, 0.0)
    return rows


def _distance_to_segment(px: np.ndarray, py: np.ndarray, move: Move) -> np.ndarray:
    ax, ay = move.start[0], move.start[1]
    bx, by = move.end[0], move.end[1]
    abx, aby = bx - ax, by - ay
    denominator = abx * abx + aby * aby
    if denominator <= 1e-18:
        return np.hypot(px - ax, py - ay)
    t = np.clip(((px - ax) * abx + (py - ay) * aby) / denominator, 0.0, 1.0)
    return np.hypot(px - (ax + t * abx), py - (ay + t * aby))


def surface_z(
    px: np.ndarray,
    py: np.ndarray,
    moves: tuple[Move, ...] | list[Move],
    tool: RevolvedToolProfile,
    *,
    top_z: float,
) -> np.ndarray:
    """Minimum material surface z at each (px, py) after the cut moves (vectorized CPU reference)."""
    z = np.full(np.broadcast(px, py).shape, top_z, dtype=np.float64)
    for move in moves:
        if not move.is_cutting or move.length_mm <= 1e-12:
            continue
        distance = _distance_to_segment(np.asarray(px, dtype=np.float64), np.asarray(py, dtype=np.float64), move)
        tip_z = float(move.start[2])
        bottom = tool.bottom_z(tip_z, distance, np.zeros_like(distance))
        finite = np.isfinite(bottom)
        z = np.where(finite & (bottom < z), bottom, z)
    return z
