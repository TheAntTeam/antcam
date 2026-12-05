"""Regular-grid Z-map backend.

This is one implementation of ``SimulationBackend``. It makes no assumption
that a future backend is grid-based: the runner only sees the contracts.
"""

from __future__ import annotations

import hashlib
import math
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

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
    SimulationBackend,
    StockBounds,
    ToolProfile,
)


@dataclass(frozen=True, slots=True)
class HeightfieldSettings:
    resolution_mm: float = 0.25
    max_cells: int = 4_000_000
    margin_mm: float = 0.0
    min_resolution_mm: float = 0.02
    sample_step_factor: float = 0.5
    min_material_height_mm: float = 1e-4
    bottom_clearance_mm: float = 0.0

    def __post_init__(self) -> None:
        if self.resolution_mm <= 0.0:
            raise ValueError("resolution_mm must be positive")
        if self.max_cells < 1:
            raise ValueError("max_cells must be positive")
        if self.min_resolution_mm <= 0.0:
            raise ValueError("min_resolution_mm must be positive")
        if not 0.05 <= self.sample_step_factor <= 2.0:
            raise ValueError("sample_step_factor must be in [0.05, 2.0]")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class HeightfieldSnapshot:
    """Serializable material state for rendering or restarting."""

    bounds: StockBounds
    settings: HeightfieldSettings
    origin_xy: tuple[float, float]
    resolution_mm: float
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    inside: np.ndarray
    warnings: tuple[str, ...] = ()

    @property
    def element_count(self) -> int:
        return int(self.inside.sum())


class HeightfieldBackend:
    """Z-map material backend for 3-axis 2.5D simulation."""

    name = "heightfield"

    def __init__(self, bounds: StockBounds, settings: HeightfieldSettings | None = None) -> None:
        if bounds.top_z <= bounds.bottom_z:
            raise ValueError("stock top_z must be above bottom_z")
        self._bounds = bounds
        self._settings = settings or HeightfieldSettings()
        self._warnings: list[str] = []
        self._resolution, self._nx, self._ny = self._resolve_grid()
        self._origin = (bounds.min_x - self._settings.margin_mm, bounds.min_y - self._settings.margin_mm)
        self._x = self._origin[0] + (np.arange(self._nx, dtype=np.float64) + 0.5) * self._resolution
        self._y = self._origin[1] + (np.arange(self._ny, dtype=np.float64) + 0.5) * self._resolution
        self._inside = self._make_inside_mask()
        self._z = np.full((self._ny, self._nx), bounds.top_z, dtype=np.float32)
        self._z[~self._inside] = bounds.bottom_z
        self._cell_area = self._resolution * self._resolution
        self._initial_volume = self._volume()
        self._removed_volume = 0.0

    @classmethod
    def from_config(
        cls,
        bounds: StockBounds,
        config: dict[str, Any] | None = None,
    ) -> HeightfieldBackend:
        return cls(bounds, HeightfieldSettings(**(config or {})))

    @property
    def bounds(self) -> StockBounds:
        return self._bounds

    @property
    def settings(self) -> HeightfieldSettings:
        return self._settings

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            name=self.name,
            supports_vertical_walls=False,
            supports_inclined_surfaces=False,
            supports_undercut=False,
            supports_rest_map=True,
            supports_engagement=True,
            notes=(
                "One height per XY cell; vertical walls are represented as steep transitions.",
                "Inclined surfaces are approximated by the grid.",
                "No undercuts or multiple material columns per XY.",
            ),
        )

    @property
    def resolution_mm(self) -> float:
        return self._resolution

    @property
    def origin_xy(self) -> tuple[float, float]:
        return self._origin

    @property
    def shape(self) -> tuple[int, int]:
        return (self._ny, self._nx)

    @property
    def z(self) -> np.ndarray:
        return self._z

    @property
    def x(self) -> np.ndarray:
        return self._x

    @property
    def y(self) -> np.ndarray:
        return self._y

    @property
    def cell_area_mm2(self) -> float:
        return self._cell_area

    @property
    def warnings(self) -> tuple[str, ...]:
        return tuple(self._warnings)

    @property
    def removed_volume_mm3(self) -> float:
        return float(self._removed_volume)

    def _resolve_grid(self) -> tuple[float, int, int]:
        width = self._bounds.width_x + 2.0 * self._settings.margin_mm
        height = self._bounds.width_y + 2.0 * self._settings.margin_mm
        if width <= 0.0 or height <= 0.0:
            raise ValueError("stock XY extent must be positive")
        resolution = max(self._settings.resolution_mm, self._settings.min_resolution_mm)
        nx = max(1, int(math.ceil(width / resolution)))
        ny = max(1, int(math.ceil(height / resolution)))
        if nx * ny > self._settings.max_cells:
            resolution = max(resolution, math.sqrt(width * height / self._settings.max_cells))
            # ceil() can still exceed max_cells by one row/column; grow slightly.
            for _ in range(32):
                nx = max(1, int(math.ceil(width / resolution)))
                ny = max(1, int(math.ceil(height / resolution)))
                if nx * ny <= self._settings.max_cells:
                    break
                resolution *= 1.01
            self._warnings.append(
                f"resolution clamped to {resolution:.6f} mm to keep {nx * ny} cells <= {self._settings.max_cells}"
            )
        return resolution, nx, ny

    def _make_inside_mask(self) -> np.ndarray:
        xx, yy = np.meshgrid(self._x, self._y)
        tol = self._resolution * 1e-6
        return (
            (xx >= self._bounds.min_x - tol)
            & (xx <= self._bounds.max_x + tol)
            & (yy >= self._bounds.min_y - tol)
            & (yy <= self._bounds.max_y + tol)
        )

    def _volume(self) -> float:
        height = np.maximum(0.0, self._z - self._bounds.bottom_z)
        return float(height.sum(dtype=np.float64) * self._cell_area)

    def _window(
        self,
        cx: float,
        cy: float,
        radius: float,
    ) -> tuple[slice, slice, np.ndarray, np.ndarray] | None:
        ix0 = max(0, int(math.floor((cx - radius - self._origin[0]) / self._resolution)))
        ix1 = min(self._nx, int(math.ceil((cx + radius - self._origin[0]) / self._resolution)))
        iy0 = max(0, int(math.floor((cy - radius - self._origin[1]) / self._resolution)))
        iy1 = min(self._ny, int(math.ceil((cy + radius - self._origin[1]) / self._resolution)))
        if ix0 >= ix1 or iy0 >= iy1:
            return None
        xx, yy = np.meshgrid(self._x[ix0:ix1], self._y[iy0:iy1])
        return slice(iy0, iy1), slice(ix0, ix1), xx, yy

    def _window_box(
        self,
        min_x: float,
        min_y: float,
        max_x: float,
        max_y: float,
    ) -> tuple[slice, slice, np.ndarray, np.ndarray] | None:
        ix0 = max(0, int(math.floor((min_x - self._origin[0]) / self._resolution)))
        ix1 = min(self._nx, int(math.ceil((max_x - self._origin[0]) / self._resolution)))
        iy0 = max(0, int(math.floor((min_y - self._origin[1]) / self._resolution)))
        iy1 = min(self._ny, int(math.ceil((max_y - self._origin[1]) / self._resolution)))
        if ix0 >= ix1 or iy0 >= iy1:
            return None
        xx, yy = np.meshgrid(self._x[ix0:ix1], self._y[iy0:iy1])
        return slice(iy0, iy1), slice(ix0, ix1), xx, yy

    def _cut_swept_segment(
        self,
        start: tuple[float, float, float],
        end: tuple[float, float, float],
        tip_z: float,
        tool: ToolProfile,
    ) -> float:
        """Remove the swept volume of a straight XY segment at constant Z.

        For an axisymmetric and monotone tool profile, the closest point on the
        segment gives the lowest cutter surface at each cell. This avoids
        sampling a long raster pass cell by cell.
        """
        radius = tool.footprint_radius_mm()
        window = self._window_box(
            min(start[0], end[0]) - radius,
            min(start[1], end[1]) - radius,
            max(start[0], end[0]) + radius,
            max(start[1], end[1]) + radius,
        )
        if window is None:
            return 0.0
        ys, xs, xx, yy = window
        ax, ay = start[0], start[1]
        abx, aby = end[0] - ax, end[1] - ay
        denominator = abx * abx + aby * aby
        if denominator <= 1e-18:
            dx = xx - ax
            dy = yy - ay
        else:
            t = np.clip(((xx - ax) * abx + (yy - ay) * aby) / denominator, 0.0, 1.0)
            dx = xx - (ax + t * abx)
            dy = yy - (ay + t * aby)
        zb = tool.bottom_z(tip_z, dx, dy)
        target = self._z[ys, xs]
        inside = self._inside[ys, xs]
        valid = np.isfinite(zb) & (zb < target) & inside
        if not np.any(valid):
            return 0.0
        before = target[valid].astype(np.float64)
        target[valid] = np.maximum(zb[valid], self._bounds.bottom_z).astype(np.float32)
        return float((before - target[valid].astype(np.float64)).sum() * self._cell_area)

    def _cut_at(self, cx: float, cy: float, tip_z: float, tool: ToolProfile) -> float:
        radius = tool.footprint_radius_mm()
        window = self._window(cx, cy, radius)
        if window is None:
            return 0.0
        ys, xs, xx, yy = window
        target = self._z[ys, xs]
        inside = self._inside[ys, xs]
        zb = tool.bottom_z(tip_z, xx - cx, yy - cy)
        valid = np.isfinite(zb) & (zb < target) & inside
        if not np.any(valid):
            return 0.0
        before = target[valid].astype(np.float64)
        target[valid] = np.maximum(zb[valid], self._bounds.bottom_z).astype(np.float32)
        return float((before - target[valid].astype(np.float64)).sum() * self._cell_area)

    def apply_move(self, move: Move, tool: ToolProfile) -> RemovalDelta:
        if not move.is_cutting:
            return RemovalDelta(metadata=(("reason", "non-cutting"),))
        if move.length_mm <= 1e-12:
            return RemovalDelta(metadata=(("reason", "zero-length"),))
        constant_z = abs(move.end[2] - move.start[2]) <= 1e-9
        if constant_z:
            removed = self._cut_swept_segment(move.start, move.end, move.start[2], tool)
            mode = "swept_segment"
            samples = 1
        else:
            step = max(self._resolution * self._settings.sample_step_factor, 1e-6)
            samples = max(2, int(math.ceil(move.length_mm / step)))
            removed = 0.0
            for index in range(samples + 1):
                t = index / samples
                x = move.start[0] + (move.end[0] - move.start[0]) * t
                y = move.start[1] + (move.end[1] - move.start[1]) * t
                z = move.start[2] + (move.end[2] - move.start[2]) * t
                removed += self._cut_at(x, y, z, tool)
            mode = "sampled_3d"
        self._removed_volume += removed
        return RemovalDelta(
            removed_volume_mm3=removed,
            changed=removed > 0.0,
            metadata=(
                ("mode", mode),
                ("samples", samples),
                ("tool_radius_mm", tool.footprint_radius_mm()),
                ("min_z_mm", float(self._z.min())),
                ("max_z_mm", float(self._z.max())),
            ),
        )

    def height_at(self, x: float, y: float) -> float:
        ix = int(math.floor((x - self._origin[0]) / self._resolution))
        iy = int(math.floor((y - self._origin[1]) / self._resolution))
        if 0 <= ix < self._nx and 0 <= iy < self._ny:
            return float(self._z[iy, ix])
        return self._bounds.bottom_z

    def rest_state(self, target_z_mm: float) -> RestState:
        tolerance = self._settings.min_material_height_mm
        mask = (self._z > target_z_mm + tolerance) & self._inside
        excess = np.where(mask, self._z - target_z_mm, 0.0)
        regions = self._connected_regions(mask, excess, target_z_mm)
        return RestState(
            target_z_mm=target_z_mm,
            excess_volume_mm3=float(excess.sum(dtype=np.float64) * self._cell_area),
            regions=regions,
            warnings=("rest material remains above target",) if regions else (),
            metadata=(("cell_count", int(mask.sum())),),
        )

    def _connected_regions(
        self,
        mask: np.ndarray,
        excess: np.ndarray,
        target_z: float,
    ) -> tuple[RestRegion, ...]:
        visited = np.zeros_like(mask, dtype=bool)
        regions: list[RestRegion] = []
        for j, i in zip(*np.nonzero(mask), strict=False):
            if visited[j, i]:
                continue
            queue: deque[tuple[int, int]] = deque([(int(j), int(i))])
            visited[j, i] = True
            cells = 0
            volume = 0.0
            min_i = max_i = int(i)
            min_j = max_j = int(j)
            max_excess = 0.0
            while queue:
                cj, ci = queue.popleft()
                cells += 1
                min_i = min(min_i, ci)
                max_i = max(max_i, ci)
                min_j = min(min_j, cj)
                max_j = max(max_j, cj)
                max_excess = max(max_excess, float(excess[cj, ci]))
                volume += float(excess[cj, ci])
                for nj, ni in ((cj - 1, ci), (cj + 1, ci), (cj, ci - 1), (cj, ci + 1)):
                    if 0 <= nj < self._ny and 0 <= ni < self._nx and mask[nj, ni] and not visited[nj, ni]:
                        visited[nj, ni] = True
                        queue.append((nj, ni))
            half = self._resolution * 0.5
            regions.append(
                RestRegion(
                    bbox_min=(
                        float(self._x[min_i] - half),
                        float(self._y[min_j] - half),
                        target_z,
                    ),
                    bbox_max=(
                        float(self._x[max_i] + half),
                        float(self._y[max_j] + half),
                        target_z + max_excess,
                    ),
                    volume_mm3=float(volume * self._cell_area),
                    max_excess_mm=max_excess,
                    metadata=(("cells", cells),),
                )
            )
        regions.sort(key=lambda region: (-region.volume_mm3, region.bbox_min))
        return tuple(regions)

    def engagement_at(self, point: tuple[float, float, float], tool: ToolProfile) -> EngagementSample:
        radius = tool.footprint_radius_mm()
        tip_z = point[2]
        window = self._window(point[0], point[1], radius)
        if window is None:
            return EngagementSample(point, 0.0, 0.0, 0.0, 0.0)
        ys, xs, xx, yy = window
        z_local = self._z[ys, xs]
        inside = self._inside[ys, xs]
        radial = np.hypot(xx - point[0], yy - point[1])
        material = (
            (radial <= radius) & inside & (z_local > self._bounds.bottom_z + self._settings.min_material_height_mm)
        )
        material_area = float(material.sum() * self._cell_area)
        disc_area = math.pi * radius * radius
        if material_area <= 0.0:
            return EngagementSample(point, 0.0, 0.0, 0.0, 0.0)
        heights = z_local[material].astype(np.float64)
        return EngagementSample(
            point=point,
            radial_fraction=min(1.0, material_area / disc_area),
            axial_engagement_mm=float(max(0.0, heights.max() - tip_z)),
            mean_material_height_mm=float(heights.mean()),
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
        if min(move.start[2], move.end[2]) < bottom - self._settings.bottom_clearance_mm:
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
            # A Z-map cannot resolve the surface below its own cell: claiming a sub-cell gouge reports the
            # grid, not the process. A rapid is "through material" only above one cell of clearance.
            tolerance = max(self._settings.bottom_clearance_mm, self._resolution)
            samples = max(2, int(math.ceil(move.length_mm / max(self._resolution, 1e-6))))
            for index in range(samples + 1):
                t = index / samples
                x = move.start[0] + (move.end[0] - move.start[0]) * t
                y = move.start[1] + (move.end[1] - move.start[1]) * t
                z = move.start[2] + (move.end[2] - move.start[2]) * t
                if self._height_at_nearest(x, y) > z + tolerance:
                    issues.append(
                        CollisionIssue(
                            CollisionKind.RAPID_THROUGH_MATERIAL,
                            move_index,
                            (x, y, z),
                            "rapid passes through residual material",
                        )
                    )
                    break
        return tuple(issues)

    def _height_at_nearest(self, x: float, y: float) -> float:
        return self.height_at(x, y)

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(np.asarray(self._z, dtype=np.float32).tobytes())
        digest.update(repr((self._bounds, self._settings, self._resolution, self._origin)).encode("utf-8"))
        return digest.hexdigest()

    def snapshot(self) -> HeightfieldSnapshot:
        return HeightfieldSnapshot(
            bounds=self._bounds,
            settings=self._settings,
            origin_xy=self._origin,
            resolution_mm=self._resolution,
            x=self._x.copy(),
            y=self._y.copy(),
            z=self._z.copy(),
            inside=self._inside.copy(),
            warnings=tuple(self._warnings),
        )

    def volume_mm3(self) -> float:
        return self._volume()


__all__ = ["HeightfieldBackend", "HeightfieldSettings", "HeightfieldSnapshot", "SimulationBackend"]
