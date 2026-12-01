"""Layer-Z reference for the 2D tool-sweep removal.

The XY mesh is shared across layers. For each Z layer the tool cross-section is
computed from its profile; fully covered cells are deleted and partial cells are
clipped to the swept boundary.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from shapely.geometry import LineString, Polygon

from antcam_rc4.simulation.contracts import ToolProfile
from antcam_rc4.simulation.planar import (
    PlanarMesh,
    PlanarRemovalResult,
    remove_swept_area,
)


@dataclass(frozen=True, slots=True)
class LayerRemoval:
    z0: float
    z1: float
    removal: PlanarRemovalResult

    @property
    def height(self) -> float:
        return max(0.0, self.z1 - self.z0)

    @property
    def removed_area_mm2(self) -> float:
        return self.removal.removed_area_mm2

    @property
    def remaining_area_mm2(self) -> float:
        return self.removal.remaining_area_mm2


@dataclass(frozen=True, slots=True)
class LayeredRemoval:
    path: LineString
    tool: ToolProfile
    tip_z_mm: float
    layers: tuple[LayerRemoval, ...]

    @property
    def removed_volume_mm3(self) -> float:
        return sum(layer.removed_area_mm2 * layer.height for layer in self.layers)

    @property
    def remaining_volume_mm3(self) -> float:
        return sum(layer.remaining_area_mm2 * layer.height for layer in self.layers)

    @property
    def touched_layers(self) -> tuple[LayerRemoval, ...]:
        return tuple(
            layer
            for layer in self.layers
            if layer.removal.removed or layer.removal.partial
        )

    def to_dict(self) -> dict:
        return {
            "tip_z_mm": self.tip_z_mm,
            "layers": len(self.layers),
            "touched_layers": len(self.touched_layers),
            "removed_volume_mm3": self.removed_volume_mm3,
            "remaining_volume_mm3": self.remaining_volume_mm3,
            "layer_results": [
                {
                    "z0": layer.z0,
                    "z1": layer.z1,
                    "removed_cells": len(layer.removal.removed),
                    "partial_cells": len(layer.removal.partial),
                    "remaining_pieces": len(layer.removal.remaining_pieces),
                    "removed_area_mm2": layer.removed_area_mm2,
                    "remaining_area_mm2": layer.remaining_area_mm2,
                }
                for layer in self.layers
            ],
        }


def _effective_radius(tool: ToolProfile, tip_z: float, layer_top_z: float) -> float:
    max_radius = tool.footprint_radius_mm()
    if max_radius <= 0.0:
        return 0.0
    radii = np.array([0.0, max_radius], dtype=np.float64)
    heights = np.asarray(tool.bottom_z(tip_z, radii, np.zeros_like(radii)), dtype=np.float64)
    if not np.isfinite(heights).all():
        return max_radius
    if heights[0] > layer_top_z:
        return 0.0
    if heights[1] <= layer_top_z:
        return max_radius
    low, high = 0.0, max_radius
    for _ in range(28):
        middle = (low + high) * 0.5
        value = float(tool.bottom_z(tip_z, np.array([middle]), np.array([0.0]))[0])
        if value <= layer_top_z:
            low = middle
        else:
            high = middle
    return low


def _z_levels(z_bottom: float, z_top: float, tip_z: float, layer_height: float) -> list[float]:
    if layer_height <= 0.0:
        raise ValueError("layer_height must be positive")
    cuts = sorted({float(z_bottom), float(z_top), float(tip_z)})
    levels: list[float] = []
    for z0, z1 in zip(cuts, cuts[1:], strict=False):
        if z1 <= z0 + 1e-9:
            continue
        count = max(1, int(np.ceil((z1 - z0) / layer_height)))
        for index in range(count):
            levels.append(z0 + (z1 - z0) * index / count)
    levels.append(cuts[-1])
    return levels


def build_layered_removal(
    mesh: PlanarMesh,
    path: LineString,
    tool: ToolProfile,
    tip_z_mm: float,
    *,
    z_bottom: float,
    z_top: float,
    layer_height: float = 0.5,
) -> LayeredRemoval:
    levels = _z_levels(z_bottom, z_top, tip_z_mm, layer_height)
    empty = remove_swept_area(mesh, path, Polygon(), tool_radius_mm=0.0)
    layers: list[LayerRemoval] = []
    for z0, z1 in zip(levels, levels[1:], strict=False):
        if z1 <= tip_z_mm + 1e-7:
            layers.append(LayerRemoval(z0, z1, empty))
            continue
        radius = _effective_radius(tool, tip_z_mm, z1)
        if radius <= 1e-9:
            layers.append(LayerRemoval(z0, z1, empty))
            continue
        swept = path.buffer(radius, quad_segs=mesh.settings.quad_segs)
        removal = remove_swept_area(mesh, path, swept, tool_radius_mm=radius)
        layers.append(LayerRemoval(z0, z1, removal))
    return LayeredRemoval(path=path, tool=tool, tip_z_mm=tip_z_mm, layers=tuple(layers))


__all__ = ["LayerRemoval", "LayeredRemoval", "build_layered_removal"]
