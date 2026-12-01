"""Layered XY adaptive prism mesh backend.

Z is discretized into layers. Inside each layer, the material is a set of
non-conforming quads and triangular prisms. This backend is intentionally
separate from the heightfield and is the first step towards YZ/XZ prisms and
indexed 4th-axis simulation.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import triangulate, unary_union

from antcam_rc4.features.models import FeatureGraph
from antcam_rc4.simulation.contracts import (
    BackendCapabilities,
    CollisionIssue,
    CollisionKind,
    EngagementSample,
    MotionKind,
    Move,
    RemovalDelta,
    RestRegion,
    RestState,
    StockBounds,
    ToolProfile,
)
from antcam_rc4.simulation.feature_mesh import (
    FeatureMeshBuild,
    FeatureMeshSettings,
    build_feature_mesh,
)
from antcam_rc4.simulation.mesh import Prism, PrismKind, PrismLayer, PrismMeshSnapshot


class PrismMeshBackend:
    """Layered adaptive XY mesh with triangular boundary prisms."""

    name = "prism_mesh"

    def __init__(
        self,
        bounds: StockBounds,
        layers: tuple[PrismLayer, ...],
        settings: FeatureMeshSettings | None = None,
        warnings: tuple[str, ...] = (),
        stats: tuple[tuple[str, Any], ...] = (),
    ) -> None:
        self._bounds = bounds
        self._layers = tuple(layers)
        self._settings = settings or FeatureMeshSettings()
        self._warnings = tuple(warnings)
        self._stats = tuple(stats)
        self._removed_volume = 0.0

    @classmethod
    def from_feature_graph(
        cls,
        graph: FeatureGraph,
        stock: StockBounds,
        settings: FeatureMeshSettings | None = None,
        *,
        moves: tuple[Move, ...] | list[Move] = (),
        tool: ToolProfile | None = None,
    ) -> PrismMeshBackend:
        build: FeatureMeshBuild = build_feature_mesh(graph, stock, settings, moves=moves, tool=tool)
        return cls(
            bounds=stock,
            layers=build.layers,
            settings=settings,
            warnings=build.warnings,
            stats=build.stats,
        )

    @property
    def bounds(self) -> StockBounds:
        return self._bounds

    @property
    def settings(self) -> FeatureMeshSettings:
        return self._settings

    @property
    def layers(self) -> tuple[PrismLayer, ...]:
        return self._layers

    @property
    def warnings(self) -> tuple[str, ...]:
        return self._warnings

    @property
    def stats(self) -> tuple[tuple[str, Any], ...]:
        return self._stats

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            name=self.name,
            supports_vertical_walls=True,
            supports_inclined_surfaces=False,
            supports_undercut=False,
            supports_rest_map=True,
            supports_engagement=True,
            notes=(
                "Z is discretized into layers.",
                "Each layer uses an adaptive non-conforming XY mesh.",
                "Boundary cells become triangular-base prisms.",
                "YZ/XZ prisms and 4th-axis are future extensions.",
            ),
        )

    @property
    def removed_volume_mm3(self) -> float:
        return float(self._removed_volume)

    def _swept_polygon(self, move: Move, radius: float) -> Polygon:
        start = (move.start[0], move.start[1])
        end = (move.end[0], move.end[1])
        if math.dist(start, end) <= 1e-9:
            return Point(start).buffer(radius, quad_segs=16)
        return LineString([start, end]).buffer(radius, quad_segs=16)

    def _effective_radius(self, tool: ToolProfile, tip_z: float, layer_top_z: float) -> float:
        """Radius where the tool bottom reaches the layer top.

        Flat tools use their full radius; ball, bull, V-bit and drill shrink with
        the layer height. This is what prevents a V-bit from cutting a cylinder.
        """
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
            sample = np.asarray(
                tool.bottom_z(tip_z, np.array([middle]), np.array([0.0])),
                dtype=np.float64,
            )[0]
            if sample <= layer_top_z:
                low = middle
            else:
                high = middle
        return low

    def _triangulate(self, polygon: Polygon) -> tuple[Polygon, ...]:
        if polygon.is_empty or polygon.area <= self._settings.min_triangle_area_mm2:
            return ()
        triangles: list[Polygon] = []
        for triangle in triangulate(polygon):
            overlap = polygon.intersection(triangle)
            if overlap.is_empty:
                continue
            if abs(overlap.area - triangle.area) <= max(
                self._settings.min_triangle_area_mm2, triangle.area * 1e-4
            ):
                triangles.append(triangle)
        return tuple(triangles)

    def _profile_height_at(self, polygon: Polygon, move: Move, tip_z: float, tool: ToolProfile) -> float:
        centroid = polygon.centroid
        ax, ay = move.start[0], move.start[1]
        abx, aby = move.end[0] - ax, move.end[1] - ay
        denominator = abx * abx + aby * aby
        if denominator <= 1e-18:
            dx, dy = float(centroid.x) - ax, float(centroid.y) - ay
        else:
            t = max(
                0.0,
                min(1.0, ((float(centroid.x) - ax) * abx + (float(centroid.y) - ay) * aby) / denominator),
            )
            dx = float(centroid.x) - (ax + t * abx)
            dy = float(centroid.y) - (ay + t * aby)
        value = float(tool.bottom_z(tip_z, dx, dy))
        return value

    def _polygon_parts(self, geometry) -> tuple[Polygon, ...]:
        if geometry is None or geometry.is_empty:
            return ()
        if geometry.geom_type == "Polygon":
            return (geometry,)
        parts = getattr(geometry, "geoms", None)
        if parts is None:
            return ()
        result: list[Polygon] = []
        for part in parts:
            result.extend(self._polygon_parts(part))
        return tuple(result)

    def _prism_parts(
        self,
        geometry,
        *,
        z0: float,
        z1: float,
        source_cell: tuple[float, float, float, float],
        tags: tuple[str, ...],
    ) -> tuple[Prism, ...]:
        pieces: list[Prism] = []
        for polygon in self._polygon_parts(geometry):
            if polygon.area <= self._settings.min_triangle_area_mm2:
                continue
            points = tuple((float(x), float(y)) for x, y in list(polygon.exterior.coords)[:-1])
            if len(points) < 3:
                continue
            if len(points) == 3:
                kind = PrismKind.TRI
            elif len(points) == 4:
                kind = PrismKind.QUAD
            else:
                kind = PrismKind.POLY
            pieces.append(
                Prism(
                    base=points,
                    z0=z0,
                    z1=z1,
                    kind=kind,
                    source_cell=source_cell,
                    tags=tags,
                )
            )
        return tuple(pieces)

    def _cut_prism(self, prism: Prism, swept: Polygon) -> tuple[Prism, ...]:
        base = prism.xy_polygon
        if base.is_empty or not base.intersects(swept):
            return (prism,)
        inside = base.intersection(swept)
        outside = base.difference(swept)
        pieces: list[Prism] = []
        pieces.extend(
            self._prism_parts(
                outside,
                z0=prism.z0,
                z1=prism.z1,
                source_cell=prism.source_cell,
                tags=prism.tags,
            )
        )
        # Inside the swept footprint the whole layer is removed. With fine Z
        # layers this is a layer-wise boolean, not a per-prism z1 approximation.
        _ = inside
        return tuple(pieces)

    def apply_move(self, move: Move, tool: ToolProfile) -> RemovalDelta:
        if not move.is_cutting:
            return RemovalDelta(metadata=(("reason", "non-cutting"),))
        tip_z = min(move.start[2], move.end[2])
        new_layers: list[PrismLayer] = []
        before_volume = sum(layer.volume for layer in self._layers)
        removed_elements = 0
        added_elements = 0
        for layer in self._layers:
            # The mesh Z levels include every tool-tip Z, so this is a clean
            # layer boundary. Layers below the tip stay; layers above are cut.
            if layer.z0 < tip_z - 1e-7:
                new_layers.append(layer)
                continue
            effective_radius = self._effective_radius(tool, tip_z, layer.z1)
            if effective_radius <= 1e-9:
                new_layers.append(layer)
                continue
            swept = self._swept_polygon(move, effective_radius)
            new_prisms: list[Prism] = []
            for prism in layer.prisms:
                pieces = self._cut_prism(prism, swept)
                removed_elements += 1 if not pieces else 0
                added_elements += max(0, len(pieces) - 1)
                new_prisms.extend(pieces)
            new_layers.append(
                PrismLayer(
                    z0=layer.z0,
                    z1=layer.z1,
                    prisms=tuple(new_prisms),
                    deleted_cells=layer.deleted_cells + removed_elements,
                    boundary_cells=layer.boundary_cells,
                    full_cells=layer.full_cells,
                    warnings=layer.warnings,
                )
            )
        self._layers = tuple(new_layers)
        after_volume = sum(layer.volume for layer in self._layers)
        removed = max(0.0, before_volume - after_volume)
        self._removed_volume += removed
        return RemovalDelta(
            removed_volume_mm3=removed,
            changed=removed > 0.0,
            metadata=(
                ("tip_z_mm", tip_z),
                ("tool_radius_mm", tool.footprint_radius_mm()),
                ("removed_prisms", removed_elements),
                ("added_prisms", added_elements),
            ),
        )

    def _material_at(self, x: float, y: float, z: float) -> bool:
        point = Point(x, y)
        for layer in self._layers:
            if not (layer.z0 - 1e-9 <= z <= layer.z1 + 1e-9):
                continue
            if any(prism.xy_polygon.covers(point) for prism in layer.prisms):
                return True
        return False

    def rest_state(self, target_z_mm: float) -> RestState:
        regions: list[RestRegion] = []
        excess_volume = 0.0
        for layer in self._layers:
            if layer.z1 <= target_z_mm + 1e-9:
                continue
            above = layer.z1 - max(layer.z0, target_z_mm)
            volume = sum(prism.area * above for prism in layer.prisms)
            if volume <= 0.0:
                continue
            excess_volume += volume
            points = [point for prism in layer.prisms for point in prism.base]
            if not points:
                continue
            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            regions.append(
                RestRegion(
                    bbox_min=(min(xs), min(ys), max(layer.z0, target_z_mm)),
                    bbox_max=(max(xs), max(ys), layer.z1),
                    volume_mm3=volume,
                    max_excess_mm=layer.z1 - max(layer.z0, target_z_mm),
                )
            )
        regions.sort(key=lambda region: (-region.volume_mm3, region.bbox_min))
        return RestState(
            target_z_mm=target_z_mm,
            excess_volume_mm3=excess_volume,
            regions=tuple(regions),
            warnings=("rest material remains above target",) if regions else (),
            metadata=(("layers", len(self._layers)),),
        )

    def engagement_at(self, point: tuple[float, float, float], tool: ToolProfile) -> EngagementSample:
        radius = tool.footprint_radius_mm()
        tip_z = point[2]
        disc = Point(point[0], point[1]).buffer(radius, quad_segs=16)
        layer = next(
            (layer for layer in self._layers if layer.z0 - 1e-9 <= tip_z < layer.z1 - 1e-9),
            None,
        )
        if layer is None:
            return EngagementSample(point, 0.0, 0.0, 0.0, 0.0)
        polygons = [prism.xy_polygon for prism in layer.prisms if prism.xy_polygon.intersects(disc)]
        if not polygons:
            return EngagementSample(point, 0.0, 0.0, 0.0, 0.0)
        material_area = float(unary_union(polygons).intersection(disc).area)
        disc_area = math.pi * radius * radius
        return EngagementSample(
            point=point,
            radial_fraction=min(1.0, material_area / disc_area),
            axial_engagement_mm=max(0.0, layer.z1 - tip_z),
            mean_material_height_mm=layer.z1,
            material_area_mm2=material_area,
        )

    def collision_checks(
        self,
        move: Move,
        tool: ToolProfile,
        move_index: int = 0,
    ) -> tuple[CollisionIssue, ...]:
        issues: list[CollisionIssue] = []
        bottom = self._bounds.bottom_z
        if min(move.start[2], move.end[2]) < bottom - 1e-7:
            issues.append(
                CollisionIssue(
                    CollisionKind.TIP_BELOW_STOCK,
                    move_index,
                    move.start if move.start[2] < move.end[2] else move.end,
                    "tool tip is below the stock bottom",
                )
            )
        if move.kind is MotionKind.PLUNGE and not tool.plunge_capable:
            issues.append(
                CollisionIssue(
                    CollisionKind.PLUNGE_WITHOUT_CAPABILITY,
                    move_index,
                    move.start,
                    "plunge requested with a tool that is not declared plunge-capable",
                )
            )
        radius = tool.footprint_radius_mm()
        for point in (move.start, move.end):
            if not self._bounds.contains_xy(point[0], point[1], radius):
                issues.append(
                    CollisionIssue(
                        CollisionKind.TOOL_OUTSIDE_STOCK,
                        move_index,
                        point,
                        "tool footprint extends outside the stock XY bounds",
                    )
                )
                break
        if move.kind in {MotionKind.RAPID, MotionKind.RETRACT}:
            samples = 8
            for index in range(samples + 1):
                t = index / samples
                x = move.start[0] + (move.end[0] - move.start[0]) * t
                y = move.start[1] + (move.end[1] - move.start[1]) * t
                z = move.start[2] + (move.end[2] - move.start[2]) * t
                if self._material_at(x, y, z):
                    issues.append(
                        CollisionIssue(
                            CollisionKind.RAPID_THROUGH_MATERIAL,
                            move_index,
                            (x, y, z),
                            "rapid passes through mesh material",
                        )
                    )
                    break
        return tuple(issues)

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        for layer in self._layers:
            digest.update(
                repr(
                    (
                        layer.z0,
                        layer.z1,
                        tuple(
                            (
                                prism.kind.value,
                                prism.base,
                                prism.z0,
                                prism.z1,
                                prism.tags,
                            )
                            for prism in layer.prisms
                        ),
                    )
                ).encode("utf-8")
            )
        return digest.hexdigest()

    def snapshot(self) -> PrismMeshSnapshot:
        return PrismMeshSnapshot(
            bounds=self._bounds,
            settings=self._settings,
            layers=self._layers,
            warnings=self._warnings,
            stats=self._stats,
        )

    def volume_mm3(self) -> float:
        return sum(layer.volume for layer in self._layers)


__all__ = ["PrismMeshBackend"]
