"""Pyramid of narrow-band fields: distances that stay tight far from the material (plan step "M1").

`banded.BandedGrid` is exact within two cells of the machined surface and *saturates* outside: in an air
brick the value is `+band_mm` whatever the real distance is. That is the right trade for rendering and
for every check that only reads the sign, but it is wrong for a clearance in millimetres — with the
saturated field a collet with 3 mm of real free space reads 0,2 mm and the assembly check reports an
interference that does not exist (`PLAN_SDF_NARROW_BAND.md` §2.1, reproduced).

This module is the answer the literature gives for the far field: a **hierarchy of bands**. Level ℓ is
the *same* `BandedGrid` at ``resolution_mm * 2**ℓ``, carved with the *same* moves through the *same*
geometry helpers, so the levels cannot drift from each other or from the dense engine. On top sits a
**dense coarse level with an exact Euclidean distance transform**, which is affordable because it is
tiny (41 k cells for the flange at 1,6 mm) and removes the saturation completely.

What the caller gets back is a value *plus the error of the level that produced it* (``±0,5·cell``),
which is what a conservative decision needs: "flag an interference only if even the most favourable
reading violates the clearance".

The error is **relative, not absolute**: level ℓ answers every distance up to one cell ``h_ℓ`` and is
wrong by at most ``0,5·h_ℓ``, so at the far end of its range the relative error is 50 %. That is
inherent to a geometric hierarchy (to resolve a distance ``d`` you need cells well below ``d``), and it
is why this engine is a *screen*: it certifies "certainly far" and "certainly inside the clearance" and
leaves a band of uncertainty around the threshold, which the caller resolves with a distance transform
or an exact local query (`PLAN_SDF_NARROW_BAND.md` §2.5, M4). The level for a point is chosen with a
rule that also protects continuity (``PLAN_SDF_NARROW_BAND.md`` §2.5):

    |value| <= band_ℓ / 2   ->  go one level finer

so a level switch always happens where the value is already of the finer scale: the trilinear blend
never crosses a jump of millimetres. That is the failure mode of ``PLAN_SDF_NEXT.md`` §3.5 (−14,75 mm
on a tangent shank), and the reason this rule exists.

Memory and time are what the plan measured on the flange at 0,05 mm: 158 MB instead of 116 MB (+36 %)
and 32 s instead of 26 s (+25 %), for an error that drops from "unbounded" to ≤ 0,2 mm out to 0,8 mm.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable

import numpy as np

from antcam_rc4.simulation.banded import BandedGrid
from antcam_rc4.simulation.contracts import Move, StockBounds
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.sdf3d import DenseField, material_distance_sampler

__all__ = ["PyramidGrid"]


class PyramidGrid:
    """The field as a stack of bands: exact near the surface, bounded error farther out."""

    def __init__(
        self,
        bounds: StockBounds,
        resolution_mm: float,
        *,
        levels: int = 3,
        block: int = 8,
        margin_mm: float | None = None,
    ) -> None:
        if levels < 0:
            raise ValueError("levels must not be negative")
        self.bounds = bounds
        self.resolution_mm = float(resolution_mm)
        self.levels = max(0, int(levels))
        base = BandedGrid(bounds, self.resolution_mm, block=block, margin_mm=margin_mm)
        self.margin_mm = base.margin_mm
        self.min_corner = base.min_corner
        self.nx, self.ny, self.nz = base.nx, base.ny, base.nz
        self.x, self.y, self.z = base.x, base.y, base.z
        self.band_mm = base.band_mm
        self.block = base.block
        #: Level 0 first: the finest band, the one the metrics read.
        self.levels_grids: tuple[BandedGrid, ...] = tuple(
            [base]
            + [
                BandedGrid(bounds, self.resolution_mm * 2**index, block=block, margin_mm=margin_mm)
                for index in range(1, self.levels + 1)
            ]
        )
        self._top_values = np.zeros(0, dtype=np.float32)
        self._top_sampler: Callable[[np.ndarray], np.ndarray] | None = None

    # ------------------------------------------------------------------ geometry of the levels

    @property
    def finest(self) -> BandedGrid:
        return self.levels_grids[0]

    @property
    def top_resolution_mm(self) -> float:
        return self.levels_grids[-1].resolution_mm

    def cell_error_mm(self, level: int) -> float:
        """Declared error of a level.

        A banded level stores exact values at cell centres and is blended trilinearly: half a cell.
        The top level is a distance transform of a coarse mask — each cell is material or air by its
        centre — so it carries a full cell (measured: 0,399 mm at 0,4 mm cells).
        """
        resolution = float(self.levels_grids[level].resolution_mm)
        return resolution if level == len(self.levels_grids) - 1 else 0.5 * resolution

    def error_at(self, clearance_mm: float) -> float:
        """Declared error exactly where a ``clearance_mm`` decision is taken.

        The descent rule stops at the finest level whose half band still reaches the clearance, i.e.
        ``|value| <= band_ℓ/2 = resolution·2**ℓ``. A point at distance ``c`` is therefore answered by
        level ``ceil(log2(c/resolution))`` (capped at the coarsest level), whose error is half its cell.
        """
        clearance = max(float(clearance_mm), self.resolution_mm * 1e-9)
        level = max(0, math.ceil(math.log2(clearance / self.resolution_mm)))
        level = min(level, len(self.levels_grids) - 1)
        # Cannot be better than the cell of the coarsest level available.
        return max(self.cell_error_mm(level), self.cell_error_mm(len(self.levels_grids) - 1))

    # ------------------------------------------------------------------ carving and accounting

    def carve_segments(
        self, moves: tuple[Move, ...] | list[Move], tool: RevolvedToolProfile, *, chunk_mm: float = 1.0
    ) -> int:
        """Carve every level with the same job: level 0 by definition, the others because they are bands."""
        self._top_sampler = None
        self._top_values = np.zeros(0, dtype=np.float32)
        primitives = 0
        for grid in self.levels_grids:
            primitives = grid.carve_segments(moves, tool, chunk_mm=chunk_mm)
        return primitives

    def carve_moves(
        self, moves: tuple[Move, ...] | list[Move], tool: RevolvedToolProfile, *, step_mm: float = 1.0
    ) -> int:
        self._top_sampler = None
        self._top_values = np.zeros(0, dtype=np.float32)
        stamps = 0
        for grid in self.levels_grids:
            stamps = grid.carve_moves(moves, tool, step_mm=step_mm)
        return stamps

    @property
    def removed_cells(self) -> int:
        """Material cells removed by the last carve, counted on level 0 (the exact resolution)."""
        return self.finest.removed_cells

    @property
    def allocated_bricks(self) -> int:
        return sum(grid.allocated_bricks for grid in self.levels_grids)

    @property
    def allocated_bytes(self) -> int:
        """Bytes of the whole hierarchy: the bands plus the dense top (counted once)."""
        return int(sum(grid.allocated_bytes for grid in self.levels_grids) + self._top_values.nbytes)

    @property
    def dense_bytes(self) -> int:
        return self.finest.dense_bytes

    def state_counts(self) -> dict[str, int]:
        totals = {"solid": 0, "band": 0, "air": 0}
        for grid in self.levels_grids:
            for key, value in grid.state_counts().items():
                totals[key] += value
        return totals

    def material_cells(self) -> int:
        return self.finest.material_cells()

    def material_volume_mm3(self) -> float:
        return self.finest.material_volume_mm3()

    def values_dense(self) -> np.ndarray:
        """Level 0 as one array (rendering, rest map, distance transform) — the memory worth watching."""
        return self.finest.values_dense()

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(repr((self.bounds, self.resolution_mm, self.levels, self.block)).encode("utf-8"))
        for grid in self.levels_grids:
            digest.update(grid.fingerprint().encode("utf-8"))
        digest.update(np.ascontiguousarray(self._top_values, dtype=np.float32).tobytes())
        return digest.hexdigest()

    # ------------------------------------------------------------------ queries

    def _top_distance(self) -> Callable[[np.ndarray], np.ndarray]:
        """Exact distance transform of the coarsest level (tiny, so it can afford to be exact).

        The coarsest band's *sign* is exact everywhere — solid bricks are stock, band bricks are the
        real CSG values, air bricks are positive — so the distance transform of that mask is the true
        distance to the material, sampled at the coarse grid and blended trilinearly.
        """
        if self._top_sampler is None:
            top = self.levels_grids[-1]
            values = top.values_dense()
            view = DenseField(
                bounds=self.bounds,
                resolution_mm=top.resolution_mm,
                margin_mm=top.margin_mm,
                min_corner=top.min_corner,
                nx=top.nx,
                ny=top.ny,
                nz=top.nz,
                x=top.x,
                y=top.y,
                z=top.z,
                values=values,
            )
            self._top_values = values
            self._top_sampler = material_distance_sampler(view)
        return self._top_sampler

    def sample(self, points: np.ndarray) -> np.ndarray:
        """Field value at world points, same convention as the other grids (negative inside)."""
        return self.sample_with_error(points)[0]

    def sample_with_error(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Field value and the error of the level that produced it.

        The caller decides conservatively with ``value - error``: it is the most favourable distance
        the field can justify, so a violation is reported only when even that one is a violation.
        """
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        value = np.asarray(self._top_distance()(pts), dtype=np.float64)
        error = np.full(pts.shape[0], self.cell_error_mm(len(self.levels_grids) - 1), dtype=np.float64)
        for level in range(len(self.levels_grids) - 2, -1, -1):
            grid = self.levels_grids[level]
            # Eager rule: descend as soon as the *lower end of the interval* could sit inside the finer
            # band, so the level used is the finest one that is exact where the point is. A rule based
            # on the raw value would leave near-surface points on a coarse level whose value is too
            # imprecise to trigger it — the very error this hierarchy exists to remove.
            near = (np.abs(value) - error) <= 0.5 * grid.band_mm
            if not near.any():
                break
            index = np.flatnonzero(near)
            value[index] = grid.sample(pts[index])
            error[index] = self.cell_error_mm(level)
        return value, error

    def level_of(self, points: np.ndarray) -> np.ndarray:
        """Index of the level that answers each point (coarsest = last), for diagnostics and tests."""
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        value = np.asarray(self._top_distance()(pts), dtype=np.float64)
        error = np.full(pts.shape[0], self.cell_error_mm(len(self.levels_grids) - 1), dtype=np.float64)
        chosen = np.full(pts.shape[0], len(self.levels_grids) - 1, dtype=np.int64)
        for level in range(len(self.levels_grids) - 2, -1, -1):
            grid = self.levels_grids[level]
            near = (np.abs(value) - error) <= 0.5 * grid.band_mm
            if not near.any():
                break
            index = np.flatnonzero(near)
            value[index] = grid.sample(pts[index])
            error[index] = self.cell_error_mm(level)
            chosen[index] = level
        return chosen

    def material(self, points: np.ndarray) -> np.ndarray:
        return self.sample(points) < 0.0

    def bound(self, points: np.ndarray) -> np.ndarray:
        """Lower bound of the distance (per brick in the air, exact in the band): see ``BandedGrid.bound``."""
        return self.finest.bound(points)
