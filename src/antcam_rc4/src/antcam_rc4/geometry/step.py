"""STEP import through the in-tree geometric kernel (``antcam_solidcraft``).

This is the only module of the application that talks to the kernel binding for import:
it turns a STEP file into a :class:`PartModel` holding, per body, the opaque B-rep handle
(the geometric truth) and a display mesh derived from it, with ``tri_face`` mapping every
triangle to its B-rep face. No Qt dependency: safe to call from a worker thread.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from antcam_solidcraft import StepDocumentReader

if TYPE_CHECKING:
    from antcam_solidcraft import BodyPy

__all__ = [
    "DEFAULT_ANGLE_DEG",
    "DEFAULT_TOLERANCE_MM",
    "PartBody",
    "PartModel",
    "STEP_SUFFIXES",
    "ProgressCallback",
    "StepImportError",
    "flat_triangle_data",
    "load_step",
]

STEP_SUFFIXES = frozenset({".step", ".stp"})
DEFAULT_TOLERANCE_MM = 0.05
DEFAULT_ANGLE_DEG = 2.0

ProgressCallback = Callable[[str, int, int], None]
"""``(stage, done, total)``; stages are ``"read"`` and ``"mesh"``."""

Vec3 = tuple[float, float, float]


class StepImportError(RuntimeError):
    """A STEP file could not be read, tessellated or interpreted."""


@dataclass(frozen=True, slots=True, eq=False)
class PartBody:
    """One B-rep body with its display mesh.

    ``positions``/``triangles`` are an indexed mesh; ``tri_face[i]`` is the B-rep face index of
    triangle ``i`` (the same indices used by ``brep.topology()`` and by the feature recognizer).
    ``edges`` are the B-rep edge polylines, indexed like ``brep.edges()``.
    """

    index: int
    name: str
    brep: BodyPy
    positions: np.ndarray  # (N, 3) float64
    triangles: np.ndarray  # (M, 3) int64
    tri_face: np.ndarray  # (M,) int64
    edges: tuple[np.ndarray, ...]  # (K_i, 3) float64 polylines
    face_count: int
    edge_count: int
    closed: bool
    bbox_min: Vec3
    bbox_max: Vec3
    color: tuple[float, float, float] | None = None

    @property
    def vertex_count(self) -> int:
        return int(self.positions.shape[0])

    @property
    def triangle_count(self) -> int:
        return int(self.triangles.shape[0])


@dataclass(frozen=True, slots=True, eq=False)
class PartModel:
    """Everything imported from one STEP file."""

    path: Path
    bodies: tuple[PartBody, ...]
    bbox_min: Vec3
    bbox_max: Vec3
    warnings: tuple[str, ...]
    tolerance_mm: float
    angle_deg: float
    read_seconds: float
    mesh_seconds: float
    schema: str = ""
    system: str = ""

    @property
    def import_seconds(self) -> float:
        return self.read_seconds + self.mesh_seconds

    @property
    def triangle_count(self) -> int:
        return sum(body.triangle_count for body in self.bodies)

    @property
    def vertex_count(self) -> int:
        return sum(body.vertex_count for body in self.bodies)

    @property
    def face_count(self) -> int:
        return sum(body.face_count for body in self.bodies)

    @property
    def edge_count(self) -> int:
        return sum(body.edge_count for body in self.bodies)

    @property
    def size_mm(self) -> Vec3:
        return (
            self.bbox_max[0] - self.bbox_min[0],
            self.bbox_max[1] - self.bbox_min[1],
            self.bbox_max[2] - self.bbox_min[2],
        )

    @property
    def diagonal_mm(self) -> float:
        sx, sy, sz = self.size_mm
        return math.sqrt(sx * sx + sy * sy + sz * sz)


def load_step(
    path: str | Path,
    *,
    tolerance_mm: float = DEFAULT_TOLERANCE_MM,
    angle_deg: float = DEFAULT_ANGLE_DEG,
    progress: ProgressCallback | None = None,
) -> PartModel:
    """Read a STEP file and tessellate every body.

    Args:
        path: ``.step``/``.stp`` file.
        tolerance_mm: chordal tolerance of the display mesh.
        angle_deg: angular tolerance of the display mesh.
        progress: optional ``(stage, done, total)`` callback, called from the calling thread.

    Raises:
        StepImportError: unsupported extension, missing file, unreadable STEP or no geometry.
        ValueError: invalid tessellation tolerances.
    """
    file_path = Path(path)
    if file_path.suffix.lower() not in STEP_SUFFIXES:
        raise StepImportError(f"unsupported STEP extension: {file_path.suffix or '(none)'}")
    if not file_path.is_file():
        raise StepImportError(f"STEP file not found: {file_path}")
    if not tolerance_mm > 0.0:
        raise ValueError("tolerance_mm must be positive")
    if not 0.0 < angle_deg < 180.0:
        raise ValueError("angle_deg must be in (0, 180)")

    started = time.perf_counter()
    try:
        reader = StepDocumentReader.from_path(str(file_path))
        while reader.step():
            if progress is not None:
                done, total = reader.progress()
                progress("read", done, total)
        document = reader.finish()
    except Exception as exc:  # noqa: BLE001 - kernel errors become a domain error
        raise StepImportError(f"failed to read {file_path.name}: {exc}") from exc
    read_seconds = time.perf_counter() - started

    warnings = list(document.warnings)
    bodies: list[PartBody] = []
    mesh_started = time.perf_counter()
    breps = document.bodies()
    for index, brep in enumerate(breps):
        if progress is not None:
            progress("mesh", index, len(breps))
        try:
            mesh = brep.mesh(tolerance_mm=float(tolerance_mm), angle_deg=float(angle_deg))
        except Exception as exc:  # noqa: BLE001 - one bad body must not lose the others
            warnings.append(f"body {index + 1} ({brep.name or 'unnamed'}): tessellation failed: {exc}")
            continue
        triangles = np.asarray(mesh.triangles, dtype=np.int64)
        if triangles.size == 0:
            warnings.append(f"body {index + 1} ({brep.name or 'unnamed'}): no triangles produced")
            continue
        if not brep.closed:
            warnings.append(f"body {index + 1} ({brep.name or 'unnamed'}): open shell")
        bodies.append(
            PartBody(
                index=index,
                name=brep.name or f"{file_path.stem} · body {index + 1}",
                brep=brep,
                positions=np.asarray(mesh.positions, dtype=np.float64),
                triangles=triangles,
                tri_face=np.asarray(mesh.tri_face, dtype=np.int64),
                edges=tuple(np.asarray(edge, dtype=np.float64) for edge in mesh.edges),
                face_count=brep.face_count,
                edge_count=brep.edge_count,
                closed=brep.closed,
                bbox_min=_vec3(brep.bbox_min),
                bbox_max=_vec3(brep.bbox_max),
                color=brep.color,
            )
        )
    if progress is not None:
        progress("mesh", len(breps), len(breps))
    mesh_seconds = time.perf_counter() - mesh_started

    if not bodies:
        details = f" ({'; '.join(warnings)})" if warnings else ""
        raise StepImportError(f"no geometry found in {file_path.name}{details}")

    bbox_min = (
        min(body.bbox_min[0] for body in bodies),
        min(body.bbox_min[1] for body in bodies),
        min(body.bbox_min[2] for body in bodies),
    )
    bbox_max = (
        max(body.bbox_max[0] for body in bodies),
        max(body.bbox_max[1] for body in bodies),
        max(body.bbox_max[2] for body in bodies),
    )
    return PartModel(
        path=file_path,
        bodies=tuple(bodies),
        bbox_min=bbox_min,
        bbox_max=bbox_max,
        warnings=tuple(warnings),
        tolerance_mm=float(tolerance_mm),
        angle_deg=float(angle_deg),
        read_seconds=read_seconds,
        mesh_seconds=mesh_seconds,
        schema=document.schema,
        system=document.system,
    )


def flat_triangle_data(body: PartBody) -> tuple[np.ndarray, np.ndarray]:
    """Return flat-shaded ``(positions, normals)`` float32 arrays, three rows per triangle.

    Each triangle gets its own face normal so sharp CAD edges stay sharp. Degenerate
    triangles get a safe +Z normal instead of NaNs. Row ``3*i .. 3*i+2`` is triangle ``i``,
    so ``tri_face`` applies unchanged.
    """
    triangles = body.triangles
    if triangles.size == 0:
        return np.empty((0, 3), dtype=np.float32), np.empty((0, 3), dtype=np.float32)

    vertices = body.positions
    p0 = vertices[triangles[:, 0]]
    p1 = vertices[triangles[:, 1]]
    p2 = vertices[triangles[:, 2]]

    normals = np.cross(p1 - p0, p2 - p0)
    lengths = np.linalg.norm(normals, axis=1)
    valid = lengths > 1e-12
    normals[valid] /= lengths[valid, None]
    normals[~valid] = (0.0, 0.0, 1.0)

    positions = np.stack((p0, p1, p2), axis=1).reshape(-1, 3).astype(np.float32, copy=False)
    normal_rows = np.repeat(normals, 3, axis=0).astype(np.float32, copy=False)
    return positions, normal_rows


def _vec3(value: tuple[float, float, float]) -> Vec3:
    return (float(value[0]), float(value[1]), float(value[2]))
