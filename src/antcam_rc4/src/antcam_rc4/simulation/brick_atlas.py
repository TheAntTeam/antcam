"""Packing the narrow band into a **brick atlas**: the data the GPU side will consume.

The CPU engine keeps the field in bricks (`simulation/banded.py`). To put that on the GPU the shader
needs three things, and this module produces exactly them, testable without a display:

* an **atlas**: one flat `float32` array where each resident brick owns a contiguous block of
  ``(block + 2·padding)³`` values, in C order. Trilinear taps inside a brick never leave its own block,
  because the padding repeats the brick border (``mode="edge"``). A flat offset per brick — `slot *
  volume` — instead of a tiled 3D image: one multiply, no row/column arithmetic to get wrong;
* a **slot table** at brick resolution: ``-1`` for a brick that has no texels, otherwise the slot of
  its square. The shader reads this to decide *where* a cell lives;
* a **state table** (solid / band / air) at brick resolution, so a solid brick costs nothing and an
  air brick answers with the saturation value.

The reference sampler at the bottom is the CPU twin of the shader that will read the atlas: the GPU
parity test compares the two, exactly as `tools/sdf_parity.py` does for the dense engine.

Why the padding is worth 1000 texels per 512-cell brick: a trilinear tap at cell ``-1`` or ``block``
needs the neighbour. Without padding the shader would either clamp (seams on every brick border, a
visible grid on a curved surface) or fetch from another brick's square (a branch per tap). On the
flange at 0,05 mm the atlas is ~380 MB against 4,9 GB for the dense field, and it holds only the
95 k bricks that actually carry the surface.
"""

from __future__ import annotations

import numpy as np

from antcam_rc4.simulation.banded import BAND, SOLID, BandedGrid
from antcam_rc4.simulation.contracts import StockBounds
from antcam_rc4.simulation.sdf3d import box_sdf

__all__ = ["BrickAtlas", "build_atlas", "bricks_needed", "choose_brick_resolution"]

#: Padding cells around each brick (one per side: a trilinear tap goes from -1 to ``block``).
PADDING = 1


class BrickAtlas:
    """Bricks tiled in a 3D image, with the tables the shader needs to find them."""

    def __init__(
        self,
        *,
        bounds: StockBounds,
        resolution_mm: float,
        block: int,
        band_mm: float,
        min_corner: tuple[float, float, float],
        lattice: tuple[int, int, int],
        grid_shape: tuple[int, int, int],
        state: np.ndarray,
        slot: np.ndarray,
        atlas: np.ndarray,
        bricks_per_row: int,
        padding: int = PADDING,
    ) -> None:
        self.bounds = bounds
        self.resolution_mm = float(resolution_mm)
        self.block = int(block)
        self.band_mm = float(band_mm)
        self.min_corner = min_corner
        self.lattice = tuple(int(value) for value in lattice)
        self.grid_shape = tuple(int(value) for value in grid_shape)
        self.state = state
        self.slot = slot
        self.atlas = atlas
        self.bricks_per_row = int(bricks_per_row)
        self.padding = int(padding)
        self.volume = self.square * self.square * (self.block + 2 * self.padding)

    # ------------------------------------------------------------------ accounting

    @property
    def square(self) -> int:
        """Side of one brick square in the atlas XY, padding included."""
        return self.block + 2 * self.padding

    @property
    def resident_bricks(self) -> int:
        return int(np.count_nonzero(self.slot >= 0))

    @property
    def allocated_bytes(self) -> int:
        """Atlas + tables: what goes on the GPU."""
        return int(self.atlas.nbytes + self.slot.nbytes + self.state.nbytes)

    @property
    def dense_bytes(self) -> int:
        nx, ny, nz = self.grid_shape
        return int(nx * ny * nz * 4)

    def table(self) -> np.ndarray:
        """Brick table as one float image: ``(slot + 1) * 4 + state``, exact in float32.

        The GPU binds one `r32f` texture instead of two integer ones (the integer upload path of the
        Qt binding silently delivered zeros, so the whole table travels as floats: `slot` up to a few
        hundred thousand times 4 is still far inside the 24-bit mantissa).
        """
        code = (self.slot.astype(np.int64) + 1) * 4 + self.state.astype(np.int64)
        return code.astype(np.float32)

    def offset_of(self, slot: int) -> int:
        """First value of a slot's block in the flat atlas."""
        return int(slot) * self.volume

    def texel_index(self, local: np.ndarray, padding: int | None = None) -> np.ndarray:
        """Index inside a brick's block for local cell coordinates ``(N, 3)``."""
        pad = self.padding if padding is None else int(padding)
        square = self.square
        depth = self.block + 2 * pad
        shifted = local + pad
        return (shifted[:, 0] * square + shifted[:, 1]) * depth + shifted[:, 2]

    # ------------------------------------------------------------------ reference sampler

    def sample(self, points: np.ndarray) -> np.ndarray:
        """Field value at world points — the CPU twin of the shader that will read this atlas.

        Same convention as `BandedGrid.sample`: solid bricks answer with the analytic stock distance,
        air bricks with ``+band_mm``, band bricks with the trilinear tap inside their padded square.
        """
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        resolution = self.resolution_mm
        shape = np.array(self.grid_shape, dtype=np.int64)

        # Trilinear tap in cell space, exactly as the shader will do it.
        g = (pts - np.asarray(self.min_corner, dtype=np.float64)) / resolution - 0.5
        base = np.floor(g).astype(np.int64)
        frac = g - base
        out = np.zeros(pts.shape[0], dtype=np.float64)
        for corner_z in (0, 1):
            weight_z = frac[:, 2] if corner_z else 1.0 - frac[:, 2]
            for corner_y in (0, 1):
                weight_y = weight_z * (frac[:, 1] if corner_y else 1.0 - frac[:, 1])
                for corner_x in (0, 1):
                    weight_x = weight_y * (frac[:, 0] if corner_x else 1.0 - frac[:, 0])
                    cells = np.clip(base + (corner_x, corner_y, corner_z), 0, shape - 1)
                    out += weight_x * self.cell_value(cells)
        return out

    def offset_of_row(self, slots: np.ndarray) -> np.ndarray:
        """Vectorized `offset_of` for an array of slots."""
        return np.asarray(slots, dtype=np.int64) * self.volume

    def cell_value(self, cells: np.ndarray) -> np.ndarray:
        """Value of integer cell indices: table lookup, plus the atlas for the band cells."""
        cells = np.clip(np.asarray(cells, dtype=np.int64), 0, np.array(self.grid_shape, dtype=np.int64) - 1)
        brick = cells // self.block
        local = cells % self.block
        state = self.state[brick[:, 0], brick[:, 1], brick[:, 2]]
        slot = self.slot[brick[:, 0], brick[:, 1], brick[:, 2]]
        out = np.full(cells.shape[0], self.band_mm, dtype=np.float64)

        is_band = state == BAND
        if np.any(is_band):
            index = self.offset_of_row(slot[is_band]) + self.texel_index(local[is_band])
            out[is_band] = self.atlas[index]

        is_solid = state == SOLID
        if np.any(is_solid):
            world = np.asarray(self.min_corner, dtype=np.float64) + (cells[is_solid] + 0.5) * self.resolution_mm
            out[is_solid] = box_sdf(world[:, 0], world[:, 1], world[:, 2], self.bounds)
        return out


def build_atlas(grid: BandedGrid, *, padding: int = PADDING) -> BrickAtlas:
    """Pack every ``BAND`` brick of ``grid`` into one atlas (solid and air bricks need no texels)."""
    block = int(grid.block)
    padding = int(padding)
    square = block + 2 * padding
    slots = np.flatnonzero(grid.state.reshape(-1) == BAND)
    bricks_per_row = 1  # kept for the constructor: the flat layout has no rows
    volume = square * square * (block + 2 * padding)
    atlas = np.zeros(max(1, slots.size) * volume, dtype=np.float32)
    slot_table = np.full(grid.state.shape, -1, dtype=np.int32)
    if slots.size == 0:
        return BrickAtlas(
            bounds=grid.bounds,
            resolution_mm=grid.resolution_mm,
            block=block,
            band_mm=grid.band_mm,
            min_corner=grid.min_corner,
            lattice=(int(grid.state.shape[0]), int(grid.state.shape[1]), int(grid.state.shape[2])),
            grid_shape=(grid.nx, grid.ny, grid.nz),
            state=np.ascontiguousarray(grid.state),
            slot=slot_table,
            atlas=atlas,
            bricks_per_row=bricks_per_row,
            padding=padding,
        )

    values = np.asarray(grid.brick_values(slots), dtype=np.float32).reshape(slots.size, block, block, block)
    coords = np.stack(np.unravel_index(slots, grid.state.shape), axis=-1).astype(np.int64)
    slot_table[coords[:, 0], coords[:, 1], coords[:, 2]] = np.arange(slots.size, dtype=np.int32)
    for index in range(slots.size):
        # One contiguous block per brick, padded on every side so a trilinear tap stays inside it.
        atlas[index * volume : (index + 1) * volume] = np.pad(values[index], padding, mode="edge").ravel()
    return BrickAtlas(
        bounds=grid.bounds,
        resolution_mm=grid.resolution_mm,
        block=block,
        band_mm=grid.band_mm,
        min_corner=grid.min_corner,
        lattice=(int(grid.state.shape[0]), int(grid.state.shape[1]), int(grid.state.shape[2])),
        grid_shape=(grid.nx, grid.ny, grid.nz),
        state=np.ascontiguousarray(grid.state),
        slot=slot_table,
        atlas=atlas,
        bricks_per_row=bricks_per_row,
        padding=padding,
    )


def bricks_needed(bounds: StockBounds, resolution_mm: float, *, block: int = 8, margin_mm: float | None = None) -> int:
    """Worst-case bricks a field at ``resolution_mm`` can allocate (the whole envelope).

    It is an upper bound — carving only allocates the bricks near the surface — but it is the number a
    memory budget has to survive: the GPU cannot know in advance which bricks the tool will touch.
    """
    from antcam_rc4.simulation.sdf3d import grid_mapping

    _, _, nx, ny, nz = grid_mapping(bounds, float(resolution_mm), margin_mm)
    return int(-(-nx // block)) * int(-(-ny // block)) * int(-(-nz // block))


def choose_brick_resolution(
    bounds: StockBounds,
    resolution_mm: float,
    *,
    capacity: int,
    block: int = 8,
    margin_mm: float | None = None,
    max_halvings: int = 6,
) -> tuple[float, int]:
    """Finest resolution (a power-of-two multiple of the request) whose bricks fit ``capacity``.

    This is the GPU side of the LOD decision (`PLAN_SDF_GPU_NARROW_BAND.md`, M5): instead of refusing a
    field that would not fit — or carving part of it and drawing the rest empty — the whole field is
    built one level coarser, which is exactly what the CPU pyramid does when it answers a far point from
    a coarse level. Returns ``(resolution_mm, bricks)``; if even the coarsest attempt does not fit, the
    request is refused by the caller with this information.
    """
    resolution = float(resolution_mm)
    for _ in range(max_halvings + 1):
        needed = bricks_needed(bounds, resolution, block=block, margin_mm=margin_mm)
        if needed <= int(capacity):
            return resolution, needed
        resolution *= 2.0
    return resolution, bricks_needed(bounds, resolution, block=block, margin_mm=margin_mm)
