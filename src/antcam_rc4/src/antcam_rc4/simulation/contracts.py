"""Public contracts for pluggable stock simulation backends.

The runner and feature layer only see these contracts. A heightfield, a
non-conforming prism mesh, a dexel grid or a voxel model can implement the same
backend protocol without changing the planner or the result model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

import numpy as np
import numpy.typing as npt

Point3 = tuple[float, float, float]


class MotionKind(StrEnum):
    RAPID = "rapid"
    CUT = "cut"
    PLUNGE = "plunge"
    RETRACT = "retract"


class CollisionKind(StrEnum):
    TIP_BELOW_STOCK = "tip_below_stock"
    RAPID_THROUGH_MATERIAL = "rapid_through_material"
    TOOL_OUTSIDE_STOCK = "tool_outside_stock"
    PLUNGE_WITHOUT_CAPABILITY = "plunge_without_capability"
    SHANK_BELOW_STOCK = "shank_below_stock"
    SHANK_THROUGH_MATERIAL = "shank_through_material"
    HOLDER_THROUGH_MATERIAL = "holder_through_material"


@dataclass(frozen=True, slots=True)
class StockBounds:
    """Axis-aligned stock envelope."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float
    top_z: float
    bottom_z: float

    @property
    def width_x(self) -> float:
        return self.max_x - self.min_x

    @property
    def width_y(self) -> float:
        return self.max_y - self.min_y

    @property
    def height_z(self) -> float:
        return self.top_z - self.bottom_z

    @property
    def center_xy(self) -> tuple[float, float]:
        return ((self.min_x + self.max_x) * 0.5, (self.min_y + self.max_y) * 0.5)

    def contains_xy(self, x: float, y: float, margin: float = 0.0) -> bool:
        return self.min_x - margin <= x <= self.max_x + margin and self.min_y - margin <= y <= self.max_y + margin


@dataclass(frozen=True, slots=True)
class Move:
    """One linear motion. The simulation receives moves; it does not create them."""

    kind: MotionKind
    start: Point3
    end: Point3
    feed_mm_min: float = 0.0
    tool_id: str = ""

    @property
    def is_cutting(self) -> bool:
        return self.kind in {MotionKind.CUT, MotionKind.PLUNGE}

    @property
    def length_mm(self) -> float:
        dx = self.end[0] - self.start[0]
        dy = self.end[1] - self.start[1]
        dz = self.end[2] - self.start[2]
        return float((dx * dx + dy * dy + dz * dz) ** 0.5)


@dataclass(frozen=True, slots=True)
class RemovalDelta:
    """Backend-independent result of applying one move."""

    removed_volume_mm3: float = 0.0
    changed: bool = False
    warnings: tuple[str, ...] = ()
    metadata: tuple[tuple[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "removed_volume_mm3": self.removed_volume_mm3,
            "changed": self.changed,
            "warnings": list(self.warnings),
            "metadata": {key: value for key, value in self.metadata},
        }


@dataclass(frozen=True, slots=True)
class RestRegion:
    bbox_min: Point3
    bbox_max: Point3
    volume_mm3: float
    max_excess_mm: float
    metadata: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class RestState:
    target_z_mm: float
    excess_volume_mm3: float
    regions: tuple[RestRegion, ...] = ()
    warnings: tuple[str, ...] = ()
    metadata: tuple[tuple[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class EngagementSample:
    point: Point3
    radial_fraction: float
    axial_engagement_mm: float
    mean_material_height_mm: float
    material_area_mm2: float


@dataclass(frozen=True, slots=True)
class EngagementReport:
    avg_radial_fraction: float
    max_radial_fraction: float
    avg_axial_engagement_mm: float
    max_axial_engagement_mm: float
    sample_count: int
    warnings: tuple[str, ...] = ()
    samples: tuple[EngagementSample, ...] = ()

    @classmethod
    def from_samples(cls, samples: list[EngagementSample]) -> EngagementReport:
        if not samples:
            return cls(0.0, 0.0, 0.0, 0.0, 0)
        return cls(
            avg_radial_fraction=sum(sample.radial_fraction for sample in samples) / len(samples),
            max_radial_fraction=max(sample.radial_fraction for sample in samples),
            avg_axial_engagement_mm=sum(sample.axial_engagement_mm for sample in samples) / len(samples),
            max_axial_engagement_mm=max(sample.axial_engagement_mm for sample in samples),
            sample_count=len(samples),
            samples=tuple(samples),
        )


@dataclass(frozen=True, slots=True)
class CollisionIssue:
    kind: CollisionKind
    move_index: int
    point: Point3
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "move_index": self.move_index,
            "point": list(self.point),
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class BackendCapabilities:
    """What a material representation can answer exactly or approximately."""

    name: str
    supports_vertical_walls: bool
    supports_inclined_surfaces: bool
    supports_undercut: bool
    supports_rest_map: bool
    supports_engagement: bool
    supports_multi_material: bool = False
    #: False when the backend can simulate but cannot hand out a frozen field for rendering
    #: (the narrow-band SDF at a resolution where a dense copy would be gigabytes).
    supports_snapshot: bool = True
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SimulationResult:
    backend_name: str
    stock: StockBounds
    removal: RemovalDelta
    rest_state: RestState
    engagement: EngagementReport
    collisions: tuple[CollisionIssue, ...]
    move_count: int
    cut_length_mm: float
    warnings: tuple[str, ...] = ()
    fingerprint: str = ""
    snapshot: Any = field(default=None, repr=False, compare=False)

    @property
    def collision_free(self) -> bool:
        return not self.collisions


@runtime_checkable
class ToolProfile(Protocol):
    """Minimal tool surface query used by a material backend.

    ``dx`` and ``dy`` are offsets in the tool's local XY frame. The returned
    array is the Z of the tool bottom at that offset, or ``+inf`` outside the
    cutting footprint. This supports axisymmetric tools now and arbitrary
    non-axisymmetric tools later.
    """

    # Read-only members: frozen dataclasses (e.g. ``RevolvedToolProfile``) satisfy the protocol.
    @property
    def kind(self) -> str: ...

    @property
    def center_cutting(self) -> bool: ...

    @property
    def plunge_capable(self) -> bool: ...

    @property
    def radius_mm(self) -> float: ...

    def footprint_radius_mm(self) -> float: ...

    def bottom_z(self, tip_z: float, dx: npt.ArrayLike, dy: npt.ArrayLike) -> np.ndarray: ...


@runtime_checkable
class SimulationBackend(Protocol):
    """Pluggable material representation.

    The backend owns the material state. The runner only calls these methods and
    never assumes that the state is a heightfield or a regular grid.
    """

    @property
    def bounds(self) -> StockBounds: ...

    @property
    def capabilities(self) -> BackendCapabilities: ...

    def apply_move(self, move: Move, tool: ToolProfile) -> RemovalDelta: ...

    def rest_state(self, target_z_mm: float) -> RestState: ...

    def engagement_at(self, point: Point3, tool: ToolProfile) -> EngagementSample: ...

    def collision_checks(self, move: Move, tool: ToolProfile, move_index: int = 0) -> tuple[CollisionIssue, ...]: ...

    def fingerprint(self) -> str: ...

    def snapshot(self) -> Any: ...
