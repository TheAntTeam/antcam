"""SDF material backend: the verification engine behind ADR-003.

The `heightfield` backend answers 2.5D questions exactly and cheaply. This one keeps the material as a
**3-D signed distance grid** (`simulation/sdf3d.py`), so it can also answer what a Z-map cannot:
undercuts, vertical walls with their real volume, gouges measured against the design part
(`simulation/part_sdf.py`), and interference of the *non-cutting* part of the tool
(`simulation/holder.py`).

Same contract as every backend (`SimulationBackend`), so `simulate()` and the UI do not care which one
is behind it. What it does per method:

| method | how |
|---|---|
| `apply_move` | exact swept volume of the move (`carve_segments`), removed volume from the voxel count |
| `rest_state` | material above a target plane, connected regions (`sdf_metrics.rest_state`) |
| `engagement_at` | polar sampling of the disc plus vertical columns (`sdf_metrics.engagement_at`) |
| `collision_checks` | tip/plunge/rapid checks on the field, plus shank and holder interference (C1) |
| `fingerprint` | sha256 of the field and the settings |
| `snapshot` | a frozen copy of the field that renders through marching cubes |

Two engines hold the same field. Up to ``SdfSettings.narrow_band_min_cells`` the grid is dense
(`sdf3d.SdfGrid`, one float32 per cell). Above it — and whenever ``narrow_band`` is set — the field
lives in bricks (`banded.BandedGrid`): *solid* stock costs nothing, only the band around the machined
surface is allocated, and the whole thing fits where the dense field would not (the flange at 0,05 mm:
206 MB instead of 4,9 GB). The numbers are the same inside the band, because both engines carve through
the same ``sdf3d.carve_cell_box`` and the same CSG (``tests/test_banded.py`` checks the parity). What
changes is the memory and two things that need a dense array by nature — a snapshot for rendering
(marching cubes) and the precise distance transform (clearance in millimetres) — which the narrow-band
engine materializes on demand up to ``DENSE_MATERIALIZE_MAX_BYTES`` and refuses beyond that, instead of
silently taking gigabytes.

Accuracy: the field's zero level is good to about half a voxel, which is the honest resolution of the
representation. Volume deltas measured against the analytic sweep are within 0.2 % at 0.1 mm.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from antcam_rc4.simulation.banded import BandedGrid
from antcam_rc4.simulation.contracts import (
    BackendCapabilities,
    CollisionIssue,
    CollisionKind,
    EngagementSample,
    MotionKind,
    Move,
    RemovalDelta,
    RestState,
    StockBounds,
)
from antcam_rc4.simulation.holder import HolderProfile, check_assembly
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.pyramid import PyramidGrid
from antcam_rc4.simulation.sdf3d import (
    DenseField,
    SdfGrid,
    carve_segments,
    grid_mapping,
    material_distance_sampler,
)
from antcam_rc4.simulation.sdf_metrics import engagement_at, rest_state, rest_state_bricked

__all__ = ["DENSE_BUDGET_MB_DEFAULT", "SdfBackend", "SdfSettings", "SdfSnapshot"]

#: Default for ``SdfSettings.dense_budget_mb``: the largest dense copy the narrow-band engine will
#: materialize on demand (snapshot, rest map, distance transform). Above it the array would be the very
#: thing the narrow band exists to avoid, so the call fails with a message that names the knob instead
#: of quietly eating the machine.
DENSE_BUDGET_MB_DEFAULT = 512.0


@dataclass(frozen=True, slots=True)
class SdfSettings:
    """Grid and policy of the SDF backend.

    ``holder`` is the assembly above the flutes (C1); when it is set, every move is checked for
    interference of the non-cutting part, with the clearances decided for the setup.

    A clearance in millimetres needs a distance *to the material*, which the carved field only bounds:
    three sources, in order of preference — ``precise_distance`` (distance transform of the whole
    field, exact, two Euclidean transforms per move, needs the field in memory), ``local_refine``
    (exact distance transform in a box around the handful of samples whose clearance is at stake,
    default), and finally the plain field (sign exact, magnitude a lower bound: conservative).
    """

    resolution_mm: float = 0.5
    chunk_mm: float = 1.0
    margin_mm: float | None = None
    holder: HolderProfile | None = None
    shank_clearance_mm: float = 0.0
    holder_clearance_mm: float = 0.5
    precise_distance: bool = True
    bottom_clearance_mm: float = 0.0
    tolerance_mm: float = 0.0  # noise band for the metrics; the field's sign is exact, so 0 is fine
    narrow_band: bool | None = None  # None: decide from the grid size (see narrow_band_min_cells)
    band_block: int = 8  # brick size of the narrow-band engine, in cells
    band_levels: int = 3  # coarse levels above level 0 (0 = single band, exact only in band)
    narrow_band_min_cells: int = 32_000_000  # 128 MB of dense field: above it, bricks by default
    dense_budget_mb: float = DENSE_BUDGET_MB_DEFAULT  # dense copy a bricked field may materialize
    local_refine: bool = True  # exact local distance transform for the samples the clearance decides

    def __post_init__(self) -> None:
        if self.resolution_mm <= 0.0:
            raise ValueError("resolution_mm must be positive")
        if self.chunk_mm <= 0.0:
            raise ValueError("chunk_mm must be positive")
        if self.band_block < 2:
            raise ValueError("band_block must be at least 2 cells")
        if self.band_levels < 0:
            raise ValueError("band_levels must not be negative")
        if self.narrow_band_min_cells < 0:
            raise ValueError("narrow_band_min_cells must not be negative")
        if self.dense_budget_mb <= 0.0:
            raise ValueError("dense_budget_mb must be positive")

    def to_dict(self) -> dict[str, Any]:
        values = asdict(self)
        values["holder"] = None if self.holder is None else asdict(self.holder)
        return values


@dataclass(frozen=True, slots=True)
class SdfSnapshot:
    """Frozen copy of the material field, with what the viewers need to mesh it.

    ``values`` is the field as one array when the backend could afford it. A narrow-band field too large
    for that leaves ``values`` empty and carries the bricked grid instead: the mesh then comes from
    `render.sdf_bricks_to_mesh`, which produces the same surface from the bricks (plan point 3).
    """

    bounds: StockBounds
    resolution_mm: float
    min_corner: tuple[float, float, float]
    values: np.ndarray | None
    warnings: tuple[str, ...] = ()
    grid: Any = None

    @property
    def element_count(self) -> int:
        """Cells of the field: the SDF's "elements", what the other snapshots report as cell count.

        `render.make_scene` asks every snapshot for it; without it the product's playback panel could
        not draw an SDF snapshot at all (the dense grid used to be reachable only through its viewer).
        """
        if self.values is not None:
            return int(self.values.size)
        if self.grid is not None:
            return int(self.grid.nx * self.grid.ny * self.grid.nz)
        return 0

    def render_meshes(self):
        from antcam_rc4.simulation.render import sdf_bricks_to_mesh, sdf_values_to_mesh

        if self.grid is not None:
            return (sdf_bricks_to_mesh(self.grid, name="stock"),)
        if self.values is None:
            raise ValueError("snapshot has neither values nor a grid: nothing to mesh")
        return (
            sdf_values_to_mesh(
                self.values,
                self.min_corner,
                self.resolution_mm,
                self.bounds,
                name="stock",
            ),
        )


def _sample_local_field(
    field: np.ndarray,
    low: tuple[int, int, int],
    resolution: float,
    origin: np.ndarray,
    points: np.ndarray,
) -> np.ndarray:
    """Trilinear sample of a local distance field (``field`` covers cells starting at ``low``)."""
    coords = (points - origin) / resolution - 0.5 - np.asarray(low, dtype=np.float64)
    shape = np.array(field.shape, dtype=np.int64)
    base = np.floor(coords).astype(np.int64)
    frac = coords - base
    total = np.zeros(points.shape[0], dtype=np.float64)
    for corner_z in (0, 1):
        weight_z = frac[:, 2] if corner_z else 1.0 - frac[:, 2]
        for corner_y in (0, 1):
            weight_y = weight_z * (frac[:, 1] if corner_y else 1.0 - frac[:, 1])
            for corner_x in (0, 1):
                weight_x = weight_y * (frac[:, 0] if corner_x else 1.0 - frac[:, 0])
                index = np.clip(base + (corner_x, corner_y, corner_z), 0, shape - 1)
                total += weight_x * field[index[:, 0], index[:, 1], index[:, 2]]
    return total


class SdfBackend:
    """3-D signed distance material backend (verification)."""

    name = "sdf"

    def __init__(self, bounds: StockBounds, settings: SdfSettings | None = None) -> None:
        if bounds.top_z <= bounds.bottom_z:
            raise ValueError("stock top_z must be above bottom_z")
        self._bounds = bounds
        self._settings = settings or SdfSettings()
        self._grid = self._make_grid(bounds)
        self._removed_volume = 0.0
        self._cell_volume = self._grid.resolution_mm**3
        self._distance_sample = None
        self._dense_cache: np.ndarray | None = None
        self._refuse_unbounded_clearance()

    def _refuse_unbounded_clearance(self) -> None:
        """M0: a clearance in millimetres needs a field whose error is bounded (plan §2.1, §3).

        A single narrow band saturates outside its band (an air sample reads ``+band_mm`` whatever the
        real distance is) and the carved dense field's magnitude in air is the distance to the *tool*,
        not to the material. Both would answer a positive clearance with a number that has nothing to
        do with the truth — in the reproduced case 3 mm of free space read as 0,2 mm. Refuse instead of
        reporting an interference that does not exist or, worse, hiding one that does.
        """
        settings = self._settings
        clearance = float(settings.holder_clearance_mm)
        if settings.holder is None or clearance <= 0.0:
            return
        if settings.local_refine:
            # The sampler refines the samples the clearance actually decides, so neither a saturating
            # band nor an unbounded error can turn into a wrong answer.
            return
        bounded = self.narrow_band and settings.band_levels > 0
        if not bounded and not (not self.narrow_band and settings.precise_distance):
            raise ValueError(
                "a positive holder clearance needs a field with bounded error: set "
                f"SdfSettings.band_levels > 0 (pyramid, now {settings.band_levels}) for the narrow band, "
                "or precise_distance=True (dense distance transform), or drop the holder"
            )
        # The pyramid error grows with the distance it covers (it is relative, half a cell of the level
        # that answered), so a clearance can only be enforced if the error around it is a fraction of
        # the clearance itself. Otherwise the check would silently accept a fraction of what was asked.
        error = self._field_error_mm()
        if error > 0.5 * clearance:
            raise ValueError(
                f"the field answers this clearance with an error of {error:.3f} mm, more than half of "
                f"the {clearance:g} mm required: the check would flag only gross violations. Use a "
                "finer narrow-band top (more levels: SdfSettings.band_levels, memory grows with the "
                "top resolution), raise dense_budget_mb to afford a dense distance transform, or "
                "lower the clearance"
            )

    def _make_grid(self, bounds: StockBounds) -> SdfGrid | BandedGrid | PyramidGrid:
        """Dense or bricked field, from the settings and the size of the grid.

        The size comes from ``sdf3d.grid_mapping`` and not from a constructed dense grid: deciding
        whether the dense field is affordable by first allocating it would defeat the decision.
        """
        settings = self._settings
        if settings.narrow_band is False:
            return SdfGrid(bounds, settings.resolution_mm, settings.margin_mm)
        _, _, nx, ny, nz = grid_mapping(bounds, settings.resolution_mm, settings.margin_mm)
        if settings.narrow_band is None and nx * ny * nz <= settings.narrow_band_min_cells:
            return SdfGrid(bounds, settings.resolution_mm, settings.margin_mm)
        levels = self._band_levels_for(settings)
        if levels == 0:
            return BandedGrid(
                bounds,
                settings.resolution_mm,
                block=settings.band_block,
                margin_mm=settings.margin_mm,
            )
        return PyramidGrid(
            bounds,
            settings.resolution_mm,
            levels=levels,
            block=settings.band_block,
            margin_mm=settings.margin_mm,
        )

    def _band_levels_for(self, settings: SdfSettings) -> int:
        """Pyramid levels, capped so that the coarsest level is fine enough for the clearance asked.

        The pyramid error is relative: the top level answers a distance of ``c`` with an error of one
        top cell, so a ``c`` clearance needs ``resolution·2**levels <= c/2``. Fewer levels are finer
        and cost more memory (the top is a dense distance transform of a coarse grid), which is why the
        cap depends on the clearance instead of being a constant: an arbitrary deep pyramid would
        quietly enforce half of what was asked (`_refuse_unbounded_clearance`).
        """
        levels = max(0, int(settings.band_levels))
        clearance = float(settings.holder_clearance_mm)
        if settings.holder is None or clearance <= 0.0:
            return levels
        allowed = math.floor(math.log2(max(clearance / (2.0 * settings.resolution_mm), 1.0)))
        return max(0, min(levels, int(allowed)))

    @property
    def narrow_band(self) -> bool:
        """True when the field is held in bricks instead of a dense array."""
        return isinstance(self._grid, (BandedGrid, PyramidGrid))

    @classmethod
    def from_config(cls, bounds: StockBounds, config: dict[str, Any] | None = None) -> SdfBackend:
        return cls(bounds, SdfSettings(**(config or {})))

    # ------------------------------------------------------------------ contract
    @property
    def bounds(self) -> StockBounds:
        return self._bounds

    @property
    def capabilities(self) -> BackendCapabilities:
        grid = self._grid
        field_note = "dense field"
        if isinstance(grid, (BandedGrid, PyramidGrid)):
            field_note = (
                f"narrow band: {grid.allocated_bytes / 1e6:.0f} MB allocated, "
                f"distance saturates at {grid.band_mm:g} mm from the material"
                if isinstance(grid, BandedGrid)
                else f"narrow band pyramid: {grid.allocated_bytes / 1e6:.0f} MB allocated, "
                f"error {grid.error_at(self._settings.holder_clearance_mm):.3f} mm at the "
                f"{self._settings.holder_clearance_mm:g} mm clearance"
            )
            if not self._can_materialize():
                field_note += "; clearances use the carved field (no distance transform this large)"
        return BackendCapabilities(
            name=self.name,
            supports_vertical_walls=True,
            supports_inclined_surfaces=True,
            supports_undercut=True,
            supports_rest_map=True,
            supports_engagement=True,
            supports_snapshot=True,
            notes=(
                "3-D signed distance field; iso-surface accurate to about half a voxel",
                f"grid {self._grid.nx}x{self._grid.ny}x{self._grid.nz} at {self._grid.resolution_mm:g} mm",
                field_note,
                "shank/holder interference only when SdfSettings.holder is set",
            ),
        )

    @property
    def grid(self) -> SdfGrid | BandedGrid | PyramidGrid:
        """The material field itself (read-only by convention)."""
        return self._grid

    def apply_move(self, move: Move, tool: Any) -> RemovalDelta:
        if not isinstance(tool, RevolvedToolProfile):
            raise TypeError("the SDF backend needs a RevolvedToolProfile (it needs the tool body)")
        if not move.is_cutting or move.length_mm <= 1e-12:
            return RemovalDelta(removed_volume_mm3=0.0, changed=False)
        grid = self._grid
        if isinstance(grid, (BandedGrid, PyramidGrid)):
            # The bricked engines count the cells they turn from material to air while they are in
            # hand: a before/after scan of the field would be the very O(cells) cost we removed.
            grid.carve_segments([move], tool, chunk_mm=self._settings.chunk_mm)
            removed = grid.removed_cells * self._cell_volume
        else:
            before = self._volume()
            carve_segments(grid, [move], tool, chunk_mm=self._settings.chunk_mm)
            after = self._volume()
            removed = max(0.0, before - after)
        self._removed_volume += removed
        # Both the distance transform and the dense materialization are derived from the field: a
        # cached copy would answer with the material of the *previous* move (a clearance check would
        # then report material where the pocket already is).
        self._distance_sample = None
        self._dense_cache = None
        return RemovalDelta(
            removed_volume_mm3=removed,
            changed=removed > 0.0,
            metadata=(("primitives", int(math.ceil(move.length_mm / self._settings.chunk_mm))),),
        )

    def rest_state(self, target_z_mm: float) -> RestState:
        grid = self._grid
        if isinstance(grid, (BandedGrid, PyramidGrid)):
            # Point 2 of the narrow-band register: the rest map works on the brick lattice, so a fine
            # field does not need a dense copy for it (regions are connected through a brick).
            finest = grid.finest if isinstance(grid, PyramidGrid) else grid
            return rest_state_bricked(finest, target_z_mm=target_z_mm, tolerance_mm=self._tolerance())
        return rest_state(grid, target_z_mm=target_z_mm, tolerance_mm=self._tolerance())

    def engagement_at(self, point: tuple[float, float, float], tool: Any) -> EngagementSample:
        if not isinstance(tool, RevolvedToolProfile):
            raise TypeError("the SDF backend needs a RevolvedToolProfile")
        return engagement_at(self._grid, tool, point, tolerance_mm=self._tolerance())

    def collision_checks(self, move: Move, tool: Any, move_index: int = 0) -> tuple[CollisionIssue, ...]:
        issues: list[CollisionIssue] = []
        bottom = self._bounds.bottom_z
        clearance = self._settings.bottom_clearance_mm
        if min(move.start[2], move.end[2]) < bottom - clearance:
            issues.append(
                CollisionIssue(
                    kind=CollisionKind.TIP_BELOW_STOCK,
                    move_index=move_index,
                    point=move.start if move.start[2] < move.end[2] else move.end,
                    message="tool tip is below the stock bottom",
                )
            )
        if move.kind is MotionKind.PLUNGE and not getattr(tool, "plunge_capable", False):
            issues.append(
                CollisionIssue(
                    kind=CollisionKind.PLUNGE_WITHOUT_CAPABILITY,
                    move_index=move_index,
                    point=move.start,
                    message="plunge requested with a tool that is not declared plunge-capable",
                )
            )
        radius = float(tool.footprint_radius_mm())
        for point in (move.start, move.end):
            if not self._bounds.contains_xy(point[0], point[1], radius):
                issues.append(
                    CollisionIssue(
                        kind=CollisionKind.TOOL_OUTSIDE_STOCK,
                        move_index=move_index,
                        point=point,
                        message="tool footprint extends outside the stock XY bounds",
                    )
                )
                break
        if move.kind in {MotionKind.RAPID, MotionKind.RETRACT}:
            blocked = self._first_material_point(move, clearance)
            if blocked is not None:
                issues.append(
                    CollisionIssue(
                        kind=CollisionKind.RAPID_THROUGH_MATERIAL,
                        move_index=move_index,
                        point=blocked,
                        message="rapid passes through residual material",
                    )
                )
        issues.extend(self._assembly_checks(move, move_index))
        return tuple(issues)

    def volume_mm3(self) -> float:
        """Remaining material volume: the negative cells of the field.

        Part of the timeline's interface (`SimulationTimeline.build` asks every backend for it), and the
        natural public twin of the internal `_volume` the removal deltas already use.
        """
        return self._volume()

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        grid = self._grid
        if isinstance(grid, (BandedGrid, PyramidGrid)):
            digest.update(grid.fingerprint().encode("utf-8"))
        else:
            digest.update(np.asarray(grid.values, dtype=np.float32).tobytes())
        digest.update(repr((self._bounds, self._grid.resolution_mm, self._settings.to_dict())).encode("utf-8"))
        return digest.hexdigest()

    def snapshot(self) -> SdfSnapshot:
        return SdfSnapshot(
            bounds=self._bounds,
            resolution_mm=self._grid.resolution_mm,
            min_corner=(
                float(self._grid.min_corner[0]),
                float(self._grid.min_corner[1]),
                float(self._grid.min_corner[2]),
            ),
            values=None if self.narrow_band and not self._can_materialize() else self._dense_values().copy(),
            grid=(
                (self._grid.finest if isinstance(self._grid, PyramidGrid) else self._grid)
                if self.narrow_band and not self._can_materialize()
                else None
            ),
            warnings=(
                (
                    "narrow band: rendered from the bricks (no dense copy of the field)"
                    if not self._can_materialize()
                    else "narrow band: field materialized for rendering"
                ),
            )
            if self.narrow_band
            else (),
        )

    # ------------------------------------------------------------------ internals
    def _tolerance(self) -> float:
        # Metrics read the sign of the field, which is exact; a positive band would silently drop the
        # outermost layer of material (5 % of the rest volume at 0.1 mm), so the default is zero and a
        # caller that wants to ignore surface noise passes its own value.
        return float(self._settings.tolerance_mm)

    def _volume(self) -> float:
        grid = self._grid
        if isinstance(grid, (BandedGrid, PyramidGrid)):
            return float(grid.material_cells()) * self._cell_volume
        return float(np.count_nonzero(grid.values < 0.0)) * self._cell_volume

    def _field_error_mm(self) -> float:
        """Accuracy the field declares where the holder clearance is decided.

        With ``local_refine`` the samples that decide the clearance are answered exactly (or, where the
        refinement does not fit its budget, by a lower bound), so nothing is left to declare.
        """
        if self._settings.local_refine:
            return 0.0
        grid = self._grid
        clearance = float(self._settings.holder_clearance_mm)
        if isinstance(grid, (BandedGrid, PyramidGrid)):
            return float(grid.error_at(clearance))
        return 0.0

    def _dense_bytes(self) -> int:
        return int(self._grid.nx * self._grid.ny * self._grid.nz * 4)

    def _dense_limit_bytes(self) -> int:
        return int(self._settings.dense_budget_mb * 1e6)

    def _can_materialize(self) -> bool:
        """True when a dense copy of the field fits the budget (dense engine: always)."""
        if not self.narrow_band:
            return True
        return self._dense_bytes() <= self._dense_limit_bytes()

    def _dense_values(self) -> np.ndarray:
        """The field as one array, for the consumers that need all cells at once.

        Dense engine: the array itself. Narrow band: materialized on demand, but only when it fits
        ``DENSE_MATERIALIZE_MAX_BYTES`` — beyond that the caller is asking for the memory the narrow
        band exists to avoid, and gets an error that says so.
        """
        grid = self._grid
        if isinstance(grid, SdfGrid):
            return grid.values
        needed = self._dense_bytes()
        limit = self._dense_limit_bytes()
        if needed > limit:
            raise MemoryError(
                f"the field of this job is bricked (narrow band) and a dense copy would be "
                f"{needed / 1e6:.0f} MB > {limit / 1e6:.0f} MB (SdfSettings.dense_budget_mb): lower the "
                f"resolution, set narrow_band=False, or raise the budget"
            )
        if self._dense_cache is None:
            self._dense_cache = grid.values_dense()
        return self._dense_cache

    def _value_grid(self) -> SdfGrid | DenseField:
        """A grid exposing dense values, for the checks that are grid-wide (rest map, EDT)."""
        grid = self._grid
        if isinstance(grid, SdfGrid):
            return grid
        values = self._dense_values()
        view = DenseField(
            bounds=self._bounds,
            resolution_mm=self._grid.resolution_mm,
            margin_mm=self._grid.margin_mm,
            min_corner=(
                float(self._grid.min_corner[0]),
                float(self._grid.min_corner[1]),
                float(self._grid.min_corner[2]),
            ),
            nx=self._grid.nx,
            ny=self._grid.ny,
            nz=self._grid.nz,
            x=self._grid.x,
            y=self._grid.y,
            z=self._grid.z,
            values=values,
        )
        return view

    def _material_distance(self, move_step: float = 0.5):
        """Distance sampler for the assembly check: exact where the clearance is decided.

        Preference: the whole-field distance transform (exact, needs the field in memory), then the
        local refinement of the samples whose clearance is at stake, then the plain field.
        """
        if not self._settings.precise_distance and not self._settings.local_refine:
            # Bricked field too big for the transform: the carved field's magnitude is a lower bound,
            # which makes the clearance check conservative — and the note in `capabilities` says so.
            return self._grid.sample
        if self._settings.precise_distance and self._can_materialize():
            if self._distance_sample is None:
                self._distance_sample = material_distance_sampler(self._value_grid())
            return self._distance_sample
        if self._settings.local_refine:
            return self._refined_distance_sampler()
        return self._grid.sample

    def _grid_values_with_error(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Field values and their declared error: the pyramid reports both, the dense field neither."""
        grid = self._grid
        if isinstance(grid, PyramidGrid):
            return grid.sample_with_error(points)
        values = np.asarray(grid.sample(points), dtype=np.float64)
        return values, np.zeros_like(values)

    def _clearance_threshold_mm(self) -> float:
        """Largest positive clearance the assembly check will compare the field against."""
        return max(float(self._settings.holder_clearance_mm), float(self._settings.shank_clearance_mm), 0.0)

    def _refined_distance_sampler(self):
        """Sampler that answers exactly the samples the clearance decides, and bounds the others.

        Screening pass: the pyramid (or the plain field) gives ``value ± error``. A sample whose lower
        end already sits above the clearance needs nothing: it is certainly free. A sample certainly
        inside material needs nothing either: the check flags it on the sign. Everything in between —
        the uncertainty band around the threshold — is answered by a **dense distance transform of the
        exact sign field in a small box around it** (`_exact_distances`), which is exact to the field's
        own resolution and costs a box of `(2·radius)³` cells instead of the whole grid.
        """
        resolution = float(self._grid.resolution_mm)
        threshold = self._clearance_threshold_mm()

        def sample(points: np.ndarray) -> np.ndarray:
            pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
            values, errors = self._grid_values_with_error(pts)
            # Unrefined samples must never overstate the free space: the lower end of the interval.
            out = np.asarray(values, dtype=np.float64) - np.asarray(errors, dtype=np.float64)
            certainly_inside = values + errors < 0.0
            at_stake = (~certainly_inside) & (out < threshold + 2.0 * resolution)
            if not np.any(at_stake):
                return out
            index = np.flatnonzero(at_stake)
            refined = self._exact_distances(pts[index], radius=threshold + 3.0 * resolution)
            reached = np.isfinite(refined)
            # What the refinement could not reach keeps the lower bound: it can only be flagged, never
            # silently missed.
            out[index[reached]] = refined[reached]
            return out

        return sample

    def _exact_distances(self, points: np.ndarray, *, radius: float) -> np.ndarray:
        """Exact distance to the material, from a dense transform of the local sign field.

        The *sign* of the field is exact at every resolution (the band and the bricks are a partition of
        the material, `tests/test_banded.py`), so a box around the query points — expanded by ``radius``
        so no nearer material can be outside it, and padded with air where it leaves the grid — gives
        the true distance to the field's resolution. Points are grouped along their widest axis so a
        long move is refined in small boxes instead of one huge one.
        """
        from scipy import ndimage

        resolution = float(self._grid.resolution_mm)
        origin = np.asarray(self._grid.min_corner, dtype=np.float64)
        shape = np.array([self._grid.nx, self._grid.ny, self._grid.nz], dtype=np.int64)
        limit = self._refine_box_cells()
        result = np.full(points.shape[0], np.nan, dtype=np.float64)

        spread = points.max(axis=0) - points.min(axis=0)
        axis = int(np.argmax(spread))
        group_size = max(4.0 * radius, 8.0 * resolution)
        groups = np.floor((points[:, axis] - points[:, axis].min()) / group_size).astype(np.int64)
        order = np.argsort(groups, kind="stable")
        ordered_groups = groups[order]
        bounds = np.searchsorted(ordered_groups, np.unique(ordered_groups), side="left")
        ends = np.searchsorted(ordered_groups, np.unique(ordered_groups), side="right")

        for start, end in zip(bounds, ends, strict=True):
            index = order[start:end]
            chunk = points[index]
            low = np.maximum(np.floor((chunk.min(axis=0) - radius - origin) / resolution).astype(np.int64), 0)
            high = np.minimum(np.ceil((chunk.max(axis=0) + radius - origin) / resolution).astype(np.int64) + 1, shape)
            size = high - low
            if np.any(size <= 0):
                continue
            cells = int(size[0] * size[1] * size[2])
            if cells > limit:
                # Defensive: a group too large to transform stays on the lower bound (safe side: it can
                # only be flagged, never missed) instead of allocating the whole part again.
                result[index] = np.nan
                continue
            grid_cells = np.stack(
                np.meshgrid(
                    origin[0] + (np.arange(low[0], high[0]) + 0.5) * resolution,
                    origin[1] + (np.arange(low[1], high[1]) + 0.5) * resolution,
                    origin[2] + (np.arange(low[2], high[2]) + 0.5) * resolution,
                    indexing="ij",
                ),
                axis=-1,
            ).reshape(-1, 3)
            material = (np.asarray(self._grid.sample(grid_cells), dtype=np.float64) < 0.0).reshape(tuple(size))
            # Outside the grid is air: pad so a clipped box does not read the boundary as material.
            pad = np.zeros((3, 2), dtype=np.int64)
            for axis_index in range(3):
                if low[axis_index] == 0:
                    pad[axis_index, 0] = 1
                if high[axis_index] == shape[axis_index]:
                    pad[axis_index, 1] = 1
            material = np.pad(material, pad, constant_values=False)
            padded_low = (low[0] - pad[0, 0], low[1] - pad[1, 0], low[2] - pad[2, 0])
            outside = ndimage.distance_transform_edt(~material, sampling=resolution)
            inside = ndimage.distance_transform_edt(material, sampling=resolution)
            field = outside - inside
            result[index] = _sample_local_field(field, padded_low, resolution, origin, chunk)
        # Anything the refinement could not reach keeps the lower-bound screening value.
        return result

    def _refine_box_cells(self) -> int:
        """Cells one local refinement box may use (bounded by the dense budget)."""
        return max(64_000, int(self._dense_limit_bytes() // 32))

    def _assembly_checks(self, move: Move, move_index: int) -> tuple[CollisionIssue, ...]:
        holder = self._settings.holder
        if holder is None:
            return ()
        check = check_assembly(
            [move],
            holder,
            self._material_distance(move.length_mm),
            top_z=self._bounds.top_z,
            step_mm=self._settings.chunk_mm,
            margin_mm=0.5 * self._grid.resolution_mm,
            shank_clearance_mm=self._settings.shank_clearance_mm,
            holder_clearance_mm=self._settings.holder_clearance_mm,
            field_error_mm=self._field_error_mm(),
        )
        return tuple(
            CollisionIssue(
                kind=collision.kind,
                move_index=move_index,
                point=collision.point,
                message=collision.to_issue().message,
            )
            for collision in check.collisions
        )

    def _first_material_point(self, move: Move, clearance: float) -> tuple[float, float, float] | None:
        """First point of the move that is inside material (rapids must stay in air)."""
        step = self._grid.resolution_mm
        samples = max(2, int(math.ceil(move.length_mm / step)) + 1)
        t = np.linspace(0.0, 1.0, samples)
        points = np.column_stack(
            (
                move.start[0] + (move.end[0] - move.start[0]) * t,
                move.start[1] + (move.end[1] - move.start[1]) * t,
                move.start[2] + (move.end[2] - move.start[2]) * t,
            )
        )
        values = np.asarray(self._grid.sample(points), dtype=np.float64)
        blocked = np.flatnonzero(values < -clearance)
        if blocked.size == 0:
            return None
        index = int(blocked[0])
        return (float(points[index, 0]), float(points[index, 1]), float(points[index, 2]))
