"""Deterministic machining features derived from a B-rep topology snapshot.

The feature graph is the bridge between the B-rep (truth) and the CAM decision
layer. It contains only facts the engine can explain: face indices, edge indices,
analytic geometry, confidence and evidence. There is no ML here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

FeatureRelationKind = Literal["contains", "touches", "coaxial", "overlaps"]


class FeatureKind(StrEnum):
    FACE_PLANAR = "face_planar"
    CONTOUR = "contour"
    HOLE = "hole"
    POCKET = "pocket"
    SLOT = "slot"
    BOSS = "boss"
    CHAMFER = "chamfer"
    FILLET = "fillet"
    FREEFORM = "freeform"


class FeatureProvenance(StrEnum):
    DETERMINISTIC = "deterministic"
    USER = "user"
    ML = "ml"


class ContourSegmentKind(StrEnum):
    LINE = "line"
    ARC = "arc"
    POLYLINE = "polyline"


@dataclass(frozen=True, slots=True)
class ContourSegment:
    """One directed contour segment.

    ``line`` and ``arc`` are exact B-rep geometry. ``polyline`` is a fallback for
    freeform edges and is explicitly marked as not exact.
    """

    edge_index: int
    kind: ContourSegmentKind
    start: tuple[float, float, float]
    end: tuple[float, float, float]
    points: tuple[tuple[float, float, float], ...] = ()
    center: tuple[float, float, float] | None = None
    axis: tuple[float, float, float] | None = None
    radius: float | None = None
    angle: float | None = None
    forward: bool = True
    exact: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge_index": self.edge_index,
            "kind": self.kind.value,
            "start": list(self.start),
            "end": list(self.end),
            "points": [list(point) for point in self.points],
            "center": list(self.center) if self.center is not None else None,
            "axis": list(self.axis) if self.axis is not None else None,
            "radius": self.radius,
            "angle": self.angle,
            "forward": self.forward,
            "exact": self.exact,
        }


@dataclass(frozen=True, slots=True)
class FeatureOptions:
    """Tolerances and switches for deterministic recognition."""

    # Tessellation used when the caller does not supply a topology snapshot.
    tolerance_mm: float | None = None

    # Geometry tolerances.
    axis_tolerance_deg: float = 5.0
    plane_tolerance_deg: float = 5.0
    through_tolerance_mm: float = 0.05
    endpoint_tolerance_mm: float | None = None
    min_face_area_mm2: float = 0.01
    min_contour_area_mm2: float = 0.01
    min_hole_diameter_mm: float = 0.0
    max_hole_depth_mm: float | None = None
    slot_min_aspect_ratio: float = 1.5
    open_boundary_min_length_mm: float = 0.1

    # Feature switches.
    include_planar: bool = True
    include_contours: bool = True
    include_holes: bool = True
    include_pockets: bool = True
    include_slots: bool = True
    include_bosses: bool = True
    include_chamfers: bool = True
    include_fillets: bool = True
    include_non_vertical_holes: bool = True
    require_vertical_holes: bool = False

    # Stock reference. Defaults are the body bounding box.
    top_z_mm: float | None = None
    bottom_z_mm: float | None = None

    def axis_tolerance(self) -> float:
        return max(0.0, self.axis_tolerance_deg)

    def plane_tolerance(self) -> float:
        return max(0.0, self.plane_tolerance_deg)

    def endpoint_tolerance(self, body_size_mm: float) -> float:
        if self.endpoint_tolerance_mm is not None:
            return max(0.0, self.endpoint_tolerance_mm)
        return max(body_size_mm * 1e-6, 1e-5)


@dataclass(frozen=True, slots=True)
class MachiningFeature:
    id: str
    kind: FeatureKind
    body_id: str
    face_indices: tuple[int, ...]
    edge_indices: tuple[int, ...] = ()
    bbox_min: tuple[float, float, float] = (0.0, 0.0, 0.0)
    bbox_max: tuple[float, float, float] = (0.0, 0.0, 0.0)
    depth_mm: float | None = None
    opening_radius_mm: float | None = None
    axis: tuple[float, float, float] | None = None
    through: bool | None = None
    area_mm2: float | None = None
    confidence: float = 0.0
    provenance: FeatureProvenance = FeatureProvenance.DETERMINISTIC
    evidence: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    role: str = ""
    entry_z_mm: float | None = None
    setup: str = "3axis"
    contour_segments: tuple[ContourSegment, ...] = ()
    open: bool | None = None
    open_sides: int = 0
    opening_width_mm: float | None = None
    opening_direction: tuple[float, float, float] | None = None
    slot_width_mm: float | None = None
    slot_length_mm: float | None = None
    slot_axis: tuple[float, float, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "body_id": self.body_id,
            "face_indices": list(self.face_indices),
            "edge_indices": list(self.edge_indices),
            "bbox_min": list(self.bbox_min),
            "bbox_max": list(self.bbox_max),
            "depth_mm": self.depth_mm,
            "opening_radius_mm": self.opening_radius_mm,
            "axis": list(self.axis) if self.axis is not None else None,
            "through": self.through,
            "area_mm2": self.area_mm2,
            "confidence": self.confidence,
            "provenance": self.provenance.value,
            "evidence": list(self.evidence),
            "warnings": list(self.warnings),
            "role": self.role,
            "entry_z_mm": self.entry_z_mm,
            "setup": self.setup,
            "contour_segments": [segment.to_dict() for segment in self.contour_segments],
            "open": self.open,
            "open_sides": self.open_sides,
            "opening_width_mm": self.opening_width_mm,
            "opening_direction": list(self.opening_direction) if self.opening_direction is not None else None,
            "slot_width_mm": self.slot_width_mm,
            "slot_length_mm": self.slot_length_mm,
            "slot_axis": list(self.slot_axis) if self.slot_axis is not None else None,
        }


@dataclass(frozen=True, slots=True)
class FeatureRelation:
    parent_id: str
    child_id: str
    kind: FeatureRelationKind
    evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "parent_id": self.parent_id,
            "child_id": self.child_id,
            "kind": self.kind,
            "evidence": list(self.evidence),
        }


@dataclass(frozen=True, slots=True)
class FeatureGraph:
    body_id: str
    features: tuple[MachiningFeature, ...]
    relations: tuple[FeatureRelation, ...] = ()
    warnings: tuple[str, ...] = ()

    def by_kind(self, kind: FeatureKind | str) -> tuple[MachiningFeature, ...]:
        target = FeatureKind(kind)
        return tuple(feature for feature in self.features if feature.kind is target)

    def feature(self, feature_id: str) -> MachiningFeature | None:
        return next((feature for feature in self.features if feature.id == feature_id), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "body_id": self.body_id,
            "features": [feature.to_dict() for feature in self.features],
            "relations": [relation.to_dict() for relation in self.relations],
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True, slots=True)
class FaceLoop:
    """A closed or open boundary loop reconstructed from mesh edges."""

    face_index: int
    edge_indices: tuple[int, ...]
    points: tuple[tuple[float, float, float], ...]
    area_mm2: float
    closed: bool
    normal: tuple[float, float, float] | None = None
    segments: tuple[ContourSegment, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)
