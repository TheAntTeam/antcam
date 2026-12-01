"""Data model for the layered adaptive prism mesh.

The mesh is simulation-only. It is not a B-rep and it is not used for exact CAD
geometry. Each Z layer is a 2.5D slice; inside a layer the XY mesh may be
non-conforming, and boundary cells can be split into triangular prisms.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from shapely.geometry import Polygon

from antcam_rc4.simulation.contracts import StockBounds

Point2 = tuple[float, float]


class PrismKind(StrEnum):
    QUAD = "quad"
    TRI = "tri"
    POLY = "poly"


@dataclass(frozen=True, slots=True)
class Prism:
    """One extruded XY polygon between two Z levels."""

    base: tuple[Point2, ...]
    z0: float
    z1: float
    kind: PrismKind
    source_cell: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    tags: tuple[str, ...] = ()

    @property
    def height(self) -> float:
        return max(0.0, self.z1 - self.z0)

    @property
    def area(self) -> float:
        if len(self.base) < 3:
            return 0.0
        return float(Polygon(self.base).area)

    @property
    def volume(self) -> float:
        return self.area * self.height

    @property
    def xy_polygon(self) -> Polygon:
        return Polygon(self.base)

    @property
    def centroid_xy(self) -> Point2:
        polygon = self.xy_polygon
        centroid = polygon.centroid
        return (float(centroid.x), float(centroid.y))

    def to_dict(self) -> dict[str, Any]:
        return {
            "base": [list(point) for point in self.base],
            "z0": self.z0,
            "z1": self.z1,
            "kind": self.kind.value,
            "source_cell": list(self.source_cell),
            "tags": list(self.tags),
            "area_mm2": self.area,
            "volume_mm3": self.volume,
        }


@dataclass(frozen=True, slots=True)
class PrismLayer:
    z0: float
    z1: float
    prisms: tuple[Prism, ...]
    deleted_cells: int = 0
    boundary_cells: int = 0
    full_cells: int = 0
    warnings: tuple[str, ...] = ()

    @property
    def height(self) -> float:
        return max(0.0, self.z1 - self.z0)

    @property
    def volume(self) -> float:
        return sum(prism.volume for prism in self.prisms)

    @property
    def element_count(self) -> int:
        return len(self.prisms)

    def to_dict(self) -> dict[str, Any]:
        return {
            "z0": self.z0,
            "z1": self.z1,
            "prisms": len(self.prisms),
            "volume_mm3": self.volume,
            "deleted_cells": self.deleted_cells,
            "boundary_cells": self.boundary_cells,
            "full_cells": self.full_cells,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True, slots=True)
class PrismMeshSnapshot:
    """Serializable simulation mesh for rendering or restart."""

    bounds: StockBounds
    settings: Any
    layers: tuple[PrismLayer, ...]
    warnings: tuple[str, ...] = ()
    stats: tuple[tuple[str, Any], ...] = field(default_factory=tuple)

    @property
    def volume_mm3(self) -> float:
        return sum(layer.volume for layer in self.layers)

    @property
    def element_count(self) -> int:
        return sum(layer.element_count for layer in self.layers)

    # SelfRendering protocol (antcam_rc4.simulation.render).
    def render_meshes(self) -> tuple[Any, ...]:
        from antcam_rc4.simulation.experimental.prism_render import prism_snapshot_to_mesh

        return (prism_snapshot_to_mesh(self),)

    def render_wireframe(self) -> tuple[Any, ...]:
        from antcam_rc4.simulation.experimental.prism_render import prism_wireframe

        return prism_wireframe(self)


__all__ = ["Point2", "Prism", "PrismKind", "PrismLayer", "PrismMeshSnapshot"]
