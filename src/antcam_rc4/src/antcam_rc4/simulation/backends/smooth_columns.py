"""Adaptive local columns with a continuous top surface.

This backend is the production-facing counterpart of the smooth-top checks:

- full stock is covered by a coarse base mesh;
- only the stock-level cut envelope is refined;
- the top of each column is evaluated per vertex from the tool profile;
- moves update the top incrementally, with no Z layers and no shell.

The material mesh is simulation-only. It is not a B-rep.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import unary_union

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
from antcam_rc4.simulation.local_corridor import LocalCorridorSettings, build_local_corridor
from antcam_rc4.simulation.local_smooth import (
    SmoothColumn,
    SmoothMeshSnapshot,
    split_column_at_stock,
    stock_columns_from_mesh,
)


@dataclass(frozen=True, slots=True)
class SmoothColumnsSettings:
    base_cell_mm: float = 5.0
    fine_cell_mm: float = 0.4
    fine_margin_mm: float = 0.4
    quad_segs: int = 32
    max_cells: int = 250_000

    def __post_init__(self) -> None:
        if self.base_cell_mm <= 0.0 or self.fine_cell_mm <= 0.0:
            raise ValueError("cell sizes must be positive")
        if self.fine_cell_mm > self.base_cell_mm:
            raise ValueError("fine_cell_mm must not exceed base_cell_mm")
        if self.fine_margin_mm < 0.0:
            raise ValueError("fine_margin_mm must be non-negative")
        if self.max_cells < 1:
            raise ValueError("max_cells must be positive")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _cut_radius_at_stock(tool: ToolProfile, tip_z_mm: float, stock_top_z_mm: float) -> float:
    """Radius where the tool bottom reaches the stock top.

    This is the real cut envelope at the stock surface. It is smaller than the
    tool radius for ball and V tools, which is what makes local refinement
    adaptive instead of refining the whole tool footprint.
    """
    radius = float(tool.footprint_radius_mm())
    if radius <= 0.0:
        return 0.0
    samples = np.array([0.0, radius], dtype=np.float64)
    values = np.asarray(tool.bottom_z(tip_z_mm, samples, np.zeros_like(samples)), dtype=np.float64)
    if not np.isfinite(values).all():
        return radius
    if values[0] >= stock_top_z_mm - 1e-9:
        return 0.0
    if values[1] <= stock_top_z_mm + 1e-9:
        return radius
    low, high = 0.0, radius
    for _ in range(30):
        middle = (low + high) * 0.5
        value = float(tool.bottom_z(tip_z_mm, np.array([middle]), np.array([0.0]))[0])
        if value <= stock_top_z_mm:
            low = middle
        else:
            high = middle
    return low


def _distances_to_segment(xs: np.ndarray, ys: np.ndarray, move: Move) -> np.ndarray:
    ax, ay = move.start[0], move.start[1]
    bx, by = move.end[0], move.end[1]
    abx, aby = bx - ax, by - ay
    denominator = abx * abx + aby * aby
    if denominator <= 1e-18:
        return np.hypot(xs - ax, ys - ay)
    t = np.clip(((xs - ax) * abx + (ys - ay) * aby) / denominator, 0.0, 1.0)
    return np.hypot(xs - (ax + t * abx), ys - (ay + t * aby))


def _parts(geometry: Any) -> tuple[Polygon, ...]:
    if geometry is None or geometry.is_empty:
        return ()
    if geometry.geom_type == "Polygon":
        return (geometry,)
    result: list[Polygon] = []
    for part in getattr(geometry, "geoms", ()):
        result.extend(_parts(part))
    return tuple(result)


def _nearest_top(
    polygon: Polygon,
    old_top: tuple[tuple[float, float, float], ...],
    *,
    cap_z: float,
) -> tuple[tuple[float, float, float], ...]:
    old_map = {(round(x, 7), round(y, 7)): z for x, y, z in old_top}
    points = list(polygon.exterior.coords)[:-1]
    result: list[tuple[float, float, float]] = []
    for x, y in points:
        z = old_map.get((round(x, 7), round(y, 7)))
        if z is None:
            z = min(old_top, key=lambda item: (item[0] - x) ** 2 + (item[1] - y) ** 2)[2]
        result.append((x, y, min(z, cap_z)))
    return tuple(result)


class SmoothColumnsBackend:
    """Incremental full-stock column backend with continuous top Z."""

    name = "smooth_columns"

    def __init__(
        self,
        bounds: StockBounds,
        mesh,
        columns: tuple[SmoothColumn, ...],
        settings: SmoothColumnsSettings,
        *,
        stats: tuple[tuple[str, Any], ...] = (),
        warnings: tuple[str, ...] = (),
    ) -> None:
        self._bounds = bounds
        self._mesh = mesh
        self._columns = tuple(columns)
        self._settings = settings
        self._stats = tuple(stats)
        self._warnings = tuple(warnings)
        self._initial_volume = sum(column.volume_mm3 for column in self._columns)

    @classmethod
    def from_moves(
        cls,
        stock: StockBounds,
        moves: tuple[Move, ...] | list[Move],
        tool: ToolProfile,
        settings: SmoothColumnsSettings | None = None,
    ) -> SmoothColumnsBackend:
        settings = settings or SmoothColumnsSettings()
        moves = tuple(move for move in moves if move.is_cutting)
        segments = [
            [(move.start[0], move.start[1]), (move.end[0], move.end[1])]
            for move in moves
            if move.length_mm > 1e-12
        ]
        if segments:
            path = MultiLineString(segments)
        else:
            path = MultiLineString([[(stock.center_xy[0], stock.center_xy[1]), (stock.center_xy[0], stock.center_xy[1])]])  # noqa: E501
        cut_tip_z = min((min(move.start[2], move.end[2]) for move in moves), default=stock.top_z)
        cut_radius = 0.0
        cut_parts = []
        for move in moves:
            move_tip_z = min(move.start[2], move.end[2])
            radius = _cut_radius_at_stock(tool, move_tip_z, stock.top_z)
            cut_radius = max(cut_radius, radius)
            if radius <= 0.0:
                continue
            segment = LineString([(move.start[0], move.start[1]), (move.end[0], move.end[1])])
            cut_parts.append(segment.buffer(radius, quad_segs=settings.quad_segs))
        cut_region = unary_union(cut_parts) if cut_parts else None
        fine_region = (
            cut_region.buffer(settings.fine_margin_mm, quad_segs=settings.quad_segs)
            if cut_region is not None
            else None
        )
        # The corridor must cover the whole stock so the demo has a real stock
        # block. Outside the cut envelope the cells stay coarse.
        cover_margin = 2.0 * math.hypot(stock.width_x, stock.width_y) + tool.footprint_radius_mm()
        settings_local = LocalCorridorSettings(
            base_cell_mm=settings.base_cell_mm,
            min_cell_mm=settings.fine_cell_mm,
            fine_margin_mm=settings.fine_margin_mm,
            outer_margin_mm=cover_margin,
            max_cells=settings.max_cells,
            quad_segs=settings.quad_segs,
        )
        mesh = build_local_corridor(
            (stock.min_x, stock.min_y, stock.max_x, stock.max_y),
            path,
            tool.footprint_radius_mm(),
            settings_local,
            fine_region=fine_region,
        )
        columns = stock_columns_from_mesh(
            mesh,
            stock_top_z_mm=stock.top_z,
            stock_bottom_z_mm=stock.bottom_z,
            fast_volume=True,
            cut_region=cut_region,
        )
        return cls(
            stock,
            mesh,
            columns,
            settings,
            stats=(
                ("cells", len(mesh.cells)),
                ("fine_cells", mesh.fine_cells),
                ("cut_radius_mm", cut_radius),
                ("cut_tip_z_mm", cut_tip_z),
                ("path_length_mm", float(path.length)),
            ),
            warnings=(
                "smooth_columns uses an adaptive local mesh; outside the cut envelope the stock is coarse.",
            ),
        )

    @property
    def bounds(self) -> StockBounds:
        return self._bounds

    @property
    def settings(self) -> SmoothColumnsSettings:
        return self._settings

    @property
    def mesh(self):
        return self._mesh

    @property
    def columns(self) -> tuple[SmoothColumn, ...]:
        return self._columns

    @property
    def stats(self) -> tuple[tuple[str, Any], ...]:
        return self._stats

    @property
    def warnings(self) -> tuple[str, ...]:
        return self._warnings

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            name=self.name,
            supports_vertical_walls=False,
            supports_inclined_surfaces=True,
            supports_undercut=False,
            supports_rest_map=True,
            supports_engagement=True,
            notes=(
                "Full stock block with adaptive cut-envelope refinement.",
                "Continuous top surface; no Z layers.",
                "Flat tools still need a fine XY boundary for vertical walls.",
                "Simulation-only mesh; not a B-rep.",
            ),
        )

    def volume_mm3(self) -> float:
        return sum(column.volume_mm3 for column in self._columns)

    @property
    def removed_volume_mm3(self) -> float:
        return max(0.0, self._initial_volume - self.volume_mm3())

    def _cut_flat_columns(self, move: Move, tool: ToolProfile) -> tuple[tuple[SmoothColumn, ...], float, int]:
        """Flat tools have a real vertical wall at the swept XY boundary."""
        tip_z = min(move.start[2], move.end[2])
        radius = tool.footprint_radius_mm()
        swept = LineString([(move.start[0], move.start[1]), (move.end[0], move.end[1])]).buffer(
            radius + 1e-9,
            quad_segs=16,
        )
        sx0, sy0, sx1, sy1 = swept.bounds
        removed_volume = 0.0
        changed_columns = 0
        result: list[SmoothColumn] = []
        for column in self._columns:
            bx0, by0, bx1, by1 = column.bbox
            if bx1 < sx0 or bx0 > sx1 or by1 < sy0 or by0 > sy1:
                result.append(column)
                continue
            if column.polygon.disjoint(swept):
                result.append(column)
                continue
            before = column.volume_mm3
            inside = column.polygon.intersection(swept)
            outside = column.polygon.difference(swept)
            pieces: list[SmoothColumn] = []
            for part in _parts(inside):
                top = _nearest_top(part, column.top, cap_z=tip_z)
                if not top or max(point[2] for point in top) <= self._bounds.bottom_z + 1e-9:
                    continue
                pieces.append(
                    SmoothColumn(
                        part,
                        column.z0,
                        top,
                        column.source_cell,
                        "cut",
                        fast_volume=True,
                    )
                )
            for part in _parts(outside):
                top = _nearest_top(part, column.top, cap_z=self._bounds.top_z)
                if not top or max(point[2] for point in top) <= self._bounds.bottom_z + 1e-9:
                    continue
                kind = "cut" if min(point[2] for point in top) < self._bounds.top_z - 1e-9 else "stock"
                pieces.append(
                    SmoothColumn(
                        part,
                        column.z0,
                        top,
                        column.source_cell,
                        kind,
                        fast_volume=True,
                    )
                )
            if not pieces:
                changed_columns += 1
                removed_volume += before
                continue
            result.extend(pieces)
            changed_columns += 1
            after = sum(piece.volume_mm3 for piece in pieces)
            removed_volume += max(0.0, before - after)
        return tuple(result), removed_volume, changed_columns

    def _cut_columns(self, move: Move, tool: ToolProfile) -> tuple[tuple[SmoothColumn, ...], float, int]:
        if tool.kind == "flat":
            return self._cut_flat_columns(move, tool)
        tip_z = min(move.start[2], move.end[2])
        radius = tool.footprint_radius_mm()
        swept = LineString([(move.start[0], move.start[1]), (move.end[0], move.end[1])]).buffer(
            radius + 1e-9,
            quad_segs=16,
        )
        sx0, sy0, sx1, sy1 = swept.bounds
        removed_volume = 0.0
        changed_columns = 0
        result: list[SmoothColumn] = []
        for column in self._columns:
            bx0, by0, bx1, by1 = column.bbox
            if bx1 < sx0 or bx0 > sx1 or by1 < sy0 or by0 > sy1:
                result.append(column)
                continue
            if column.polygon.disjoint(swept):
                result.append(column)
                continue
            before = column.volume_mm3
            xs = np.fromiter((point[0] for point in column.top), dtype=np.float64)
            ys = np.fromiter((point[1] for point in column.top), dtype=np.float64)
            zs = np.fromiter((point[2] for point in column.top), dtype=np.float64)
            distances = _distances_to_segment(xs, ys, move)
            tool_z = np.asarray(tool.bottom_z(tip_z, distances, np.zeros_like(distances)), dtype=np.float64)
            new_z = np.where(np.isfinite(tool_z), np.minimum(zs, tool_z), zs)
            changed = bool(np.any(new_z < zs - 1e-10))
            if float(new_z.max(initial=self._bounds.bottom_z)) <= self._bounds.bottom_z + 1e-9:
                changed_columns += 1
                removed_volume += before
                continue
            if changed:
                changed_columns += 1
                new_top = tuple((float(x), float(y), float(z)) for x, y, z in zip(xs, ys, new_z, strict=True))
                updated = SmoothColumn(
                    column.polygon,
                    column.z0,
                    new_top,
                    column.source_cell,
                    "cut" if float(new_z.min()) < self._bounds.top_z - 1e-9 else "stock",
                    fast_volume=True,
                )
                pieces = split_column_at_stock(updated, self._bounds.top_z, fast_volume=True)
                result.extend(pieces)
                removed_volume += max(0.0, before - sum(piece.volume_mm3 for piece in pieces))
            else:
                result.append(column)
        return tuple(result), removed_volume, changed_columns

    def apply_move(self, move: Move, tool: ToolProfile) -> RemovalDelta:
        if not move.is_cutting:
            return RemovalDelta(metadata=(("reason", "non-cutting"),))
        self._columns, removed, changed = self._cut_columns(move, tool)
        return RemovalDelta(
            removed_volume_mm3=removed,
            changed=changed > 0,
            metadata=(
                ("columns_changed", changed),
                ("tip_z_mm", min(move.start[2], move.end[2])),
                ("tool_radius_mm", tool.footprint_radius_mm()),
            ),
        )

    def rest_state(self, target_z_mm: float) -> RestState:
        regions: list[RestRegion] = []
        excess = 0.0
        for column in self._columns:
            max_z = column.top_z_max
            if max_z <= target_z_mm + 1e-9:
                continue
            # Exact-ish excess from the top vertex average. Fine columns make
            # this approximation negligible for rest reporting.
            mean_top = sum(point[2] for point in column.top) / max(1, len(column.top))
            above = max(0.0, mean_top - target_z_mm)
            volume = column.area_mm2 * above
            if volume <= 0.0:
                continue
            excess += volume
            xs = [point[0] for point in column.top]
            ys = [point[1] for point in column.top]
            regions.append(
                RestRegion(
                    bbox_min=(min(xs), min(ys), target_z_mm),
                    bbox_max=(max(xs), max(ys), max_z),
                    volume_mm3=volume,
                    max_excess_mm=max(0.0, max_z - target_z_mm),
                    metadata=(("top_vertices", len(column.top)),),
                )
            )
        regions.sort(key=lambda region: (-region.volume_mm3, region.bbox_min))
        return RestState(
            target_z_mm=target_z_mm,
            excess_volume_mm3=excess,
            regions=tuple(regions),
            warnings=("rest material remains above target",) if regions else (),
            metadata=(("columns", len(self._columns)),),
        )

    def engagement_at(self, point: tuple[float, float, float], tool: ToolProfile) -> EngagementSample:
        disc = Point(point[0], point[1]).buffer(tool.footprint_radius_mm(), quad_segs=16)
        area = 0.0
        weighted = 0.0
        for column in self._columns:
            if column.polygon.disjoint(disc):
                continue
            overlap = column.polygon.intersection(disc).area
            if overlap <= 0.0:
                continue
            mean_top = sum(item[2] for item in column.top) / max(1, len(column.top))
            area += overlap
            weighted += overlap * mean_top
        if area <= 0.0:
            return EngagementSample(point, 0.0, 0.0, 0.0, 0.0)
        mean_height = weighted / area
        axial = max(0.0, mean_height - point[2])
        radial = min(1.0, area / max(disc.area, 1e-12))
        return EngagementSample(point, radial, axial, mean_height, area)

    def collision_checks(self, move: Move, tool: ToolProfile, move_index: int = 0) -> tuple[CollisionIssue, ...]:
        issues: list[CollisionIssue] = []
        if move.end[2] < self._bounds.bottom_z - 1e-9:
            issues.append(
                CollisionIssue(
                    CollisionKind.TIP_BELOW_STOCK,
                    move_index,
                    move.end,
                    "tool tip below stock bottom",
                )
            )
        if not move.is_cutting and move.kind == MotionKind.RAPID:
            x = (move.start[0] + move.end[0]) * 0.5
            y = (move.start[1] + move.end[1]) * 0.5
            z = (move.start[2] + move.end[2]) * 0.5
            point = Point(x, y)
            if any(column.polygon.covers(point) and column.top_z_max > z for column in self._columns):
                issues.append(
                    CollisionIssue(
                        CollisionKind.RAPID_THROUGH_MATERIAL,
                        move_index,
                        (x, y, z),
                        "rapid passes through material",
                    )
                )
        return tuple(issues)

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(self._bounds.__repr__().encode())
        digest.update(f"{len(self._columns)}:{self.volume_mm3():.6f}".encode())
        for column in self._columns:
            digest.update(column.polygon.wkb)
            digest.update(repr(column.top).encode())
        return digest.hexdigest()[:16]

    def snapshot(self) -> SmoothMeshSnapshot:
        return SmoothMeshSnapshot(
            bounds=self._bounds,
            settings=self._settings,
            columns=self._columns,
            stats=self._stats + (("volume_mm3", self.volume_mm3()),),
        )


__all__ = ["SmoothColumnsBackend", "SmoothColumnsSettings"]
