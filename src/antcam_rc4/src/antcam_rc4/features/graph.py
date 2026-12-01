"""Face adjacency graph built from one ``Body.topology()`` snapshot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from antcam_rc4.features.geometry import Vec3, bbox, dict_vec, vec


@dataclass(frozen=True, slots=True)
class FaceNode:
    """One B-rep face and the analytic surface data needed by the recognizer."""

    index: int
    area: float
    centroid: Vec3
    surface_kind: str
    normal: Vec3 | None = None
    plane_normal: Vec3 | None = None
    radial_dot: float | None = None
    axis: Vec3 | None = None
    origin: Vec3 | None = None
    radius: float | None = None
    half_angle: float | None = None
    edges: tuple[int, ...] = ()
    neighbors: tuple[int, ...] = ()
    surface: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def is_planar(self) -> bool:
        return self.surface_kind == "plane"

    @property
    def is_cylindrical(self) -> bool:
        return self.surface_kind == "cylinder"

    def evidence(self) -> str:
        parts = [f"face={self.index}", f"surface={self.surface_kind}", f"area={self.area:.3f}"]
        if self.radius is not None:
            parts.append(f"radius={self.radius:.4f}")
        if self.axis is not None:
            parts.append("axis=({:.3f},{:.3f},{:.3f})".format(*self.axis))
        return " ".join(parts)


@dataclass(frozen=True, slots=True)
class FaceGraph:
    """Adjacency graph plus body-level bounds."""

    nodes: dict[int, FaceNode]
    edge_faces: tuple[tuple[int, ...], ...]
    bbox_min: Vec3
    bbox_max: Vec3
    warnings: tuple[str, ...] = ()

    @classmethod
    def from_topology(
        cls,
        topology: Any,
        *,
        bbox_min: Vec3 | None = None,
        bbox_max: Vec3 | None = None,
    ) -> FaceGraph:
        faces = list(topology.faces)
        edge_faces = tuple(tuple(int(face) for face in faces_) for faces_ in topology.edge_faces)
        face_edges: dict[int, tuple[int, ...]] = {}
        adjacency: dict[int, set[int]] = {face.index: set() for face in faces}
        for edge_index, connected in enumerate(edge_faces):
            for face_index in connected:
                face_edges.setdefault(face_index, ())
                face_edges[face_index] = (*face_edges[face_index], edge_index)
            for index, face_index in enumerate(connected):
                for other in connected[index + 1 :]:
                    if face_index != other:
                        adjacency.setdefault(face_index, set()).add(other)
                        adjacency.setdefault(other, set()).add(face_index)

        nodes: dict[int, FaceNode] = {}
        for face in faces:
            surface = dict(face.surface) if face.surface else {}
            kind = str(surface.get("kind", "unknown"))
            axis = dict_vec(surface.get("axis"))
            origin = dict_vec(surface.get("origin"))
            if origin is None:
                origin = dict_vec(surface.get("point"))
            if origin is None:
                origin = dict_vec(surface.get("center"))
            if origin is None:
                origin = dict_vec(surface.get("apex"))
            radius = surface.get("radius")
            half_angle = surface.get("half_angle")
            node = FaceNode(
                index=int(face.index),
                area=float(face.area),
                centroid=(float(face.centroid[0]), float(face.centroid[1]), float(face.centroid[2])),
                surface_kind=kind,
                normal=vec(face.normal) if face.normal else None,
                plane_normal=vec(face.plane_normal) if face.plane_normal else None,
                radial_dot=float(face.radial_dot) if getattr(face, "radial_dot", None) is not None else None,
                axis=axis,
                origin=origin,
                radius=float(radius) if radius is not None else None,
                half_angle=float(half_angle) if half_angle is not None else None,
                edges=tuple(sorted(face_edges.get(face.index, ()))),
                neighbors=tuple(sorted(adjacency.get(face.index, ()))),
                surface=surface,
            )
            nodes[node.index] = node

        if bbox_min is None or bbox_max is None:
            points = [node.centroid for node in nodes.values()]
            low, high = bbox(points)
            bbox_min = low if bbox_min is None else bbox_min
            bbox_max = high if bbox_max is None else bbox_max

        return cls(
            nodes=nodes,
            edge_faces=edge_faces,
            bbox_min=bbox_min,
            bbox_max=bbox_max,
        )

    @property
    def faces(self) -> tuple[FaceNode, ...]:
        return tuple(self.nodes[index] for index in sorted(self.nodes))

    @property
    def top_z(self) -> float:
        return self.bbox_max[2]

    @property
    def bottom_z(self) -> float:
        return self.bbox_min[2]

    def face(self, index: int) -> FaceNode:
        return self.nodes[index]

    def neighbors(self, face_index: int) -> tuple[FaceNode, ...]:
        return tuple(self.nodes[index] for index in self.nodes[face_index].neighbors)

    def faces_of_edge(self, edge_index: int) -> tuple[int, ...]:
        if 0 <= edge_index < len(self.edge_faces):
            return self.edge_faces[edge_index]
        return ()

    def face_edges(self, face_index: int) -> tuple[int, ...]:
        return self.nodes[face_index].edges
