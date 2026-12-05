"""Narrow-band (bricked) signed-distance field: memory O(surface) instead of O(n³) (plan step D2).

The dense engine (`sdf3d.SdfGrid`) allocates one float32 per cell of the whole stock envelope, so at
0,05 mm a 132 x 64 x 18 mm plate is 1.2 G cells — 4,9 GB of field, plus every array the checks build
on top of it. But a machined field is almost everywhere trivially known:

* **deep in the stock** nothing was cut, so the value is the analytic distance to the stock box;
* **far in the air** nothing is near, and no check needs a number finer than "farther than the band".

Only a thin band around the surface that separates the two carries real information. This module keeps
the field in bricks of ``block``³ cells: a brick is *solid* (untouched stock), *band* (allocated, real
distance per cell) or *air* (fully removed and farther than ``band_mm`` from any material). The states
and the brick → slot map are dense but live at brick resolution, i.e. ``block**3`` times cheaper than
the cells, so they cost a few MB where the dense field costs GB.

Carving is the same CSG subtraction as the dense engine (``max(field, -tool)``), applied on the bricks
inside the cell box computed by ``sdf3d.carve_cell_box`` — the helper the dense engine uses too, so the
two cannot drift apart on the footprint. Bricks are allocated on first touch, filled from the analytic
stock distance, and released to *air* as soon as all their cells read farther than ``band_mm``: that is
what keeps the allocation proportional to the machined **surface** rather than to the volume the shank
swept. The band is two cells wide, the margin ``carve_cell_box`` adds around the tool, so no cell that
carving puts within the band can end up in an unallocated brick.

Accuracy is the dense engine's, with one documented caveat: inside *air* bricks the distance saturates
at ``band_mm``. That is enough for the verification checks (a cell farther than the band from the
material is neither gouged, leftover, nor engaged) and it is what the caller chooses when it asks for a
banded grid; the numbers that drive decisions keep coming from the dense backend (ADR-002).
"""

from __future__ import annotations

import hashlib

import numpy as np

from antcam_rc4.simulation.contracts import Move, StockBounds
from antcam_rc4.simulation.profiles import RevolvedToolProfile
from antcam_rc4.simulation.sdf3d import (
    box_sdf,
    carve_cell_box,
    grid_mapping,
    segment_array,
    stamp_array,
    tool_sdf,
    tool_segment_sdf,
)

__all__ = ["AIR", "BAND", "SOLID", "BandedGrid"]

SOLID = 0  # untouched stock: value from the analytic box distance, no allocation
BAND = 1  # allocated: real signed distance per cell
AIR = 2  # fully removed and farther than the band: the value saturates at +band_mm

#: Band width in cells. It has to be at least the margin ``carve_cell_box`` adds around the tool (two
#: cells), otherwise a cell that carving leaves within the band could sit in an unallocated brick.
BAND_CELLS = 2.0


class BandedGrid:
    """Bricked narrow-band SDF over the same domain and mapping as ``sdf3d.SdfGrid``."""

    def __init__(
        self,
        bounds: StockBounds,
        resolution_mm: float,
        *,
        block: int = 8,
        margin_mm: float | None = None,
        band_mm: float | None = None,
        capacity: int = 256,
    ) -> None:
        self.bounds = bounds
        self.resolution_mm = float(resolution_mm)
        self.margin_mm, self.min_corner, self.nx, self.ny, self.nz = grid_mapping(bounds, self.resolution_mm, margin_mm)
        self.x = self.min_corner[0] + (np.arange(self.nx) + 0.5) * self.resolution_mm
        self.y = self.min_corner[1] + (np.arange(self.ny) + 0.5) * self.resolution_mm
        self.z = self.min_corner[2] + (np.arange(self.nz) + 0.5) * self.resolution_mm

        self.block = max(1, int(block))
        self.nbx = -(-self.nx // self.block)
        self.nby = -(-self.ny // self.block)
        self.nbz = -(-self.nz // self.block)
        self.band_mm = float(band_mm if band_mm is not None else BAND_CELLS * self.resolution_mm)
        #: Lower bound of the distance inside each *air* brick, taken from its cells when it drained:
        #: one float per brick (~10 MB at 0,05 mm), read by `bound()` and by stepping engines.
        self.air_bound = np.full((self.nbx, self.nby, self.nbz), self.band_mm, dtype=np.float32)

        self.state = np.full((self.nbx, self.nby, self.nbz), SOLID, dtype=np.int8)
        self.slot = np.full((self.nbx, self.nby, self.nbz), -1, dtype=np.int32)
        self._cells = self.block**3
        capacity = max(1, int(capacity))
        self._values = np.zeros((capacity, self._cells), dtype=np.float32)
        self._brick_of_slot = np.full(capacity, -1, dtype=np.int64)
        self._free = np.zeros(capacity, dtype=np.int32)
        self._free_count = 0
        self._allocated = 0
        self._removed_cells = 0
        self._offsets = np.stack(np.unravel_index(np.arange(self._cells), (self.block,) * 3), axis=-1).astype(np.int64)
        self._lattice_shape = (self.nbx, self.nby, self.nbz)

    # ------------------------------------------------------------------ accounting

    @property
    def allocated_bricks(self) -> int:
        """Bricks holding real per-cell distances (state ``BAND``)."""
        return self._allocated - self._free_count

    @property
    def allocated_bytes(self) -> int:
        """Bytes really in use: states, slot map, air bounds and the allocated bricks."""
        return int(
            self.state.nbytes + self.slot.nbytes + self.air_bound.nbytes + self.allocated_bricks * self._cells * 4
        )

    @property
    def dense_bytes(self) -> int:
        """What ``SdfGrid`` would allocate for the same resolution: the point of the exercise."""
        return int(self.nx * self.ny * self.nz * 4)

    @property
    def removed_cells(self) -> int:
        """Material cells removed by the last ``carve_*`` call.

        Counted while the bricks are in hand (negative → non-negative), so a callback-heavy caller
        (the backend, once per move) pays for the touch, not for a full scan of the grid.
        """
        return self._removed_cells

    def state_counts(self) -> dict[str, int]:
        counts = np.bincount(self.state.ravel(), minlength=3)
        return {"solid": int(counts[SOLID]), "band": int(counts[BAND]), "air": int(counts[AIR])}

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        header = (self.bounds, self.resolution_mm, self.band_mm, self.block, self.allocated_bricks)
        digest.update(repr(header).encode("utf-8"))
        digest.update(np.ascontiguousarray(self.state).tobytes())
        digest.update(np.ascontiguousarray(self.slot).tobytes())
        used = np.flatnonzero(self._brick_of_slot >= 0)
        digest.update(np.ascontiguousarray(self._values[used]).tobytes())
        return digest.hexdigest()

    # ------------------------------------------------------------------ allocation

    def _allocate(self, flat_bricks: np.ndarray) -> np.ndarray:
        """Slots of the given (flat) brick indices, allocating the ones still ``SOLID``."""
        slots = self.slot.reshape(-1)[flat_bricks]
        pending = slots < 0
        if np.any(pending):
            new_bricks = flat_bricks[pending]
            new_slots = self._new_slots(new_bricks.size)
            slots[pending] = new_slots
            self.state.reshape(-1)[new_bricks] = BAND
            self.slot.reshape(-1)[new_bricks] = new_slots
            self._brick_of_slot[new_slots] = new_bricks
            self._fill_stock(new_bricks, new_slots)
        return slots

    def _new_slots(self, count: int) -> np.ndarray:
        out = np.empty(count, dtype=np.int32)
        from_free = min(count, self._free_count)
        if from_free:
            out[:from_free] = self._free[self._free_count - from_free : self._free_count]
            self._free_count -= from_free
        missing = count - from_free
        if missing:
            if self._allocated + missing > self._values.shape[0]:
                self._grow(self._allocated + missing)
            out[from_free:] = np.arange(self._allocated, self._allocated + missing, dtype=np.int32)
            self._allocated += missing
        return out

    def _grow(self, needed: int) -> None:
        capacity = max(needed, self._values.shape[0] * 2)
        values = np.zeros((capacity, self._cells), dtype=np.float32)
        values[: self._allocated] = self._values[: self._allocated]
        brick_of_slot = np.full(capacity, -1, dtype=np.int64)
        brick_of_slot[: self._allocated] = self._brick_of_slot[: self._allocated]
        free = np.zeros(capacity, dtype=np.int32)
        free[: self._free_count] = self._free[: self._free_count]
        self._values, self._brick_of_slot, self._free = values, brick_of_slot, free

    def _release(self, slots: np.ndarray) -> None:
        """Send bricks whose cells all read farther than the band to ``AIR`` and reuse their slots."""
        if slots.size == 0:
            return
        lowest = self._values[slots].min(axis=1)
        drained = np.flatnonzero(lowest > self.band_mm)
        if drained.size == 0:
            return
        released = slots[drained].astype(np.int64)
        bricks = self._brick_of_slot[released]
        # The cells are about to be freed, so their minimum is the only thing left to keep: it is a
        # valid lower bound for every cell of the brick (each stored value is itself a lower bound).
        self.air_bound.reshape(-1)[bricks] = lowest[drained].astype(np.float32)
        self.state.reshape(-1)[bricks] = AIR
        self.slot.reshape(-1)[bricks] = -1
        self._brick_of_slot[released] = -1
        if self._free_count + released.size > self._free.shape[0]:
            grown = np.zeros(max(self._free_count + released.size, self._free.shape[0] * 2), dtype=np.int32)
            grown[: self._free_count] = self._free[: self._free_count]
            self._free = grown
        self._free[self._free_count : self._free_count + released.size] = released
        self._free_count += released.size

    def brick_values(self, flat_bricks: np.ndarray) -> np.ndarray:
        """``(K, block**3)`` values of the given (flat) brick indices, which must be ``BAND``.

        The rows follow the same order as `_brick_cells` (C order over the 8³ block), so a caller can
        pair values and coordinates without sorting anything.
        """
        return self._values[self.slot.reshape(-1)[flat_bricks]]

    def _brick_cells(self, flat_bricks: np.ndarray) -> np.ndarray:
        """``(K, block**3, 3)`` cell indices of the given (flat) bricks."""
        coords = np.stack(np.unravel_index(flat_bricks, self._lattice_shape), axis=-1)
        return coords[:, None, :] * self.block + self._offsets[None, :, :]

    def _fill_stock(self, flat_bricks: np.ndarray, slots: np.ndarray) -> None:
        cells = self._brick_cells(flat_bricks)
        world = np.asarray(self.min_corner, dtype=np.float64) + (cells.astype(np.float64) + 0.5) * self.resolution_mm
        self._values[slots] = box_sdf(world[..., 0], world[..., 1], world[..., 2], self.bounds).astype(np.float32)

    # ------------------------------------------------------------------ carving

    def carve_segments(
        self,
        moves: tuple[Move, ...] | list[Move],
        tool: RevolvedToolProfile,
        *,
        chunk_mm: float = 1.0,
    ) -> int:
        """Subtract the exact swept volume of each move (dense: ``sdf3d.carve_segments``)."""
        segments = segment_array(moves, chunk_mm)
        self._removed_cells = 0
        for row in segments:
            x0, y0, x1, y1, tip_z = (float(value) for value in row)
            box = carve_cell_box(self, tool, x0=x0, y0=y0, x1=x1, y1=y1, tip_z=tip_z)
            if box is None:
                continue
            selection = self._select(box)
            if selection is None:
                continue
            cells, inside, slots = selection
            world = np.asarray(self.min_corner, dtype=np.float64) + (cells + 0.5) * self.resolution_mm
            removed = tool_segment_sdf(
                world[..., 0], world[..., 1], world[..., 2], tool, (x0, y0, x1, y1, tip_z), self.bounds.top_z
            )
            self._apply(inside, slots, removed)
        return int(segments.shape[0])

    def carve_moves(
        self,
        moves: tuple[Move, ...] | list[Move],
        tool: RevolvedToolProfile,
        *,
        step_mm: float = 1.0,
    ) -> int:
        """Stamp the tool along the moves (dense: ``sdf3d.carve_moves``)."""
        stamps = stamp_array(moves, step_mm)
        self._removed_cells = 0
        for cx, cy, tip_z in stamps:
            x, y, tip = float(cx), float(cy), float(tip_z)
            box = carve_cell_box(self, tool, x0=x, y0=y, x1=x, y1=y, tip_z=tip)
            if box is None:
                continue
            selection = self._select(box)
            if selection is None:
                continue
            cells, inside, slots = selection
            world = np.asarray(self.min_corner, dtype=np.float64) + (cells + 0.5) * self.resolution_mm
            removed = tool_sdf(world[..., 0], world[..., 1], world[..., 2], tool, x, y, tip, self.bounds.top_z)
            self._apply(inside, slots, removed)
        return int(stamps.shape[0])

    def _select(self, box: tuple[int, int, int, int, int, int]) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """Cells of the bricks the box covers (``AIR`` ones dropped), the in-box mask, and their slots."""
        ix0, ix1, iy0, iy1, iz0, iz1 = box
        bx0, bx1 = ix0 // self.block, (ix1 - 1) // self.block + 1
        by0, by1 = iy0 // self.block, (iy1 - 1) // self.block + 1
        bz0, bz1 = iz0 // self.block, (iz1 - 1) // self.block + 1
        iii, jjj, kkk = np.meshgrid(np.arange(bx0, bx1), np.arange(by0, by1), np.arange(bz0, bz1), indexing="ij")
        flat = np.ravel_multi_index((iii.ravel(), jjj.ravel(), kkk.ravel()), self._lattice_shape)
        flat = flat[self.state.reshape(-1)[flat] != AIR]
        if flat.size == 0:
            return None
        slots = self._allocate(flat)
        cells = self._brick_cells(flat)
        inside = (
            (cells[..., 0] >= ix0)
            & (cells[..., 0] < ix1)
            & (cells[..., 1] >= iy0)
            & (cells[..., 1] < iy1)
            & (cells[..., 2] >= iz0)
            & (cells[..., 2] < iz1)
        )
        return cells, inside, slots

    def _apply(self, inside: np.ndarray, slots: np.ndarray, removed: np.ndarray) -> None:
        """``value = max(value, -removed)`` inside the box, then reclaim the bricks that drained."""
        values = self._values[slots]
        updated = np.maximum(values, -removed.astype(np.float32))
        turned = inside & (values < 0.0) & (updated >= 0.0)
        self._removed_cells += int(np.count_nonzero(turned))
        self._values[slots] = np.where(inside, updated, values)
        self._release(slots)

    # ------------------------------------------------------------------ queries

    def _cell_values(self, cells: np.ndarray) -> np.ndarray:
        """Field value at integer cell indices ``(N, 3)``, without interpolation."""
        idx = np.clip(cells, 0, np.array([self.nx - 1, self.ny - 1, self.nz - 1]))
        bx, by, bz = idx[:, 0] // self.block, idx[:, 1] // self.block, idx[:, 2] // self.block
        states = self.state[bx, by, bz]
        out = np.full(idx.shape[0], self.band_mm, dtype=np.float64)
        is_band = states == BAND
        if np.any(is_band):
            local = (
                (idx[is_band, 0] % self.block) * self.block * self.block
                + (idx[is_band, 1] % self.block) * self.block
                + (idx[is_band, 2] % self.block)
            )
            out[is_band] = self._values[self.slot[bx[is_band], by[is_band], bz[is_band]], local]
        is_solid = states == SOLID
        if np.any(is_solid):
            world = np.asarray(self.min_corner, dtype=np.float64) + (idx[is_solid] + 0.5) * self.resolution_mm
            out[is_solid] = box_sdf(world[:, 0], world[:, 1], world[:, 2], self.bounds)
        return out

    def sample(self, points: np.ndarray) -> np.ndarray:
        """Trilinear field value at world points ``(N, 3)``, same convention as ``SdfGrid.sample``."""
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        shape = np.array([self.nx, self.ny, self.nz], dtype=np.int64)
        grid_coords = (pts - np.asarray(self.min_corner, dtype=np.float64)) / self.resolution_mm - 0.5
        base = np.floor(grid_coords).astype(np.int64)
        frac = grid_coords - base
        total = np.zeros(pts.shape[0], dtype=np.float64)
        for corner_z in (0, 1):
            weight_z = frac[:, 2] if corner_z else 1.0 - frac[:, 2]
            for corner_y in (0, 1):
                weight_y = weight_z * (frac[:, 1] if corner_y else 1.0 - frac[:, 1])
                for corner_x in (0, 1):
                    weight_x = weight_y * (frac[:, 0] if corner_x else 1.0 - frac[:, 0])
                    cells = np.clip(base + (corner_x, corner_y, corner_z), 0, shape - 1)
                    total += weight_x * self._cell_values(cells)
        return total

    def material(self, points: np.ndarray) -> np.ndarray:
        """True where the field is inside material (negative)."""
        return self.sample(points) < 0.0

    def error_at(self, clearance_mm: float) -> float:
        """Error the field declares where a ``clearance_mm`` decision is taken.

        A single band is exact *inside* the band and saturates outside, so it declares no error: the
        callers that need a conservative clearance must use `simulation/pyramid.py` (or a distance
        transform). The backend refuses the positive-clearance configuration on this engine for that
        reason (`backends/sdf.py`).
        """
        del clearance_mm
        return 0.0

    def bound(self, points: np.ndarray) -> np.ndarray:
        """Lower bound of the distance to the material, piecewise constant in the air bricks.

        Not for interpolated geometry queries (`sample` is the trilinear one): the value jumps at the
        brick border, which is fine for a *bound* (stepping, culling, order of magnitude) and not fine
        for a field that will be blended. Inside material and in the band the value is the field itself.
        """
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        shape = np.array([self.nx, self.ny, self.nz], dtype=np.int64)
        cells = np.clip(
            np.floor((pts - np.asarray(self.min_corner, dtype=np.float64)) / self.resolution_mm - 0.5).astype(np.int64),
            0,
            shape - 1,
        )
        bricks = (
            cells[:, 0] // self.block,
            cells[:, 1] // self.block,
            cells[:, 2] // self.block,
        )
        is_air = self.state[bricks] == AIR
        out = self._cell_values(cells)
        out[is_air] = self.air_bound[bricks][is_air]
        return out

    def material_cells(self) -> int:
        """Cells left with material: the stock box inside solid bricks, plus the negative band cells.

        Solid bricks are untouched *stock*, not automatically material: the bricks over the margin
        around the stock are solid too, and they are air.
        """
        cells = self._solid_material_cells()
        band = np.flatnonzero(self.state.reshape(-1) == BAND)
        limits = np.array([self.nx, self.ny, self.nz], dtype=np.int64)
        for start in range(0, band.size, 4096):
            chunk = band[start : start + 4096]
            slots = self.slot.reshape(-1)[chunk]
            inside_grid = np.all(self._brick_cells(chunk) < limits, axis=2)
            cells += int(((self._values[slots] < 0.0) & inside_grid).sum())
        return cells

    def material_volume_mm3(self) -> float:
        """Remaining material volume."""
        return self.material_cells() * self.resolution_mm**3

    def _solid_material_cells(self) -> int:
        """Cells of the solid bricks whose centre lies inside the stock box (the rest is margin)."""
        solid = np.flatnonzero(self.state.reshape(-1) == SOLID)
        if solid.size == 0:
            return 0
        coords = np.stack(np.unravel_index(solid, self._lattice_shape), axis=-1)
        start = coords * self.block
        stop = np.minimum(start + self.block, [self.nx, self.ny, self.nz])
        low = np.ceil(
            (np.array([self.bounds.min_x, self.bounds.min_y, self.bounds.bottom_z]) - np.asarray(self.min_corner))
            / self.resolution_mm
            - 0.5
        ).astype(np.int64)
        high = np.floor(
            (np.array([self.bounds.max_x, self.bounds.max_y, self.bounds.top_z]) - np.asarray(self.min_corner))
            / self.resolution_mm
            - 0.5
        ).astype(np.int64)
        first = np.maximum(start, low)
        last = np.minimum(stop - 1, high)
        return int(np.maximum(last - first + 1, 0).prod(axis=1).sum())

    def values_dense(self) -> np.ndarray:
        """Materialize the whole field (rendering, marching cubes, dense-only consumers).

        This is the memory the sparse structure exists to avoid: call it deliberately, at a resolution
        the consumer can afford, not as a way to keep using the dense API.
        """
        dense = box_sdf(*np.meshgrid(self.x, self.y, self.z, indexing="ij"), self.bounds).astype(np.float32)
        flat = dense.reshape(-1)
        air = np.flatnonzero(self.state.reshape(-1) == AIR)
        for start in range(0, air.size, 4096):
            chunk = air[start : start + 4096]
            cells = self._brick_cells(chunk)
            in_range = np.all(cells < np.array([self.nx, self.ny, self.nz], dtype=np.int64), axis=2)
            index = np.ravel_multi_index(tuple(np.moveaxis(cells, -1, 0)), (self.nx, self.ny, self.nz), mode="clip")
            flat[index[in_range]] = self.band_mm
        band = np.flatnonzero(self.state.reshape(-1) == BAND)
        for start in range(0, band.size, 4096):
            chunk = band[start : start + 4096]
            cells = self._brick_cells(chunk)
            in_range = np.all(cells < np.array([self.nx, self.ny, self.nz], dtype=np.int64), axis=2)
            index = np.ravel_multi_index(tuple(np.moveaxis(cells, -1, 0)), (self.nx, self.ny, self.nz), mode="clip")
            slots = self.slot.reshape(-1)[chunk]
            flat[index[in_range]] = self._values[slots][in_range]
        return flat.reshape(dense.shape)
