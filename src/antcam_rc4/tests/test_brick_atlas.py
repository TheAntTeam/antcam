"""Brick atlas: the CPU twin of the shader that will read the narrow band on the GPU.

The atlas is the contract between the two sides, so it is tested the way the GPU path will be: the
sampler must answer *exactly* what `BandedGrid.sample` answers (no seams, no off-by-one in the padded
sub-blocks), and it must cost a fraction of the dense field.
"""

from __future__ import annotations

import numpy as np
import pytest

from antcam_rc4.simulation import MotionKind, Move, RevolvedToolProfile, StockBounds
from antcam_rc4.simulation.banded import BAND, BandedGrid
from antcam_rc4.simulation.brick_atlas import bricks_needed, build_atlas, choose_brick_resolution

BOUNDS = StockBounds(0.0, 0.0, 30.0, 20.0, 10.0, 0.0)
TOOL = RevolvedToolProfile("flat", 8.0, flute_length_mm=20.0)
RING = (
    Move(MotionKind.CUT, (10.0, 8.0, 4.0), (20.0, 8.0, 4.0), 600.0),
    Move(MotionKind.CUT, (20.0, 8.0, 4.0), (20.0, 14.0, 4.0), 600.0),
    Move(MotionKind.CUT, (20.0, 14.0, 4.0), (10.0, 14.0, 4.0), 600.0),
    Move(MotionKind.CUT, (10.0, 14.0, 4.0), (10.0, 8.0, 4.0), 600.0),
)


def _grid(resolution: float = 0.25) -> BandedGrid:
    grid = BandedGrid(BOUNDS, resolution)
    grid.carve_segments(RING, TOOL, chunk_mm=1.0)
    return grid


@pytest.mark.parametrize("resolution", [0.25, 0.1])
def test_atlas_sampler_matches_the_banded_grid(resolution: float) -> None:
    """Same numbers as the engine, point by point: that is the GPU parity target."""
    grid = _grid(resolution)
    atlas = build_atlas(grid)
    rng = np.random.default_rng(20261205)
    points = np.column_stack((rng.uniform(0.0, 30.0, 5000), rng.uniform(0.0, 20.0, 5000), rng.uniform(0.0, 10.0, 5000)))
    assert np.array_equal(atlas.sample(points), grid.sample(points))


def test_atlas_packs_every_band_brick_where_it_says() -> None:
    """Layout round trip: a slot points at a square whose texels are the brick's own cells."""
    grid = _grid(0.25)
    atlas = build_atlas(grid)
    band = np.flatnonzero(grid.state.reshape(-1) == BAND)
    assert atlas.resident_bricks == band.size
    assert np.count_nonzero(atlas.slot >= 0) == band.size

    depth = grid.block + 2 * atlas.padding
    square = atlas.square
    for brick in band[np.linspace(0, band.size - 1, num=5).astype(np.int64)]:
        coords = np.stack(np.unravel_index(brick, grid.state.shape), axis=-1)
        slot = int(atlas.slot[tuple(coords)])
        assert slot >= 0
        values = np.asarray(grid.brick_values(np.array([brick]))[0]).reshape((grid.block,) * 3)
        block = atlas.atlas[atlas.offset_of(slot) : atlas.offset_of(slot) + atlas.volume].reshape(square, square, depth)
        packed = block[atlas.padding : atlas.padding + grid.block, atlas.padding : atlas.padding + grid.block]
        packed = packed[:, :, atlas.padding : atlas.padding + grid.block]
        assert np.array_equal(packed, values.astype(np.float32))


def test_table_encodes_slot_and_state_exactly() -> None:
    """One float per brick carries state *and* slot: the encoding must round trip exactly."""
    grid = _grid(0.25)
    atlas = build_atlas(grid)
    code = atlas.table()
    decoded_state = (code.astype(np.int64) & 3).astype(np.int8)
    decoded_slot = (code.astype(np.int64) >> 2) - 1
    assert np.array_equal(decoded_state, atlas.state)
    assert np.array_equal(decoded_slot, atlas.slot.astype(np.int64))


def test_atlas_costs_a_fraction_of_the_dense_field() -> None:
    """The point of the exercise: the surface, not the envelope."""
    grid = _grid(0.05)
    atlas = build_atlas(grid)
    assert atlas.resident_bricks == int(np.count_nonzero(grid.state.reshape(-1) == BAND))
    assert atlas.allocated_bytes < 0.25 * atlas.dense_bytes, (
        f"{atlas.allocated_bytes / 1e6:.1f} MB vs {atlas.dense_bytes / 1e6:.1f} MB dense"
    )


def test_untouched_grid_needs_no_texels() -> None:
    """No carving, no bricks: the atlas is empty and the sampler falls back to the analytic distance."""
    grid = BandedGrid(BOUNDS, 0.25)
    atlas = build_atlas(grid)
    assert atlas.resident_bricks == 0
    points = np.array([[0.5, 0.5, 0.5], [15.0, 10.0, 5.0], [29.5, 19.5, 9.5]])
    assert np.array_equal(atlas.sample(points), grid.sample(points))


def test_bricks_needed_counts_the_whole_envelope() -> None:
    """The upper bound a budget must survive: one brick per 8³ cells of the envelope."""
    needed = bricks_needed(BOUNDS, 0.25)
    grid = BandedGrid(BOUNDS, 0.25)
    expected = (-(-grid.nx // 8)) * (-(-grid.ny // 8)) * (-(-grid.nz // 8))
    assert needed == expected
    assert needed >= int(np.count_nonzero(grid.state.reshape(-1) == BAND))


def test_choose_brick_resolution_coarsens_until_it_fits() -> None:
    """M5: a budget too small for 0,05 mm does not refuse the field, it buys a coarser level."""
    fine = bricks_needed(BOUNDS, 0.05)
    assert fine > 1000
    resolution, needed = choose_brick_resolution(BOUNDS, 0.05, capacity=1000)
    assert needed <= 1000
    assert resolution > 0.05
    # A power-of-two multiple of the request, and the finest one that fits.
    assert resolution / 0.05 == pytest.approx(2.0 ** round(np.log2(resolution / 0.05)))
    coarser, _ = choose_brick_resolution(BOUNDS, resolution * 2.0, capacity=1000)
    assert bricks_needed(BOUNDS, resolution * 2.0) > 1000 or coarser == resolution * 2.0


def test_choose_brick_resolution_keeps_the_request_when_it_fits() -> None:
    needed = bricks_needed(BOUNDS, 0.5)
    resolution, kept = choose_brick_resolution(BOUNDS, 0.5, capacity=needed)
    assert resolution == 0.5
    assert kept == needed
