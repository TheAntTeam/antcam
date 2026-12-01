"""Pure STEP import: OpenCascade tessellation -> neutral triangle meshes.

This module has no Qt dependency and is safe to call from a worker thread.
It is intentionally small: RC4 starts from the import pipeline and grows from
there.  The importer is compatible with both the OCP 7 and OCP 8 Python APIs
(``TopoDS.Face_s`` was removed in OCP 8).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

__all__ = [
    "MeshBody",
    "StepImportError",
    "StepModel",
    "StepUnavailableError",
    "flat_triangle_data",
    "import_step",
]


class StepImportError(RuntimeError):
    """A STEP file could not be read, tessellated or interpreted."""


class StepUnavailableError(StepImportError):
    """The optional OpenCascade Python bindings are not installed."""


@dataclass(frozen=True, slots=True)
class MeshBody:
    """One tessellated solid/body with indexed triangles."""

    name: str
    vertices: np.ndarray  # (N, 3) float64
    triangles: np.ndarray  # (M, 3) int64, zero-based
    face_count: int

    @property
    def vertex_count(self) -> int:
        return int(self.vertices.shape[0])

    @property
    def triangle_count(self) -> int:
        return int(self.triangles.shape[0])

    @property
    def bbox_min(self) -> tuple[float, float, float]:
        if self.vertices.size == 0:
            return (0.0, 0.0, 0.0)
        values = self.vertices.min(axis=0)
        return (float(values[0]), float(values[1]), float(values[2]))

    @property
    def bbox_max(self) -> tuple[float, float, float]:
        if self.vertices.size == 0:
            return (0.0, 0.0, 0.0)
        values = self.vertices.max(axis=0)
        return (float(values[0]), float(values[1]), float(values[2]))


@dataclass(frozen=True, slots=True)
class StepModel:
    """Everything the viewer needs to display one imported STEP file."""

    path: Path
    bodies: tuple[MeshBody, ...]
    bbox_min: tuple[float, float, float]
    bbox_max: tuple[float, float, float]
    warnings: tuple[str, ...]
    tolerance_mm: float
    angular_deflection_deg: float
    import_seconds: float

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
    def size_mm(self) -> tuple[float, float, float]:
        return (
            self.bbox_max[0] - self.bbox_min[0],
            self.bbox_max[1] - self.bbox_min[1],
            self.bbox_max[2] - self.bbox_min[2],
        )

    @property
    def diagonal_mm(self) -> float:
        sx, sy, sz = self.size_mm
        return math.sqrt(sx * sx + sy * sy + sz * sz)


def import_step(
    path: str | Path,
    *,
    tolerance_mm: float = 0.05,
    angular_deflection_deg: float = 0.5,
) -> StepModel:
    """Read a STEP file and tessellate every solid into a :class:`StepModel`.

    Args:
        path: STEP file path.
        tolerance_mm: linear tessellation deflection in millimetres.
        angular_deflection_deg: angular deflection in degrees.

    Raises:
        StepUnavailableError: OpenCascade Python bindings are not installed.
        StepImportError: the file cannot be read or contains no triangulated geometry.
    """
    file_path = Path(path)
    if file_path.suffix.lower() not in {".step", ".stp"}:
        raise StepImportError(f"unsupported STEP extension: {file_path.suffix or '(none)'}")
    if not file_path.is_file():
        raise StepImportError(f"STEP file not found: {file_path}")
    if tolerance_mm <= 0:
        raise ValueError("tolerance_mm must be positive")
    if not 0 < angular_deflection_deg < 180:
        raise ValueError("angular_deflection_deg must be in (0, 180)")

    started = time.perf_counter()
    try:
        scene = _import_with_ocp(
            file_path,
            tolerance_mm=float(tolerance_mm),
            angular_deflection_deg=float(angular_deflection_deg),
        )
    except StepImportError:
        raise
    except Exception as exc:  # noqa: BLE001 - translated into a domain error
        raise StepImportError(f"failed to import {file_path.name}: {exc}") from exc

    bodies, warnings, bbox_min, bbox_max = scene
    if not bodies:
        details = f" ({'; '.join(warnings)})" if warnings else ""
        raise StepImportError(f"no triangulated geometry found in {file_path.name}{details}")

    return StepModel(
        path=file_path,
        bodies=tuple(bodies),
        bbox_min=bbox_min,
        bbox_max=bbox_max,
        warnings=tuple(warnings),
        tolerance_mm=float(tolerance_mm),
        angular_deflection_deg=float(angular_deflection_deg),
        import_seconds=time.perf_counter() - started,
    )


def flat_triangle_data(body: MeshBody) -> tuple[np.ndarray, np.ndarray]:
    """Return flat-shaded ``(positions, normals)`` arrays for rendering.

    Each triangle becomes three independent vertices with its face normal, so
    sharp CAD edges stay sharp.  Degenerate triangles get a safe +Z normal
    instead of producing NaNs.
    """
    triangles = body.triangles
    if triangles.size == 0:
        return np.empty((0, 3), dtype=np.float32), np.empty((0, 3), dtype=np.float32)

    vertices = body.vertices.astype(np.float64, copy=False)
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


def _import_with_ocp(
    file_path: Path,
    *,
    tolerance_mm: float,
    angular_deflection_deg: float,
) -> tuple[list[MeshBody], list[str], tuple[float, float, float], tuple[float, float, float]]:
    try:
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TopAbs import TopAbs_SOLID
    except ImportError as exc:
        raise StepUnavailableError("STEP import requires cadquery-ocp; install it with: uv add cadquery-ocp") from exc

    reader = STEPControl_Reader()
    if reader.ReadFile(str(file_path)) != IFSelect_RetDone:
        raise StepImportError(f"OpenCascade could not read {file_path.name}")
    reader.TransferRoots()
    shape = reader.OneShape()
    if shape is None:
        raise StepImportError(f"STEP file contains no shape: {file_path.name}")

    solids = _collect_subshapes(shape, TopAbs_SOLID)
    if not solids:
        solids = [shape]

    bodies: list[MeshBody] = []
    warnings: list[str] = []
    angle_rad = math.radians(angular_deflection_deg)

    for body_index, solid in enumerate(solids):
        BRepMesh_IncrementalMesh(solid, tolerance_mm, False, angle_rad, True).Perform()
        vertices, triangles, face_count = _tessellate_solid(solid)
        if face_count == 0 or not triangles:
            warnings.append(f"body {body_index + 1}: no triangles produced")
            continue
        bodies.append(
            MeshBody(
                name=f"{file_path.stem} · body {body_index + 1}",
                vertices=np.asarray(vertices, dtype=np.float64),
                triangles=np.asarray(triangles, dtype=np.int64),
                face_count=face_count,
            )
        )

    if not bodies:
        return bodies, warnings, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)

    all_vertices = np.concatenate([body.vertices for body in bodies], axis=0)
    min_values = all_vertices.min(axis=0)
    max_values = all_vertices.max(axis=0)
    bbox_min = (float(min_values[0]), float(min_values[1]), float(min_values[2]))
    bbox_max = (float(max_values[0]), float(max_values[1]), float(max_values[2]))
    return bodies, warnings, bbox_min, bbox_max


def _collect_subshapes(shape, kind) -> list:
    """Return subshapes of ``shape`` with the requested TopAbs kind."""
    from OCP.TopExp import TopExp_Explorer

    explorer = TopExp_Explorer(shape, kind)
    shapes: list = []
    while explorer.More():
        shapes.append(explorer.Current())
        explorer.Next()
    return shapes


def _as_face(shape):
    """Cast a TopoDS_Shape to TopoDS_Face across OCP 7 and OCP 8."""
    from OCP.TopoDS import TopoDS

    face_s = getattr(TopoDS, "Face_s", None)
    if face_s is not None:  # OCP <= 7.x
        return face_s(shape)
    return TopoDS.Face(shape)  # OCP 8+


def _tessellate_solid(solid) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]], int]:
    """Iterate the faces of one solid and collect indexed triangles."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location

    vertex_map: dict[tuple[int, int, int], int] = {}
    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    face_count = 0

    def add_vertex(point) -> int:
        key = (round(point.X(), 6), round(point.Y(), 6), round(point.Z(), 6))
        index = vertex_map.get(key)
        if index is None:
            index = len(vertices)
            vertex_map[key] = index
            vertices.append((point.X(), point.Y(), point.Z()))
        return index

    explorer = TopExp_Explorer(solid, TopAbs_FACE)
    while explorer.More():
        face = _as_face(explorer.Current())
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        if triangulation is not None and triangulation.NbTriangles() > 0:
            face_count += 1
            transformation = location.Transformation()
            node_indices: dict[int, int] = {}
            for node in range(1, triangulation.NbNodes() + 1):
                point = triangulation.Node(node).Transformed(transformation)
                node_indices[node] = add_vertex(point)

            reversed_face = face.Orientation() == TopAbs_REVERSED
            for triangle_index in range(1, triangulation.NbTriangles() + 1):
                triangle = triangulation.Triangle(triangle_index)
                a = node_indices[int(triangle.Value(1))]
                b = node_indices[int(triangle.Value(2))]
                c = node_indices[int(triangle.Value(3))]
                if a == b or b == c or a == c:
                    continue
                if reversed_face:
                    b, c = c, b
                triangles.append((a, b, c))
        explorer.Next()

    return vertices, triangles, face_count
