"""Narrow-band (bricked) field: the dense engine's numbers, memory O(surface) — plan step D2.

The acceptance is the one the plan asks for a sparse backend: *parity with the dense engine*. Every
test here compares the banded grid against ``sdf3d.SdfGrid`` on the same job, because a sparse structure
that answers different numbers is worse than no sparse structure at all.

The second property — the reason the module exists — is that allocation follows the machined
**surface**, not the volume the shank swept: bricks filled with air are released, so a deep pass with a
long flute does not keep the column it swept.
"""

from __future__ import annotations

import numpy as np
import pytest

from antcam_rc4.simulation import MotionKind, Move, RevolvedToolProfile, StockBounds
from antcam_rc4.simulation.banded import AIR, BAND, SOLID, BandedGrid
from antcam_rc4.simulation.sdf3d import SdfGrid, carve_moves, carve_segments

BOUNDS = StockBounds(0.0, 0.0, 40.0, 30.0, 10.0, 0.0)
#: Ø4 flat cutter: the pocket-sized tool of the other simulation tests.
TOOL = RevolvedToolProfile("flat", 4.0, flute_length_mm=12.0)
#: Ø16 cutter: its footprint spans whole bricks, so carving leaves bricks entirely in the air.
BIG_TOOL = RevolvedToolProfile("flat", 16.0, flute_length_mm=20.0)


def _moves(floor_z: float = 5.0) -> list[Move]:
    return [Move(MotionKind.CUT, (2.5, 12.0, floor_z), (2.5, 18.0, floor_z), 800.0)]


def _pair(
    resolution: float = 0.5, moves: list[Move] | None = None, *, swept: bool = True
) -> tuple[SdfGrid, BandedGrid]:
    """The same job on both engines: dense reference and banded field."""
    path = _moves() if moves is None else moves
    dense = SdfGrid(BOUNDS, resolution)
    banded = BandedGrid(BOUNDS, resolution)
    if swept:
        carve_segments(dense, path, TOOL, chunk_mm=1.0)
        banded.carve_segments(path, TOOL, chunk_mm=1.0)
    else:
        carve_moves(dense, path, TOOL, step_mm=0.5)
        banded.carve_moves(path, TOOL, step_mm=0.5)
    return dense, banded


def _cell_state(banded: BandedGrid) -> np.ndarray:
    """State of every grid cell (``block`` repeated per brick), clipped to the grid."""
    state = np.repeat(
        np.repeat(np.repeat(banded.state, banded.block, axis=0), banded.block, axis=1), banded.block, axis=2
    )
    return state[: banded.nx, : banded.ny, : banded.nz]


@pytest.mark.parametrize("swept", [True, False], ids=["swept-volume", "stamps"])
def test_banded_grid_matches_dense_engine(swept: bool) -> None:
    """Sign everywhere, exact values in the band, and the same remaining material."""
    dense, banded = _pair(swept=swept)
    got, reference = banded.values_dense(), np.asarray(dense.values, dtype=np.float64)

    assert got.shape == reference.shape
    assert np.array_equal(np.sign(got), np.sign(reference))
    band = np.abs(reference) <= banded.band_mm
    assert band.any()
    assert np.abs(got[band] - reference[band]).max() == 0.0
    assert banded.material_cells() == int(np.count_nonzero(reference < 0.0))


def test_no_cell_within_the_band_is_saturated() -> None:
    """The saturation is only allowed where it costs nothing: farther than the band from material.

    A cell inside the band is either allocated (``BAND``) or untouched stock (``SOLID``, whose analytic
    distance is exact); ``AIR`` would replace its number with the saturation value.
    """
    dense, banded = _pair(resolution=0.5)
    reference = np.asarray(dense.values, dtype=np.float64)
    cells = _cell_state(banded)
    near_surface = np.abs(reference) <= banded.band_mm
    assert near_surface.any()
    assert set(np.unique(cells[near_surface])) <= {BAND, SOLID}
    air = cells == AIR
    if np.any(air):
        assert np.all(np.abs(reference[air]) > banded.band_mm)


def test_sampling_matches_dense_away_from_the_saturation() -> None:
    """Trilinear queries agree where the dense value is inside the band; the sign agrees everywhere."""
    dense, banded = _pair(resolution=0.5)
    rng = np.random.default_rng(20261205)
    points = np.column_stack((rng.uniform(0.0, 40.0, 4000), rng.uniform(0.0, 30.0, 4000), rng.uniform(0.0, 10.0, 4000)))
    got = banded.sample(points)
    reference = np.asarray(dense.sample(points), dtype=np.float64)
    assert np.array_equal(got < 0.0, reference < 0.0)
    inside_band = np.abs(reference) <= banded.band_mm
    assert inside_band.any()
    assert np.allclose(got[inside_band], reference[inside_band], atol=1e-6)
    assert np.array_equal(banded.material(points), reference < 0.0)


def test_allocation_follows_the_surface_not_the_removed_volume() -> None:
    """Bricks drained of material go back to ``AIR``: only the surface stays allocated."""
    path = [Move(MotionKind.CUT, (20.0, 10.0, 2.0), (20.0, 20.0, 2.0), 800.0)]
    banded = BandedGrid(BOUNDS, 0.5)
    banded.carve_segments(path, BIG_TOOL, chunk_mm=2.0)
    dense = SdfGrid(BOUNDS, 0.5)
    carve_segments(dense, path, BIG_TOOL, chunk_mm=2.0)
    counts = banded.state_counts()
    assert counts["air"] > 0, "a Ø16 cutter leaves whole bricks in the air"
    assert counts["band"] == banded.allocated_bricks
    assert banded.allocated_bytes < banded.dense_bytes
    # Drained means drained: against the dense engine, no released cell is within the band.
    air_cells = _cell_state(banded) == AIR
    assert np.all(np.abs(np.asarray(dense.values)[air_cells]) > banded.band_mm)


def test_removed_cells_matches_the_dense_engine() -> None:
    """The backend reads the removed volume from `removed_cells`: it must equal the dense cell count."""
    dense, _ = _pair(resolution=0.5)
    remaining = int(np.count_nonzero(np.asarray(dense.values) < 0.0))
    fresh = BandedGrid(BOUNDS, 0.5)
    before = int(np.count_nonzero(np.asarray(SdfGrid(BOUNDS, 0.5).values) < 0.0))
    fresh.carve_segments(_moves(), TOOL, chunk_mm=1.0)
    assert fresh.removed_cells == before - remaining
    assert fresh.removed_cells > 0


def test_air_bricks_keep_a_lower_bound() -> None:
    """`bound()` is a valid lower bound: never larger than the true distance, and cheap to query."""
    path = [Move(MotionKind.CUT, (20.0, 10.0, 2.0), (20.0, 20.0, 2.0), 800.0)]
    banded = BandedGrid(BOUNDS, 0.5)
    banded.carve_segments(path, BIG_TOOL, chunk_mm=2.0)
    dense = SdfGrid(BOUNDS, 0.5)
    carve_segments(dense, path, BIG_TOOL, chunk_mm=2.0)
    reference = np.asarray(dense.values, dtype=np.float64)
    cells = np.argwhere(np.ones((banded.nx, banded.ny, banded.nz), dtype=bool))
    centres = np.asarray(banded.min_corner, dtype=np.float64) + (cells + 0.5) * banded.resolution_mm
    values = banded.bound(centres)
    air = _cell_state(banded) == AIR
    assert air.any()
    # In free space the bound never overstates the free distance.
    free = reference.ravel() > 0.0
    assert np.all(values[free] <= reference.ravel()[free] + 1e-6)
    # In air it is the piecewise-constant minimum of the brick, not the saturated band.
    assert np.all(values[air.ravel()] >= banded.band_mm - 1e-6)
    assert np.any(values[air.ravel()] > banded.band_mm)


def test_untouched_grid_allocates_nothing() -> None:
    """No carving, no bricks: the field is the analytic stock distance, which the dense grid also holds."""
    banded = BandedGrid(BOUNDS, 0.5)
    dense = SdfGrid(BOUNDS, 0.5)
    assert banded.allocated_bricks == 0
    assert banded.state_counts() == {"solid": banded.state.size, "band": 0, "air": 0}
    assert np.array_equal(banded.values_dense(), np.asarray(dense.values, dtype=np.float32))


def test_banded_field_is_deterministic() -> None:
    _, first = _pair(resolution=0.5)
    _, second = _pair(resolution=0.5)
    assert first.fingerprint() == second.fingerprint()

    _, other = _pair(resolution=0.5, moves=_moves(floor_z=4.0))
    assert other.fingerprint() != first.fingerprint()


def test_material_volume_matches_the_dense_engine() -> None:
    dense, banded = _pair(resolution=0.5)
    expected = int(np.count_nonzero(np.asarray(dense.values) < 0.0)) * 0.5**3
    assert banded.material_volume_mm3() == pytest.approx(expected)
