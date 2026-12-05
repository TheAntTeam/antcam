"""The material the planner works on, measured by the same engine that verifies it (plan M2).

A CAM plan is a sequence of decisions taken on *what is left*, not on the design surface: a hole is cut
from the surface it finds, a pocket clears the material that is still there. This class is that view of the
stock — a Z-map from `HeightfieldBackend` (ADR-002), queried level by level and updated by applying real
moves through `simulation.simulate`.

Nothing here is a second model: the same backend instance can be handed to `simulate` (the planner uses it
to score an order) and to the verifier (the product uses it to report the numbers).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np

from antcam_rc4.simulation.backends.heightfield import HeightfieldBackend, HeightfieldSettings
from antcam_rc4.simulation.contracts import CollisionIssue, Move, StockBounds, ToolProfile
from antcam_rc4.simulation.runner import simulate

__all__ = ["MaterialDelta", "MaterialState"]

#: Resolution of the planning state. 1 mm is one order of magnitude finer than the decisions taken on it
#: (a step-down is millimetres) and keeps a whole job's scoring in well under a second.
PLANNING_RESOLUTION_MM = 1.0


@dataclass(frozen=True, slots=True)
class MaterialDelta:
    """What one operation did to the material it found."""

    removed_mm3: float
    cut_length_mm: float
    collisions: tuple[CollisionIssue, ...]


class MaterialState:
    """A stock that remembers what the previous operations removed."""

    __slots__ = ("_backend", "_resolution", "_stock")

    def __init__(self, stock: StockBounds, *, resolution_mm: float = PLANNING_RESOLUTION_MM) -> None:
        if resolution_mm <= 0.0:
            raise ValueError("resolution_mm must be positive")
        self._stock = stock
        self._resolution = float(resolution_mm)
        self._backend = HeightfieldBackend(stock, HeightfieldSettings(resolution_mm=resolution_mm))

    # ------------------------------------------------------------------ geometry

    @property
    def stock(self) -> StockBounds:
        return self._stock

    @property
    def resolution_mm(self) -> float:
        return self._resolution

    @property
    def backend(self) -> HeightfieldBackend:
        """The live model; `simulate` and the verifier read the same one."""
        return self._backend

    def height_at(self, x: float, y: float) -> float:
        """Height of the material in the column at ``(x, y)`` (the stock floor outside the stock)."""
        return float(self._backend.height_at(x, y))

    def material_at(self, x: float, y: float, z: float) -> bool:
        """Is there material at the given point?"""
        return self.height_at(x, y) > z

    def volume_above(self, z: float) -> float:
        """Volume of material above the plane ``z`` (inside the stock footprint)."""
        heights = np.asarray(self._backend.z, dtype=np.float64)
        inside = self._inside_mask()
        cell_area = self._resolution * self._resolution
        excess = np.where(inside, np.maximum(heights - float(z), 0.0), 0.0)
        return float(excess.sum(dtype=np.float64) * cell_area)

    def depth_at(self, x: float, y: float) -> float:
        """How much material sits above the stock floor in that column."""
        return max(0.0, self.height_at(x, y) - self._stock.bottom_z)

    def heights_on(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Material height sampled (nearest cell) at the grid produced by ``meshgrid(x, y)``.

        Used by the finishing pass: a ball must stop its rapid above the material that is still there, not
        only above the finished surface.
        """
        bx = np.asarray(self._backend.x, dtype=np.float64)
        by = np.asarray(self._backend.y, dtype=np.float64)
        z = np.asarray(self._backend.z, dtype=np.float64)
        ix = np.clip(np.searchsorted(bx, x), 0, bx.size - 1)
        iy = np.clip(np.searchsorted(by, y), 0, by.size - 1)
        return z[np.ix_(iy, ix)]

    def z_map(self) -> np.ndarray:
        """Read-only view of the heightfield, row-major ``(ny, nx)``."""
        view = np.asarray(self._backend.z)
        view.flags.writeable = False
        return view

    # ------------------------------------------------------------------ evolution

    def apply(self, moves: tuple[Move, ...] | list[Move], tool: ToolProfile) -> MaterialDelta:
        """Cut ``moves`` with ``tool`` and return what that removed.

        Same call the verifier makes, so a planner that scores two orders is measuring the same thing the
        product will report.
        """
        result = simulate(self._backend, moves, tool, collect_engagement=False)
        cut_length = float(sum(move.length_mm for move in moves if move.is_cutting))
        return MaterialDelta(
            removed_mm3=float(result.removal.removed_volume_mm3),
            cut_length_mm=cut_length,
            collisions=tuple(result.collisions),
        )

    def fingerprint(self) -> str:
        """Identity of the state: stock, resolution and the quantised map (cache key for scoring)."""
        digest = hashlib.sha256()
        stock = self._stock
        digest.update(
            repr(
                (
                    round(stock.min_x, 4),
                    round(stock.min_y, 4),
                    round(stock.max_x, 4),
                    round(stock.max_y, 4),
                    round(stock.top_z, 4),
                    round(stock.bottom_z, 4),
                    round(self._resolution, 6),
                )
            ).encode("utf-8")
        )
        heights = np.round(np.asarray(self._backend.z, dtype=np.float64) / self._resolution)
        digest.update(np.ascontiguousarray(heights.astype(np.int32)).tobytes())
        return digest.hexdigest()

    # ------------------------------------------------------------------ internals

    def _inside_mask(self) -> np.ndarray:
        """Cells that belong to the stock footprint, not to the margin around it."""
        backend = self._backend
        x = np.asarray(backend.x, dtype=np.float64)
        y = np.asarray(backend.y, dtype=np.float64)
        inside_x = (x >= self._stock.min_x) & (x <= self._stock.max_x)
        inside_y = (y >= self._stock.min_y) & (y <= self._stock.max_y)
        mask = np.zeros((y.size, x.size), dtype=bool)
        mask[np.ix_(inside_y, inside_x)] = True
        return mask
